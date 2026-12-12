# -*- coding: utf-8 -*-

"""
KCPS 进程内装备与槽位规则自动同步守护 (KCPS GameConstants Sync Daemon)

零外部依赖：仅使用 KCPS 内置 IronPython 3.4、.NET Runtime、Microsoft.Data.Sqlite 与 Newtonsoft.Json，
无需安装 Python、Node.js、Kanxy 或任何外部可执行文件。

核心机制：
1. 规则拉取：
   - 优先从 pertrial/KCPS-Toolkit 云端（jsDelivr CDN -> GitHub Raw）拉取 12 KB 静态 slot_exclusions.json；
   - 拉取成功后自动保存本地缓存 slot_exclusions.cache.json，断网时自动无缝回退本地缓存或同目录 slot_exclusions.json。
2. 游戏主数据获取：
   - 优先读取 KCPS 进程内存中的 GameState.LastConst（最新 api_start2）；
   - 启动早期尚未进游戏时自动回退读取 data\\Cache.json。
3. 安全原子同步：
   - 先在临时副本中跑完整增量同步 + PRAGMA foreign_key_check + PRAGMA integrity_check；
   - 无变更时绝不碰原库、不产生冗余备份；
   - 有变更且校验全绿后，先自动备份原库至 data\\backups\\GameConstants_YYYYMMDD_HHMMSS.sqlite3，
     再在真实库上以单事务增量写入（无文件句柄替换锁冲突）。
4. 零重启即时热生效：
   - 写入完成后通过 Workflow.ServiceProvider 获取 FittingService 单例，
     调用 ResetAsync() 与 InvalidateAllCachesAsync() 立刻刷新内存缓存，无需重启 KCPS。
"""

import clr
clr.AddReference("System")
clr.AddReference("System.Core")
clr.AddReference("System.Net.Http")
clr.AddReference("Newtonsoft.Json")
clr.AddReference("Microsoft.Data.Sqlite")

import os
import json
import time
import uuid
import shutil
import tempfile
import threading
import traceback
from datetime import datetime

import System
from System import TimeSpan, DBNull
from System.IO import File
from System.Net.Http import HttpClient
from System.Reflection import BindingFlags
from System.Threading import CancellationToken
from Newtonsoft.Json.Linq import JObject, JArray
from Microsoft.Data.Sqlite import SqliteConnection

CT_NONE = getattr(CancellationToken, "None")

from KancollePlayerSimulatorKaiCore import GameState, FittingService, UserEvent

try:
    clr.AddReference("log4net")
    from log4net import LogManager
    _LOG4NET = LogManager.GetLogger("KCPS.GameConstantsSync")
except Exception:
    _LOG4NET = None


# ===================================================
# 路径检测与默认配置（无硬编码个人路径）
# ===================================================

def _is_local_py(val):
    if not val:
        return False
    s = str(val).strip()
    if not s or "\n" in s or "\r" in s:
        return False
    low = s.lower()
    if low.startswith("http://") or low.startswith("https://"):
        return False
    return low.endswith(".py")


def _detect_kcps_dir():
    try:
        base = System.AppDomain.CurrentDomain.BaseDirectory
        if base and os.path.isdir(str(base)):
            return os.path.normpath(str(base))
    except Exception:
        pass
    return os.path.normpath(os.getcwd())


def _detect_script_dir():
    try:
        if "__file__" in globals() and __file__:
            return os.path.dirname(os.path.abspath(str(__file__)))
    except Exception:
        pass
    try:
        wf = globals().get("Workflow")
        if wf is not None and wf.Script and _is_local_py(wf.Script):
            return os.path.dirname(os.path.abspath(str(wf.Script).strip()))
    except Exception:
        pass
    return _detect_kcps_dir()


KCPS_DIR = _detect_kcps_dir()
SCRIPT_DIR = _detect_script_dir()
SETTINGS_PATH = os.path.join(SCRIPT_DIR, u"装备规则同步配置.json")
LOCAL_RULES_PATH = os.path.join(SCRIPT_DIR, u"slot_exclusions.json")
CACHED_RULES_PATH = os.path.join(SCRIPT_DIR, u"slot_exclusions.cache.json")

DEFAULT_SETTINGS = {
    "enabled": True,
    "syncOnStart": True,
    "startDelaySeconds": 4,
    "checkIntervalMinutes": 360,
    "httpTimeoutSeconds": 8,
    "hotRefreshFittingService": True,
    "rulesUrls": [
        "https://cdn.jsdelivr.net/gh/pertrial/KCPS-Toolkit@main/data/slot_exclusions.json",
        "https://raw.githubusercontent.com/pertrial/KCPS-Toolkit/main/data/slot_exclusions.json"
    ]
}


# ===================================================
# 工具函数（兼容 IronPython 3.4）
# ===================================================

def _utc_now_ef():
    return datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S.%f") + "0"


def _new_guid():
    return str(uuid.uuid4()).upper()


def _strip_bom(text):
    if text and text.startswith(u"\ufeff"):
        return text[1:]
    return text


def _read_text_utf8(path):
    return _strip_bom(str(File.ReadAllText(path, System.Text.Encoding.UTF8)))


def _write_text_utf8(path, text):
    utf8_nobom = System.Text.UTF8Encoding(False)
    File.WriteAllText(path, text, utf8_nobom)


def _as_int_keys(obj):
    if obj is None:
        return []
    seen = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            if v is None or v:
                try:
                    seen.add(int(k))
                except Exception:
                    pass
    elif isinstance(obj, list):
        for item in obj:
            try:
                seen.add(int(item))
            except Exception:
                pass
    return sorted(seen)


def _list_or_dict_to_map(obj, id_field):
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(v, dict):
                out[str(k)] = v
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, dict) and id_field in item:
                out[str(item[id_field])] = item
    return out


def _normalize_poi_const(raw):
    return {
        "source": "GameState.LastConst",
        "ships": _list_or_dict_to_map(raw.get("$ships") or raw.get("ships") or {}, "api_id"),
        "shipTypes": _list_or_dict_to_map(raw.get("$shipTypes") or raw.get("shipTypes") or {}, "api_id"),
        "equips": _list_or_dict_to_map(raw.get("$equips") or raw.get("equips") or {}, "api_id"),
        "equipTypes": _list_or_dict_to_map(raw.get("$equipTypes") or raw.get("equipTypes") or {}, "api_id"),
        "equipShip": _list_or_dict_to_map(raw.get("$equipShip") or raw.get("equipShip") or {}, "api_ship_id"),
        "exslotEquips": raw.get("$exslotEquips") or raw.get("exslotEquips") or [],
        "exslotEquipShips": raw.get("$exslotEquipShips") or raw.get("exslotEquipShips") or {},
        "exslotEquipLimits": raw.get("$exslotEquipLimits") or raw.get("exslotEquipLimits") or {}
    }


def _normalize_cache_json(cache):
    resp = cache.get("response") or {}
    start2 = resp.get("/kcsapi/api_start2/getData")
    if isinstance(start2, dict) and "api_data" in start2:
        start2 = start2["api_data"]
    if not isinstance(start2, dict):
        raise Exception("Cache.json 缺少 response['/kcsapi/api_start2/getData']")

    raw_eq_ship = start2.get("api_mst_equip_ship") or {}
    equip_ship = _list_or_dict_to_map(raw_eq_ship, "api_ship_id")

    raw_lim = start2.get("api_mst_equip_limit_exslot") or {}
    exslot_limits = {}
    if isinstance(raw_lim, list):
        for item in raw_lim:
            if isinstance(item, dict) and "api_ship_id" in item:
                exslot_limits[str(item["api_ship_id"])] = item.get("api_equip_type") or item.get("api_equip_types") or []
    elif isinstance(raw_lim, dict):
        for k, v in raw_lim.items():
            exslot_limits[str(k)] = v

    return {
        "source": "Cache.json",
        "ships": _list_or_dict_to_map(start2.get("api_mst_ship") or [], "api_id"),
        "shipTypes": _list_or_dict_to_map(start2.get("api_mst_stype") or [], "api_id"),
        "equips": _list_or_dict_to_map(start2.get("api_mst_slotitem") or [], "api_id"),
        "equipTypes": _list_or_dict_to_map(start2.get("api_mst_slotitem_equiptype") or [], "api_id"),
        "equipShip": equip_ship,
        "exslotEquips": start2.get("api_mst_equip_exslot") or [],
        "exslotEquipShips": start2.get("api_mst_equip_exslot_ship") or {},
        "exslotEquipLimits": exslot_limits
    }


def _compute_ship_equippable_types(ship_id, const_data):
    eq_ship = const_data.get("equipShip") or {}
    s_rule = eq_ship.get(str(ship_id))
    if isinstance(s_rule, dict):
        eq_map = s_rule.get("api_equip_type")
        if isinstance(eq_map, dict) and len(eq_map) > 0:
            return set([int(k) for k in eq_map.keys()])

    ships = const_data.get("ships") or {}
    s_info = ships.get(str(ship_id))
    if isinstance(s_info, dict):
        stype = s_info.get("api_stype")
        stypes = const_data.get("shipTypes") or {}
        st_info = stypes.get(str(stype))
        if isinstance(st_info, dict):
            eq_map = st_info.get("api_equip_type") or {}
            return set([int(k) for k, v in eq_map.items() if v])
    return set()


# ===================================================
# SQLite 操作封装（基于 KCPS 自带 Microsoft.Data.Sqlite）
# ===================================================

def _sql_exec(conn, tx, sql, params=None):
    cmd = conn.CreateCommand()
    if tx is not None:
        cmd.Transaction = tx
    cmd.CommandText = sql
    if params:
        for i, val in enumerate(params):
            p = cmd.CreateParameter()
            p.ParameterName = "$p%d" % i
            p.Value = DBNull.Value if val is None else val
            cmd.Parameters.Add(p)
    try:
        return cmd.ExecuteNonQuery()
    finally:
        cmd.Dispose()


def _sql_query(conn, tx, sql, params=None):
    cmd = conn.CreateCommand()
    if tx is not None:
        cmd.Transaction = tx
    cmd.CommandText = sql
    if params:
        for i, val in enumerate(params):
            p = cmd.CreateParameter()
            p.ParameterName = "$p%d" % i
            p.Value = DBNull.Value if val is None else val
            cmd.Parameters.Add(p)
    rows = []
    reader = None
    try:
        reader = cmd.ExecuteReader()
        field_count = reader.FieldCount
        while reader.Read():
            row = []
            for idx in range(field_count):
                if reader.IsDBNull(idx):
                    row.append(None)
                else:
                    row.append(reader.GetValue(idx))
            rows.append(tuple(row))
        return rows
    finally:
        if reader is not None:
            reader.Dispose()
        cmd.Dispose()


def _sql_one(conn, tx, sql, params=None):
    rows = _sql_query(conn, tx, sql, params)
    return rows[0] if rows else None


def _apply_sync_to_db(db_path, const_data, rules_data):
    """
    在指定 SQLite 数据库文件上以单事务执行全量幂等增量同步，并运行外键与完整性校验。
    返回结构化变更报告 dict。
    """
    now_ts = _utc_now_ef()
    conn_str = "Data Source=%s;Mode=ReadWrite;Pooling=False" % db_path
    conn = SqliteConnection(conn_str)
    conn.Open()

    report = {
        "entitiesAdded": 0,
        "slotExclusions": [],
        "exSlotMinLevels": [],
        "exSlotMaxLevels": [],
        "exSlotEquips": [],
        "shipInclusiveTypes": [],
        "warnings": [],
        "totalChanges": 0,
        "foreignKeyCheck": "unknown",
        "integrityCheck": "unknown"
    }

    tx = None
    try:
        _sql_exec(conn, None, "PRAGMA foreign_keys = ON;")
        _sql_exec(conn, None, "PRAGMA busy_timeout = 5000;")
        tx = conn.BeginTransaction()

        # 1. 基础实体补齐
        exslot_types_set = set(_as_int_keys(const_data.get("exslotEquips")))

        existing_eq_types = set([int(r[0]) for r in _sql_query(conn, tx, "SELECT Id FROM EquipmentTypes")])
        for k, et in (const_data.get("equipTypes") or {}).items():
            et_id = int(k)
            if et_id not in existing_eq_types:
                name = et.get("api_name", "Type%d" % et_id) if isinstance(et, dict) else ("Type%d" % et_id)
                ex_flag = 1 if et_id in exslot_types_set else 0
                _sql_exec(conn, tx,
                    "INSERT INTO EquipmentTypes (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ExtraSlotEquippable) VALUES ($p0, $p1, $p2, $p3, 1, $p4)",
                    [et_id, now_ts, now_ts, name, ex_flag])
                existing_eq_types.add(et_id)
                report["entitiesAdded"] += 1

        existing_stypes = set([int(r[0]) for r in _sql_query(conn, tx, "SELECT Id FROM ShipTypes")])
        for k, st in (const_data.get("shipTypes") or {}).items():
            st_id = int(k)
            if st_id not in existing_stypes:
                name = st.get("api_name", "SType%d" % st_id) if isinstance(st, dict) else ("SType%d" % st_id)
                _sql_exec(conn, tx,
                    "INSERT INTO ShipTypes (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated) VALUES ($p0, $p1, $p2, $p3, 1)",
                    [st_id, now_ts, now_ts, name])
                existing_stypes.add(st_id)
                report["entitiesAdded"] += 1

        existing_classes = set([int(r[0]) for r in _sql_query(conn, tx, "SELECT Id FROM ShipClasses")])
        ships_const = const_data.get("ships") or {}
        needed_ctypes = set()
        for s in ships_const.values():
            if isinstance(s, dict) and s.get("api_ctype"):
                needed_ctypes.add(int(s["api_ctype"]))
        for ex_rule in (const_data.get("exslotEquipShips") or {}).values():
            if isinstance(ex_rule, dict):
                for c in _as_int_keys(ex_rule.get("api_ctypes")):
                    needed_ctypes.add(c)
        for ctype_id in sorted(needed_ctypes):
            if ctype_id not in existing_classes:
                _sql_exec(conn, tx,
                    "INSERT INTO ShipClasses (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated) VALUES ($p0, $p1, $p2, $p3, 1)",
                    [ctype_id, now_ts, now_ts, "ctype=%d" % ctype_id])
                existing_classes.add(ctype_id)
                report["entitiesAdded"] += 1

        existing_ships = {}
        ship_meta_db = {}
        for r in _sql_query(conn, tx, "SELECT Id, TypeId, ClassId, SpecializationId, Comment FROM Ships"):
            sid_i = int(r[0])
            existing_ships[sid_i] = str(r[3]) if r[3] is not None else None
            ship_meta_db[sid_i] = (int(r[1]), int(r[2]) if r[2] is not None else None, r[4])

        for k, s in ships_const.items():
            if not isinstance(s, dict):
                continue
            sid = int(k)
            if sid > 1500:
                continue
            stype = int(s.get("api_stype") or 0)
            ctype = s.get("api_ctype")
            ctype_int = int(ctype) if ctype is not None else None
            if sid not in existing_ships and stype in existing_stypes:
                name = s.get("api_name", "Ship%d" % sid)
                c_val = ctype_int if (ctype_int in existing_classes) else None
                _sql_exec(conn, tx,
                    "INSERT INTO Ships (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, TypeId, ClassId, SpecializationId) VALUES ($p0, $p1, $p2, $p3, 1, $p4, $p5, NULL)",
                    [sid, now_ts, now_ts, name, stype, c_val])
                existing_ships[sid] = None
                ship_meta_db[sid] = (stype, c_val, name)
                report["entitiesAdded"] += 1

        existing_equips = {}
        for r in _sql_query(conn, tx, "SELECT Id, TypeId FROM Equipments"):
            existing_equips[int(r[0])] = int(r[1])

        equips_const = const_data.get("equips") or {}
        for k, eq in equips_const.items():
            if not isinstance(eq, dict):
                continue
            eid = int(k)
            if eid > 1500:
                continue
            api_type = eq.get("api_type") or []
            if len(api_type) < 3:
                continue
            t2 = int(api_type[2])
            if eid not in existing_equips and t2 in existing_eq_types:
                name = eq.get("api_name", "Equip%d" % eid)
                _sql_exec(conn, tx,
                    "INSERT INTO Equipments (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, TypeId, ExtraSlotEquippable) VALUES ($p0, $p1, $p2, $p3, 1, $p4, NULL)",
                    [eid, now_ts, now_ts, name, t2])
                existing_equips[eid] = t2
                report["entitiesAdded"] += 1

        def ship_name(sid):
            s = ships_const.get(str(sid))
            if isinstance(s, dict) and s.get("api_name"):
                return s["api_name"]
            meta = ship_meta_db.get(sid)
            if meta and meta[2]:
                return str(meta[2])
            return str(sid)

        def equip_name(eid):
            e = equips_const.get(str(eid))
            if isinstance(e, dict) and e.get("api_name"):
                return e["api_name"]
            return str(eid)

        # 2. 分槽位禁用规则 ExclusiveFittings (Slot 1..5)
        for rule in (rules_data.get("slotRules") or []):
            sid = int(rule["shipId"])
            slot = int(rule["slot1Based"])
            raw_excl = set([int(x) for x in rule["excludedTypeIds"]]) & existing_eq_types
            if sid not in existing_ships:
                continue
            equippable = _compute_ship_equippable_types(sid, const_data)
            target_excl = sorted(raw_excl & equippable) if equippable else sorted(raw_excl)
            if not target_excl:
                continue

            spec_id = existing_ships.get(sid)
            row = _sql_one(conn, tx,
                "SELECT Id FROM ExclusiveFittings WHERE ShipId=$p0 AND Slot=$p1 AND ShipTypeId IS NULL AND ShipClassId IS NULL AND ShipSpecializationId IS NULL",
                [sid, slot])
            via_spec = False
            if row is None and spec_id is not None:
                row = _sql_one(conn, tx,
                    "SELECT Id FROM ExclusiveFittings WHERE ShipSpecializationId=$p0 AND Slot=$p1",
                    [spec_id, slot])
                via_spec = (row is not None)

            if row is None:
                ef_id = _new_guid()
                comment = u"[%d]%s:Slot%d" % (sid, ship_name(sid), slot)
                _sql_exec(conn, tx,
                    "INSERT INTO ExclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES ($p0, $p1, $p2, $p3, 1, NULL, NULL, NULL, $p4, $p5)",
                    [ef_id, now_ts, now_ts, comment, sid, slot])
                for tid in target_excl:
                    _sql_exec(conn, tx,
                        "INSERT INTO _ExclusiveFitting_EquipmentType (RelatedExclusiveFittingsId, UnacceptedEquipmentTypesId) VALUES ($p0, $p1)",
                        [ef_id, tid])
                report["slotExclusions"].append(u"+[%d]%s Slot%d(%s)" % (sid, ship_name(sid), slot, ",".join([str(x) for x in target_excl])))
            else:
                ef_id = str(row[0])
                cur_types = set([int(r[0]) for r in _sql_query(conn, tx,
                    "SELECT UnacceptedEquipmentTypesId FROM _ExclusiveFitting_EquipmentType WHERE RelatedExclusiveFittingsId=$p0", [ef_id])])
                target_set = set(target_excl)
                to_add = sorted(target_set - cur_types)
                to_rem = [] if via_spec else sorted(cur_types - target_set)
                if to_add or to_rem:
                    for tid in to_add:
                        _sql_exec(conn, tx,
                            "INSERT INTO _ExclusiveFitting_EquipmentType (RelatedExclusiveFittingsId, UnacceptedEquipmentTypesId) VALUES ($p0, $p1)",
                            [ef_id, tid])
                    for tid in to_rem:
                        _sql_exec(conn, tx,
                            "DELETE FROM _ExclusiveFitting_EquipmentType WHERE RelatedExclusiveFittingsId=$p0 AND UnacceptedEquipmentTypesId=$p1",
                            [ef_id, tid])
                    _sql_exec(conn, tx, "UPDATE ExclusiveFittings SET ModifiedAt=$p0 WHERE Id=$p1", [now_ts, ef_id])
                    report["slotExclusions"].append(u"~[%d]%s Slot%d(+%s/-%s)" % (sid, ship_name(sid), slot, ",".join([str(x) for x in to_add]), ",".join([str(x) for x in to_rem])))

        # 3. 补强增设槽 (Slot=6) 星级门槛与特例装备
        def get_or_create_slot6_inc(ship_id=None, ctype_id=None, stype_id=None):
            if ship_id is not None:
                r = _sql_one(conn, tx, "SELECT Id FROM InclusiveFittings WHERE ShipId=$p0 AND Slot=6 AND ShipTypeId IS NULL AND ShipClassId IS NULL AND ShipSpecializationId IS NULL", [ship_id])
                if r:
                    return str(r[0])
                gid = _new_guid()
                _sql_exec(conn, tx, "INSERT INTO InclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES ($p0, $p1, $p2, $p3, 1, NULL, NULL, NULL, $p4, 6)",
                    [gid, now_ts, now_ts, u"[%d]%s:SlotEx:inc" % (ship_id, ship_name(ship_id)), ship_id])
                return gid
            if ctype_id is not None:
                r = _sql_one(conn, tx, "SELECT Id FROM InclusiveFittings WHERE ShipClassId=$p0 AND Slot=6 AND ShipId IS NULL AND ShipTypeId IS NULL AND ShipSpecializationId IS NULL", [ctype_id])
                if r:
                    return str(r[0])
                gid = _new_guid()
                _sql_exec(conn, tx, "INSERT INTO InclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES ($p0, $p1, $p2, $p3, 1, NULL, $p4, NULL, NULL, 6)",
                    [gid, now_ts, now_ts, u"ctype=%d:SlotEx:inc" % ctype_id, ctype_id])
                return gid
            r = _sql_one(conn, tx, "SELECT Id FROM InclusiveFittings WHERE ShipTypeId=$p0 AND Slot=6 AND ShipId IS NULL AND ShipClassId IS NULL AND ShipSpecializationId IS NULL", [stype_id])
            if r:
                return str(r[0])
            gid = _new_guid()
            _sql_exec(conn, tx, "INSERT INTO InclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES ($p0, $p1, $p2, $p3, 1, $p4, NULL, NULL, NULL, 6)",
                [gid, now_ts, now_ts, u"stype=%d:SlotEx:inc" % stype_id, stype_id])
            return gid

        def get_or_create_slot6_exc(ship_id):
            r = _sql_one(conn, tx, "SELECT Id FROM ExclusiveFittings WHERE ShipId=$p0 AND Slot=6 AND ShipTypeId IS NULL AND ShipClassId IS NULL AND ShipSpecializationId IS NULL", [ship_id])
            if r:
                return str(r[0])
            gid = _new_guid()
            _sql_exec(conn, tx, "INSERT INTO ExclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES ($p0, $p1, $p2, $p3, 1, NULL, NULL, NULL, $p4, 6)",
                [gid, now_ts, now_ts, u"[%d]%s:SlotEx:exc" % (ship_id, ship_name(ship_id)), ship_id])
            return gid

        exslot_limit_map = {}
        for lk, lv in (const_data.get("exslotEquipLimits") or {}).items():
            exslot_limit_map[int(lk)] = set(_as_int_keys(lv))

        for eq_key, rule in (const_data.get("exslotEquipShips") or {}).items():
            if not isinstance(rule, dict):
                continue
            eid = int(eq_key)
            if eid not in existing_equips:
                continue
            eq_type = existing_equips[eid]
            req_lv = int(rule.get("api_req_level") or 0)
            target_sids = [s for s in _as_int_keys(rule.get("api_ship_ids")) if s in existing_ships]
            target_ctypes = [c for c in _as_int_keys(rule.get("api_ctypes")) if c in existing_classes]
            target_stypes = [t for t in _as_int_keys(rule.get("api_stypes")) if (t != 99 and t in existing_stypes)]

            if req_lv > 0:
                def upsert_min_lv(inc_id, scope_str):
                    ex = _sql_one(conn, tx, "SELECT Id, MinLevel FROM AcceptedEquipmentMinLevels WHERE InclusiveFittingId=$p0 AND EquipmentId=$p1", [inc_id, eid])
                    if ex is None:
                        _sql_exec(conn, tx,
                            "INSERT INTO AcceptedEquipmentMinLevels (Id, CreatedAt, ModifiedAt, Comment, InclusiveFittingId, EquipmentId, MinLevel) VALUES ($p0, $p1, $p2, $p3, $p4, $p5, $p6)",
                            [_new_guid(), now_ts, now_ts, u"%s:SlotEx:inc:[%d]%s>=%d" % (scope_str, eid, equip_name(eid), req_lv), inc_id, eid, req_lv])
                        report["exSlotMinLevels"].append(u"+%s:[%d]>=%d" % (scope_str, eid, req_lv))
                    elif int(ex[1]) != req_lv:
                        _sql_exec(conn, tx, "UPDATE AcceptedEquipmentMinLevels SET MinLevel=$p0, ModifiedAt=$p1 WHERE Id=$p2", [req_lv, now_ts, str(ex[0])])
                        report["exSlotMinLevels"].append(u"~%s:[%d]>=%d" % (scope_str, eid, req_lv))

                for cid in target_ctypes:
                    upsert_min_lv(get_or_create_slot6_inc(ctype_id=cid), "ctype=%d" % cid)
                for stid in target_stypes:
                    upsert_min_lv(get_or_create_slot6_inc(stype_id=stid), "stype=%d" % stid)
                for sid in target_sids:
                    if eq_type in exslot_limit_map.get(sid, set()):
                        ef_id = get_or_create_slot6_exc(sid)
                        max_unacc = req_lv - 1
                        ex = _sql_one(conn, tx, "SELECT Id, MaxLevel FROM UnacceptedEquipmentMaxLevels WHERE ExclusiveFittingId=$p0 AND EquipmentId=$p1", [ef_id, eid])
                        if ex is None:
                            _sql_exec(conn, tx,
                                "INSERT INTO UnacceptedEquipmentMaxLevels (Id, CreatedAt, ModifiedAt, Comment, ExclusiveFittingId, EquipmentId, MaxLevel) VALUES ($p0, $p1, $p2, $p3, $p4, $p5, $p6)",
                                [_new_guid(), now_ts, now_ts, u"[%d]%s:SlotEx:exc:[%d]%s<=%d" % (sid, ship_name(sid), eid, equip_name(eid), max_unacc), ef_id, eid, max_unacc])
                            report["exSlotMaxLevels"].append(u"+[%d]:[%d]<=%d" % (sid, eid, max_unacc))
                        elif int(ex[1]) != max_unacc:
                            _sql_exec(conn, tx, "UPDATE UnacceptedEquipmentMaxLevels SET MaxLevel=$p0, ModifiedAt=$p1 WHERE Id=$p2", [max_unacc, now_ts, str(ex[0])])
                            report["exSlotMaxLevels"].append(u"~[%d]:[%d]<=%d" % (sid, eid, max_unacc))
                    else:
                        meta = ship_meta_db.get(sid)
                        s_type = meta[0] if meta else None
                        s_class = meta[1] if meta else None
                        if (s_class in target_ctypes) or (s_type in target_stypes):
                            continue
                        inc_id = get_or_create_slot6_inc(ship_id=sid)
                        upsert_min_lv(inc_id, u"[%d]%s" % (sid, ship_name(sid)))
                        _sql_exec(conn, tx, "DELETE FROM _InclusiveFitting_Equipment WHERE RelatedInclusiveFittingsId=$p0 AND AcceptedEquipmentsId=$p1", [inc_id, eid])
            else:
                for sid in target_sids:
                    inc_id = get_or_create_slot6_inc(ship_id=sid)
                    has_r = _sql_one(conn, tx, "SELECT 1 FROM _InclusiveFitting_Equipment WHERE RelatedInclusiveFittingsId=$p0 AND AcceptedEquipmentsId=$p1", [inc_id, eid])
                    if has_r is None:
                        meta = ship_meta_db.get(sid)
                        s_class = meta[1] if meta else None
                        covered = False
                        if s_class is not None:
                            c_cov = _sql_one(conn, tx,
                                "SELECT 1 FROM InclusiveFittings inc JOIN _InclusiveFitting_Equipment ie ON ie.RelatedInclusiveFittingsId = inc.Id WHERE inc.ShipClassId=$p0 AND inc.Slot=6 AND ie.AcceptedEquipmentsId=$p1",
                                [s_class, eid])
                            if c_cov is not None:
                                covered = True
                        if not covered:
                            _sql_exec(conn, tx, "INSERT INTO _InclusiveFitting_Equipment (AcceptedEquipmentsId, RelatedInclusiveFittingsId) VALUES ($p0, $p1)", [eid, inc_id])
                            report["exSlotEquips"].append(u"+[%d]:[%d]" % (sid, eid))

        # 4. 舰船额外可装类型 ($equipShip -> InclusiveFittings Slot IS NULL)
        stypes_const = const_data.get("shipTypes") or {}
        for sid_str, s_rule in (const_data.get("equipShip") or {}).items():
            sid = int(sid_str)
            if sid not in existing_ships or not isinstance(s_rule, dict):
                continue
            eq_type_map = s_rule.get("api_equip_type") or {}
            meta = ship_meta_db.get(sid)
            s_type_db = meta[0] if meta else None
            s_class_db = meta[1] if meta else None
            base_types = set()
            if s_type_db is not None and str(s_type_db) in stypes_const:
                base_types = set([int(k) for k, v in (stypes_const[str(s_type_db)].get("api_equip_type") or {}).items() if v])
            extra_whole = set([int(k) for k, v in eq_type_map.items() if (v is None and int(k) in existing_eq_types)]) - base_types
            if not extra_whole:
                continue

            spec_id = existing_ships.get(sid)
            cur_t = set([int(r[0]) for r in _sql_query(conn, tx,
                "SELECT et.AcceptedEquipmentTypesId FROM InclusiveFittings inc "
                "JOIN _InclusiveFitting_EquipmentType et ON et.RelatedInclusiveFittingsId = inc.Id "
                "WHERE inc.Slot IS NULL AND (inc.ShipId=$p0 OR (inc.ShipSpecializationId IS NOT NULL AND inc.ShipSpecializationId=$p1) "
                "OR (inc.ShipClassId IS NOT NULL AND inc.ShipClassId=$p2) OR (inc.ShipTypeId IS NOT NULL AND inc.ShipTypeId=$p3))",
                [sid, spec_id, s_class_db, s_type_db])])
            missing_t = sorted(extra_whole - cur_t)
            if missing_t:
                r_inc = _sql_one(conn, tx, "SELECT Id FROM InclusiveFittings WHERE ShipId=$p0 AND Slot IS NULL AND ShipTypeId IS NULL AND ShipClassId IS NULL AND ShipSpecializationId IS NULL", [sid])
                if r_inc is None:
                    inc_id = _new_guid()
                    _sql_exec(conn, tx,
                        "INSERT INTO InclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES ($p0, $p1, $p2, $p3, 1, NULL, NULL, NULL, $p4, NULL)",
                        [inc_id, now_ts, now_ts, u"[%d]%s" % (sid, ship_name(sid)), sid])
                else:
                    inc_id = str(r_inc[0])
                for tid in missing_t:
                    _sql_exec(conn, tx, "INSERT INTO _InclusiveFitting_EquipmentType (AcceptedEquipmentTypesId, RelatedInclusiveFittingsId) VALUES ($p0, $p1)", [tid, inc_id])
                _sql_exec(conn, tx, "UPDATE InclusiveFittings SET ModifiedAt=$p0 WHERE Id=$p1", [now_ts, inc_id])
                report["shipInclusiveTypes"].append(u"+[%d]%s(+%s)" % (sid, ship_name(sid), ",".join([str(x) for x in missing_t])))

        # 5. 提交前自检
        fk_rows = _sql_query(conn, tx, "PRAGMA foreign_key_check;")
        if fk_rows:
            raise Exception("外键完整性校验失败(%d 处)" % len(fk_rows))
        report["foreignKeyCheck"] = "ok"

        tx.Commit()
        tx = None

        integ = _sql_one(conn, None, "PRAGMA integrity_check;")
        if not integ or str(integ[0]).lower() != "ok":
            raise Exception("SQLite integrity_check 失败: %s" % str(integ))
        report["integrityCheck"] = "ok"

        report["totalChanges"] = (
            report["entitiesAdded"]
            + len(report["slotExclusions"])
            + len(report["exSlotMinLevels"])
            + len(report["exSlotMaxLevels"])
            + len(report["exSlotEquips"])
            + len(report["shipInclusiveTypes"])
        )
        return report
    except Exception:
        if tx is not None:
            try:
                tx.Rollback()
            except Exception:
                pass
        raise
    finally:
        try:
            conn.Close()
            conn.Dispose()
        except Exception:
            pass


# ===================================================
# 守护主类
# ===================================================

class GameConstantsSyncDaemon(object):
    def __init__(self):
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread = None
        self._running = False
        self._settings = dict(DEFAULT_SETTINGS)
        self._last_sync_info = None
        self._sync_requested_reason = None

    def log(self, level, msg):
        line = u"[装备规则同步] %s" % msg
        try:
            wf_log = globals().get("Log")
            if wf_log is not None:
                if level == "ERROR":
                    wf_log.Error(line)
                elif level == "WARN":
                    wf_log.Warn(line)
                else:
                    wf_log.Info(line)
                return
        except Exception:
            pass
        if _LOG4NET is not None:
            try:
                if level == "ERROR":
                    _LOG4NET.Error(line)
                elif level == "WARN":
                    _LOG4NET.Warn(line)
                else:
                    _LOG4NET.Info(line)
            except Exception:
                pass

    def _load_settings(self):
        cfg = dict(DEFAULT_SETTINGS)
        if os.path.isfile(SETTINGS_PATH):
            try:
                loaded = json.loads(_read_text_utf8(SETTINGS_PATH))
                if isinstance(loaded, dict):
                    cfg.update(loaded)
            except Exception as ex:
                self.log("WARN", u"读取配置文件失败，使用默认配置: %s" % ex)
        self._settings = cfg
        return cfg

    def start(self):
        with self._lock:
            if self._running:
                return
            self._load_settings()
            if not self._settings.get("enabled", True):
                self.log("INFO", u"配置中 enabled=false，跳过启动。")
                return
            self._stop_event.clear()
            self._wake_event.clear()
            self._running = True
            self._thread = threading.Thread(target=self._worker_loop, name="KCPS-GameConstantsSync")
            self._thread.daemon = True
            self._thread.start()
            self.log("INFO", u"装备规则同步守护已启动（周期=%s 分钟，KCPS目录=%s）" % (
                self._settings.get("checkIntervalMinutes", 360), KCPS_DIR))

    def stop(self):
        with self._lock:
            if not self._running:
                return
            self._running = False
            self._stop_event.set()
            self._wake_event.set()
            t = self._thread
            self._thread = None
        if t is not None and t.is_alive():
            try:
                t.join(2.0)
            except Exception:
                pass
        self.log("INFO", u"装备规则同步守护已停止。")

    def trigger_now(self, reason="manual"):
        self._sync_requested_reason = reason
        if not self._running:
            # 允许在未常驻时直接单次异步执行
            t = threading.Thread(target=self._safe_sync_once, args=(reason,))
            t.daemon = True
            t.start()
            return
        self._wake_event.set()

    def _worker_loop(self):
        try:
            delay = int(self._settings.get("startDelaySeconds", 4))
            if self._settings.get("syncOnStart", True):
                if not self._stop_event.wait(max(0, delay)):
                    self._safe_sync_once("startup")

            while not self._stop_event.is_set():
                interval_sec = max(60, int(self._settings.get("checkIntervalMinutes", 360)) * 60)
                woke = self._wake_event.wait(interval_sec)
                if self._stop_event.is_set():
                    break
                if woke:
                    self._wake_event.clear()
                    reason = self._sync_requested_reason or "manual"
                    self._sync_requested_reason = None
                    self._safe_sync_once(reason)
                else:
                    self._safe_sync_once("scheduled")
        except Exception as ex:
            self.log("ERROR", u"守护后台线程异常: %s\n%s" % (ex, traceback.format_exc()))

    def _fetch_rules_json(self):
        urls = self._settings.get("rulesUrls") or DEFAULT_SETTINGS["rulesUrls"]
        timeout_sec = max(3, int(self._settings.get("httpTimeoutSeconds", 8)))
        errors = []

        # 1. 优先拉取云端最新 slot_exclusions.json
        for url in urls:
            if not url:
                continue
            client = None
            try:
                client = HttpClient()
                client.Timeout = TimeSpan.FromSeconds(timeout_sec)
                client.DefaultRequestHeaders.TryAddWithoutValidation("User-Agent", "KCPS-GameConstantsSync-IronPython/1.0")
                raw_text = str(client.GetStringAsync(str(url)).GetAwaiter().GetResult())
                data = json.loads(_strip_bom(raw_text))
                if isinstance(data, dict) and isinstance(data.get("slotRules"), list) and len(data["slotRules"]) > 0:
                    try:
                        _write_text_utf8(CACHED_RULES_PATH, raw_text)
                    except Exception:
                        pass
                    return data, u"remote:%s" % url
                errors.append(u"%s: 格式无效" % url)
            except Exception as ex:
                errors.append(u"%s: %s" % (url, ex))
            finally:
                if client is not None:
                    try:
                        client.Dispose()
                    except Exception:
                        pass

        # 2. 回退本地缓存或同目录 slot_exclusions.json
        for local_path in (CACHED_RULES_PATH, LOCAL_RULES_PATH):
            if os.path.isfile(local_path):
                try:
                    data = json.loads(_read_text_utf8(local_path))
                    if isinstance(data, dict) and isinstance(data.get("slotRules"), list) and len(data["slotRules"]) > 0:
                        return data, u"local:%s" % os.path.basename(local_path)
                except Exception as ex:
                    errors.append(u"%s: %s" % (local_path, ex))

        raise Exception(u"无法获取 slot_exclusions.json: %s" % u"; ".join(errors))

    def _load_const_data(self):
        # 1. 优先读取 KCPS 进程内存中的 GameState.LastConst
        try:
            last_const = GameState.LastConst
            if last_const is not None:
                raw_str = str(last_const.ToString())
                if raw_str and len(raw_str) > 1000:
                    raw_obj = json.loads(raw_str)
                    if isinstance(raw_obj, dict) and ("api_mst_ship" in raw_obj or "api_data" in raw_obj):
                        norm = _normalize_cache_json({"response": {"/kcsapi/api_start2/getData": raw_obj}})
                        norm["source"] = "GameState.LastConst"
                    else:
                        norm = _normalize_poi_const(raw_obj)
                    if len(norm["ships"]) > 0 and len(norm["equips"]) > 0:
                        return norm
        except Exception as ex:
            self.log("WARN", u"读取 GameState.LastConst 失败，将回退 Cache.json: %s" % ex)

        # 2. 回退读取 data\Cache.json
        cache_path = os.path.join(KCPS_DIR, "data", "Cache.json")
        if not os.path.isfile(cache_path):
            raise Exception(u"GameState.LastConst 为空且未找到离线缓存 %s" % cache_path)
        cache_obj = json.loads(_read_text_utf8(cache_path))
        norm = _normalize_cache_json(cache_obj)
        if len(norm["ships"]) == 0 or len(norm["equips"]) == 0:
            raise Exception(u"Cache.json 中的 api_start2 数据为空")
        return norm

    def _hot_refresh_fitting_service(self):
        """
        调用 KCPS 进程内的 FittingService.ResetAsync() + InvalidateAllCachesAsync()，
        让新写入 GameConstants.sqlite3 的规则无需重启 KCPS 即可即时热生效。
        """
        try:
            wf = globals().get("Workflow")
            if wf is None:
                return False, u"Workflow 对象不可用"
            flags = BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic
            prop = wf.GetType().GetProperty("ServiceProvider", flags)
            sp = prop.GetValue(wf, None) if prop is not None else None
            if sp is None:
                return False, u"Workflow.ServiceProvider 不可用"
            svc = sp.GetService(clr.GetClrType(FittingService))
            if svc is None:
                return False, u"未从 ServiceProvider 获取到 FittingService"
            svc.ResetAsync(CT_NONE).GetAwaiter().GetResult()
            svc.InvalidateAllCachesAsync(CT_NONE).GetAwaiter().GetResult()
            return True, u"已热刷新 FittingService 缓存"
        except Exception as ex:
            return False, u"热刷新 FittingService 失败: %s" % ex

    def _safe_sync_once(self, reason):
        with self._lock:
            self._load_settings()
            db_path = os.path.join(KCPS_DIR, "data", "GameConstants.sqlite3")
            if not os.path.isfile(db_path):
                self.log("ERROR", u"未找到数据库文件: %s" % db_path)
                return

            tmp_dir = None
            try:
                const_data = self._load_const_data()
                rules_data, rules_src = self._fetch_rules_json()

                # 先在临时副本预演并校验完整性与外键（零碰原库）
                tmp_dir = tempfile.mkdtemp(prefix="kcps_gc_stage_")
                stage_db = os.path.join(tmp_dir, "stage.sqlite3")
                shutil.copy2(db_path, stage_db)

                stage_report = _apply_sync_to_db(stage_db, const_data, rules_data)
                if stage_report["totalChanges"] == 0:
                    self._last_sync_info = {
                        "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "reason": reason,
                        "dataSource": const_data["source"],
                        "rulesSource": rules_src,
                        "totalChanges": 0
                    }
                    # 手动触发时顺手热刷新一次缓存以验证可用性
                    extra = u""
                    if reason != "scheduled" and self._settings.get("hotRefreshFittingService", True):
                        ok_rf, rf_msg = self._hot_refresh_fitting_service()
                        extra = u" | %s" % rf_msg
                    self.log("INFO", u"检查完成(%s): 数据库已是最新 (0 变更) | 数据=%s | 规则=%s%s" % (
                        reason, const_data["source"], rules_src, extra))
                    return

                # 确认有变更且临时副本校验全绿 -> 先备份原库，再在原库以单事务增量写入
                bak_dir = os.path.join(KCPS_DIR, "data", "backups")
                if not os.path.isdir(bak_dir):
                    os.makedirs(bak_dir)
                bak_path = os.path.join(bak_dir, "GameConstants_%s.sqlite3" % datetime.now().strftime("%Y%m%d_%H%M%S"))
                shutil.copy2(db_path, bak_path)

                live_report = _apply_sync_to_db(db_path, const_data, rules_data)

                hot_msg = u"未启用热刷新"
                if self._settings.get("hotRefreshFittingService", True):
                    ok_rf, hot_msg = self._hot_refresh_fitting_service()

                self._last_sync_info = {
                    "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    "reason": reason,
                    "dataSource": const_data["source"],
                    "rulesSource": rules_src,
                    "backupPath": bak_path,
                    "totalChanges": live_report["totalChanges"],
                    "hotRefresh": hot_msg
                }
                self.log("INFO", u"同步成功(%s): 新增/更新 %d 项 (实体=%d, 槽位禁用=%d, 补强星级=%d, 补强特例=%d, 舰船可装=%d) | 备份=%s | %s" % (
                    reason,
                    live_report["totalChanges"],
                    live_report["entitiesAdded"],
                    len(live_report["slotExclusions"]),
                    len(live_report["exSlotMinLevels"]) + len(live_report["exSlotMaxLevels"]),
                    len(live_report["exSlotEquips"]),
                    len(live_report["shipInclusiveTypes"]),
                    os.path.basename(bak_path),
                    hot_msg
                ))
            except Exception as ex:
                self.log("ERROR", u"同步失败(%s): %s\n%s" % (reason, ex, traceback.format_exc()))
            finally:
                if tmp_dir and os.path.isdir(tmp_dir):
                    try:
                        shutil.rmtree(tmp_dir, ignore_errors=True)
                    except Exception:
                        pass


_DAEMON = GameConstantsSyncDaemon()


# ===================================================
# KCPS MemoWorkflow 官方生命周期导出函数
# ===================================================

def OnEnabled():
    _DAEMON.start()


def OnDisabled():
    _DAEMON.stop()


def OnDispose():
    _DAEMON.stop()


def OnEvent(e):
    try:
        if isinstance(e, UserEvent) and e.Message:
            msg = str(e.Message).strip()
            if msg == "GameConstantsSync:Now":
                _DAEMON.trigger_now("event")
    except Exception as ex:
        _DAEMON.log("ERROR", u"处理同步事件异常: %s" % ex)
    return False


def OnProcess():
    # 点击上方「立即触发」时马上执行一次同步 + FittingService 热刷新
    _DAEMON.trigger_now("manual_trigger")


def OnRenderUserControl():
    # 固定返回 None，规避 KCPS 1.6.0.2 保存 default.json 跨线程序列化缺陷
    return None


if globals().get("Workflow") is None and __name__ in ("__main__", "<module>"):
    _DAEMON._safe_sync_once("standalone")
