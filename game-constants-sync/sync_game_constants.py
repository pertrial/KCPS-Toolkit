#!/usr/bin/env python3
"""
sync_game_constants.py

Idempotently syncs KanCollePlayerSimulatorKai data/GameConstants.sqlite3 using:
  1. Official kcs2/js/main.js slot-level exclusions (extracted by extract_mainjs_rules.mjs)
  2. Live poi /const or offline Cache.json api_start2 data (ships, equips, exslot req levels & limits)

Safety guarantees:
  - Supports --dry-run (strictly read-only, zero DB modification).
  - Automatically creates a timestamped backup before writing.
  - Wraps all writes in a single transaction with PRAGMA foreign_keys = ON.
  - Verifies PRAGMA foreign_key_check and PRAGMA integrity_check before finishing.
  - Fully idempotent: running twice in a row produces 0 changes on the second run.
"""

import argparse
import datetime
import json
import pathlib
import shutil
import sqlite3
import sys
import urllib.request
import uuid


def utc_now_ef() -> str:
    """EF Core SQLite UTC timestamp format: YYYY-MM-DD HH:MM:SS.ffffff0"""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f") + "0"


def new_guid() -> str:
    return str(uuid.uuid4()).upper()


def as_int_keys(obj) -> list[int]:
    if obj is None:
        return []
    if isinstance(obj, dict):
        res = []
        for k, v in obj.items():
            if v is None or v:
                try:
                    res.append(int(k))
                except (TypeError, ValueError):
                    pass
        return sorted(set(res))
    if isinstance(obj, list):
        res = []
        for x in obj:
            try:
                res.append(int(x))
            except (TypeError, ValueError):
                pass
        return sorted(set(res))
    return []


def compute_ship_equippable_types(ship_id: int, const_data: dict) -> set[int]:
    equip_ship = const_data.get("equipShip") or {}
    s_rule = equip_ship.get(str(ship_id))
    if isinstance(s_rule, dict):
        eq_map = s_rule.get("api_equip_type")
        if isinstance(eq_map, dict) and eq_map:
            return {int(k) for k in eq_map.keys()}

    ships = const_data.get("ships") or {}
    s_info = ships.get(str(ship_id))
    if isinstance(s_info, dict):
        stype = s_info.get("api_stype")
        stypes = const_data.get("shipTypes") or {}
        st_info = stypes.get(str(stype))
        if isinstance(st_info, dict):
            eq_map = st_info.get("api_equip_type") or {}
            return {int(k) for k, v in eq_map.items() if v}
    return set()


def sync_database(db_path: pathlib.Path, const_data: dict, mainjs_data: dict, dry_run: bool, backup_dir: pathlib.Path | None) -> dict:
    if not db_path.exists():
        raise FileNotFoundError(f"GameConstants database not found: {db_path}")

    now_ts = utc_now_ef()
    backup_path = None

    # Always stage changes on an in-memory copy first so the real DB file is never
    # touched if any step or integrity/FK check fails, and no redundant backup is
    # created when totalChanges == 0.
    src_conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    conn = sqlite3.connect(":memory:")
    src_conn.backup(conn)
    src_conn.close()

    conn.execute("PRAGMA foreign_keys = ON;")
    cur = conn.cursor()

    changes = {
        "dryRun": dry_run,
        "dbPath": str(db_path),
        "backupPath": str(backup_path) if backup_path else None,
        "entitiesAdded": {
            "EquipmentTypes": [],
            "ShipTypes": [],
            "ShipClasses": [],
            "Ships": [],
            "Equipments": [],
        },
        "slotExclusions": [],       # ExclusiveFittings Slot 1..5
        "exSlotMinLevels": [],      # AcceptedEquipmentMinLevels Slot 6
        "exSlotMaxLevels": [],      # UnacceptedEquipmentMaxLevels Slot 6
        "exSlotEquips": [],         # _InclusiveFitting_Equipment Slot 6 (api_req_level == 0)
        "shipInclusiveTypes": [],   # _InclusiveFitting_EquipmentType Slot IS NULL
        "warnings": [],
    }

    try:
        # ------------------------------------------------------------------
        # 1. Ensure base reference entities exist (FK safety, never overwrite)
        # ------------------------------------------------------------------
        exslot_types_set = set(as_int_keys(const_data.get("exslotEquips")))

        existing_eq_types = {r[0] for r in cur.execute("SELECT Id FROM EquipmentTypes")}
        for k, et in (const_data.get("equipTypes") or {}).items():
            et_id = int(k)
            if et_id not in existing_eq_types:
                name = et.get("api_name", f"Type{et_id}") if isinstance(et, dict) else f"Type{et_id}"
                ex_flag = 1 if et_id in exslot_types_set else 0
                cur.execute(
                    "INSERT INTO EquipmentTypes (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ExtraSlotEquippable) VALUES (?, ?, ?, ?, 1, ?)",
                    (et_id, now_ts, now_ts, name, ex_flag),
                )
                existing_eq_types.add(et_id)
                changes["entitiesAdded"]["EquipmentTypes"].append({"id": et_id, "name": name})

        existing_stypes = {r[0] for r in cur.execute("SELECT Id FROM ShipTypes")}
        for k, st in (const_data.get("shipTypes") or {}).items():
            st_id = int(k)
            if st_id not in existing_stypes:
                name = st.get("api_name", f"SType{st_id}") if isinstance(st, dict) else f"SType{st_id}"
                cur.execute(
                    "INSERT INTO ShipTypes (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated) VALUES (?, ?, ?, ?, 1)",
                    (st_id, now_ts, now_ts, name),
                )
                existing_stypes.add(st_id)
                changes["entitiesAdded"]["ShipTypes"].append({"id": st_id, "name": name})

        existing_classes = {r[0] for r in cur.execute("SELECT Id FROM ShipClasses")}
        ships_const = const_data.get("ships") or {}
        # Collect ctypes referenced by ships or exslotEquipShips
        needed_ctypes = set()
        for s in ships_const.values():
            if isinstance(s, dict) and s.get("api_ctype"):
                needed_ctypes.add(int(s["api_ctype"]))
        for ex_rule in (const_data.get("exslotEquipShips") or {}).values():
            if isinstance(ex_rule, dict):
                needed_ctypes.update(as_int_keys(ex_rule.get("api_ctypes")))
        for ctype_id in sorted(needed_ctypes):
            if ctype_id not in existing_classes:
                cur.execute(
                    "INSERT INTO ShipClasses (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated) VALUES (?, ?, ?, ?, 1)",
                    (ctype_id, now_ts, now_ts, f"ctype={ctype_id}"),
                )
                existing_classes.add(ctype_id)
                changes["entitiesAdded"]["ShipClasses"].append({"id": ctype_id})

        existing_ships = {r[0]: r[1] for r in cur.execute("SELECT Id, SpecializationId FROM Ships")}
        for k, s in ships_const.items():
            if not isinstance(s, dict):
                continue
            sid = int(k)
            # Only player ships (KanColle player ship IDs <= 1500, or ships with api_stype in ShipTypes & api_slot_num > 0)
            if sid > 1500:
                continue
            stype = int(s.get("api_stype") or 0)
            ctype = s.get("api_ctype")
            ctype_int = int(ctype) if ctype is not None else None
            if sid not in existing_ships and stype in existing_stypes:
                name = s.get("api_name", f"Ship{sid}")
                cur.execute(
                    "INSERT INTO Ships (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, TypeId, ClassId, SpecializationId) VALUES (?, ?, ?, ?, 1, ?, ?, NULL)",
                    (sid, now_ts, now_ts, name, stype, ctype_int if ctype_int in existing_classes else None),
                )
                existing_ships[sid] = None
                changes["entitiesAdded"]["Ships"].append({"id": sid, "name": name})

        existing_equips = {r[0]: r[1] for r in cur.execute("SELECT Id, TypeId FROM Equipments")}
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
                name = eq.get("api_name", f"Equip{eid}")
                cur.execute(
                    "INSERT INTO Equipments (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, TypeId, ExtraSlotEquippable) VALUES (?, ?, ?, ?, 1, ?, NULL)",
                    (eid, now_ts, now_ts, name, t2),
                )
                existing_equips[eid] = t2
                changes["entitiesAdded"]["Equipments"].append({"id": eid, "name": name, "typeId": t2})

        # Helper name lookups
        def ship_name(sid: int) -> str:
            s = ships_const.get(str(sid))
            if isinstance(s, dict) and s.get("api_name"):
                return s["api_name"]
            row = cur.execute("SELECT Comment FROM Ships WHERE Id=?", (sid,)).fetchone()
            return row[0] if row and row[0] else str(sid)

        def equip_name(eid: int) -> str:
            e = equips_const.get(str(eid))
            if isinstance(e, dict) and e.get("api_name"):
                return e["api_name"]
            row = cur.execute("SELECT Comment FROM Equipments WHERE Id=?", (eid,)).fetchone()
            return row[0] if row and row[0] else str(eid)

        # ------------------------------------------------------------------
        # 2. Sync Slot-level ExclusiveFittings (Slots 1..5) from main.js
        # ------------------------------------------------------------------
        for rule in mainjs_data.get("slotRules") or []:
            sid = int(rule["shipId"])
            slot = int(rule["slot1Based"])
            raw_excl = {int(x) for x in rule["excludedTypeIds"]} & existing_eq_types

            if sid not in existing_ships:
                changes["warnings"].append(f"Skip main.js slot rule for unknown shipId={sid} Slot{slot}")
                continue

            equippable = compute_ship_equippable_types(sid, const_data)
            # Match KCPS native convention: intersect with types this ship can equip at all
            target_excl = sorted(raw_excl & equippable) if equippable else sorted(raw_excl)
            if not target_excl:
                continue

            spec_id = existing_ships.get(sid)
            # Check existing ShipId-level rule first, else ShipSpecializationId-level rule
            row = cur.execute(
                "SELECT Id, Comment FROM ExclusiveFittings WHERE ShipId=? AND Slot=? AND ShipTypeId IS NULL AND ShipClassId IS NULL AND ShipSpecializationId IS NULL",
                (sid, slot),
            ).fetchone()
            via_spec = False
            if row is None and spec_id is not None:
                row = cur.execute(
                    "SELECT Id, Comment FROM ExclusiveFittings WHERE ShipSpecializationId=? AND Slot=?",
                    (spec_id, slot),
                ).fetchone()
                via_spec = row is not None

            if row is None:
                ef_id = new_guid()
                comment = f"[{sid}]{ship_name(sid)}:Slot{slot}"
                cur.execute(
                    "INSERT INTO ExclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES (?, ?, ?, ?, 1, NULL, NULL, NULL, ?, ?)",
                    (ef_id, now_ts, now_ts, comment, sid, slot),
                )
                for tid in target_excl:
                    cur.execute(
                        "INSERT INTO _ExclusiveFitting_EquipmentType (RelatedExclusiveFittingsId, UnacceptedEquipmentTypesId) VALUES (?, ?)",
                        (ef_id, tid),
                    )
                changes["slotExclusions"].append({
                    "action": "added",
                    "shipId": sid,
                    "shipName": ship_name(sid),
                    "slot": slot,
                    "excludedTypes": target_excl,
                    "comment": comment,
                })
            else:
                ef_id, ef_comment = row
                cur_types = {
                    r[0]
                    for r in cur.execute(
                        "SELECT UnacceptedEquipmentTypesId FROM _ExclusiveFitting_EquipmentType WHERE RelatedExclusiveFittingsId=?",
                        (ef_id,),
                    )
                }
                target_set = set(target_excl)
                to_add = sorted(target_set - cur_types)
                # For shared SpecializationId rows (like Ise/Hyuga), never remove existing types; only add missing
                to_remove = [] if via_spec else sorted(cur_types - target_set)
                if to_add or to_remove:
                    for tid in to_add:
                        cur.execute(
                            "INSERT INTO _ExclusiveFitting_EquipmentType (RelatedExclusiveFittingsId, UnacceptedEquipmentTypesId) VALUES (?, ?)",
                            (ef_id, tid),
                        )
                    for tid in to_remove:
                        cur.execute(
                            "DELETE FROM _ExclusiveFitting_EquipmentType WHERE RelatedExclusiveFittingsId=? AND UnacceptedEquipmentTypesId=?",
                            (ef_id, tid),
                        )
                    cur.execute("UPDATE ExclusiveFittings SET ModifiedAt=? WHERE Id=?", (now_ts, ef_id))
                    changes["slotExclusions"].append({
                        "action": "updated",
                        "shipId": sid,
                        "shipName": ship_name(sid),
                        "slot": slot,
                        "addedTypes": to_add,
                        "removedTypes": to_remove,
                        "comment": ef_comment,
                    })

        # ------------------------------------------------------------------
        # 3. Sync SlotEx (Slot=6) MinLevel / MaxLevel & ExSlot ship rules
        #    from api_start2 ($exslotEquipShips & $exslotEquipLimits)
        # ------------------------------------------------------------------
        def get_or_create_slot6_inclusive(ship_id=None, ctype_id=None, stype_id=None):
            if ship_id is not None:
                row = cur.execute(
                    "SELECT Id FROM InclusiveFittings WHERE ShipId=? AND Slot=6 AND ShipTypeId IS NULL AND ShipClassId IS NULL AND ShipSpecializationId IS NULL",
                    (ship_id,),
                ).fetchone()
                if row:
                    return row[0]
                gid = new_guid()
                comment = f"[{ship_id}]{ship_name(ship_id)}:SlotEx:inc"
                cur.execute(
                    "INSERT INTO InclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES (?, ?, ?, ?, 1, NULL, NULL, NULL, ?, 6)",
                    (gid, now_ts, now_ts, comment, ship_id),
                )
                return gid
            if ctype_id is not None:
                row = cur.execute(
                    "SELECT Id FROM InclusiveFittings WHERE ShipClassId=? AND Slot=6 AND ShipId IS NULL AND ShipTypeId IS NULL AND ShipSpecializationId IS NULL",
                    (ctype_id,),
                ).fetchone()
                if row:
                    return row[0]
                gid = new_guid()
                comment = f"ctype={ctype_id}:SlotEx:inc"
                cur.execute(
                    "INSERT INTO InclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES (?, ?, ?, ?, 1, NULL, ?, NULL, NULL, 6)",
                    (gid, now_ts, now_ts, comment, ctype_id),
                )
                return gid
            if stype_id is not None:
                row = cur.execute(
                    "SELECT Id FROM InclusiveFittings WHERE ShipTypeId=? AND Slot=6 AND ShipId IS NULL AND ShipClassId IS NULL AND ShipSpecializationId IS NULL",
                    (stype_id,),
                ).fetchone()
                if row:
                    return row[0]
                gid = new_guid()
                comment = f"stype={stype_id}:SlotEx:inc"
                cur.execute(
                    "INSERT INTO InclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES (?, ?, ?, ?, 1, ?, NULL, NULL, NULL, 6)",
                    (gid, now_ts, now_ts, comment, stype_id),
                )
                return gid
            raise ValueError("One of ship_id, ctype_id, stype_id must be specified")

        def get_or_create_slot6_exclusive(ship_id: int):
            row = cur.execute(
                "SELECT Id FROM ExclusiveFittings WHERE ShipId=? AND Slot=6 AND ShipTypeId IS NULL AND ShipClassId IS NULL AND ShipSpecializationId IS NULL",
                (ship_id,),
            ).fetchone()
            if row:
                return row[0]
            gid = new_guid()
            comment = f"[{ship_id}]{ship_name(ship_id)}:SlotEx:exc"
            cur.execute(
                "INSERT INTO ExclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES (?, ?, ?, ?, 1, NULL, NULL, NULL, ?, 6)",
                (gid, now_ts, now_ts, comment, ship_id),
            )
            return gid

        # Build index of Ships -> ClassId / TypeId for checking if already covered by class/type min-level
        ship_meta_db = {r[0]: (r[1], r[2]) for r in cur.execute("SELECT Id, TypeId, ClassId FROM Ships")}

        exslot_limits = const_data.get("exslotEquipLimits") or {}
        exslot_limit_map = {int(k): set(as_int_keys(v)) for k, v in exslot_limits.items()}

        exslot_ships = const_data.get("exslotEquipShips") or {}
        for eq_key, rule in exslot_ships.items():
            if not isinstance(rule, dict):
                continue
            eid = int(eq_key)
            if eid not in existing_equips:
                continue
            eq_type = existing_equips[eid]
            req_lv = int(rule.get("api_req_level") or 0)
            target_sids = [s for s in as_int_keys(rule.get("api_ship_ids")) if s in existing_ships]
            target_ctypes = [c for c in as_int_keys(rule.get("api_ctypes")) if c in existing_classes]
            target_stypes = [t for t in as_int_keys(rule.get("api_stypes")) if t in existing_stypes]

            if req_lv > 0:
                # 1) Class-level min levels
                for cid in target_ctypes:
                    inc_id = get_or_create_slot6_inclusive(ctype_id=cid)
                    existing_ml = cur.execute(
                        "SELECT Id, MinLevel FROM AcceptedEquipmentMinLevels WHERE InclusiveFittingId=? AND EquipmentId=?",
                        (inc_id, eid),
                    ).fetchone()
                    if existing_ml is None:
                        comment = f"ctype={cid}:SlotEx:inc:[{eid}]{equip_name(eid)}>={req_lv}"
                        cur.execute(
                            "INSERT INTO AcceptedEquipmentMinLevels (Id, CreatedAt, ModifiedAt, Comment, InclusiveFittingId, EquipmentId, MinLevel) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (new_guid(), now_ts, now_ts, comment, inc_id, eid, req_lv),
                        )
                        changes["exSlotMinLevels"].append({"action": "added", "scope": f"ctype={cid}", "equipId": eid, "equipName": equip_name(eid), "minLevel": req_lv})
                    elif existing_ml[1] != req_lv:
                        cur.execute("UPDATE AcceptedEquipmentMinLevels SET MinLevel=?, ModifiedAt=? WHERE Id=?", (req_lv, now_ts, existing_ml[0]))
                        changes["exSlotMinLevels"].append({"action": "updated", "scope": f"ctype={cid}", "equipId": eid, "equipName": equip_name(eid), "oldMinLevel": existing_ml[1], "minLevel": req_lv})

                # 2) ShipType-level min levels
                for stid in target_stypes:
                    if stid == 99:
                        continue
                    inc_id = get_or_create_slot6_inclusive(stype_id=stid)
                    existing_ml = cur.execute(
                        "SELECT Id, MinLevel FROM AcceptedEquipmentMinLevels WHERE InclusiveFittingId=? AND EquipmentId=?",
                        (inc_id, eid),
                    ).fetchone()
                    if existing_ml is None:
                        comment = f"stype={stid}:SlotEx:inc:[{eid}]{equip_name(eid)}>={req_lv}"
                        cur.execute(
                            "INSERT INTO AcceptedEquipmentMinLevels (Id, CreatedAt, ModifiedAt, Comment, InclusiveFittingId, EquipmentId, MinLevel) VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (new_guid(), now_ts, now_ts, comment, inc_id, eid, req_lv),
                        )
                        changes["exSlotMinLevels"].append({"action": "added", "scope": f"stype={stid}", "equipId": eid, "equipName": equip_name(eid), "minLevel": req_lv})
                    elif existing_ml[1] != req_lv:
                        cur.execute("UPDATE AcceptedEquipmentMinLevels SET MinLevel=?, ModifiedAt=? WHERE Id=?", (req_lv, now_ts, existing_ml[0]))
                        changes["exSlotMinLevels"].append({"action": "updated", "scope": f"stype={stid}", "equipId": eid, "equipName": equip_name(eid), "oldMinLevel": existing_ml[1], "minLevel": req_lv})

                # 3) Ship-level min levels (and paired UnacceptedEquipmentMaxLevels if ship has exslotEquipLimit on this type)
                for sid in target_sids:
                    if eq_type in exslot_limit_map.get(sid, set()):
                        # E.g. Hoppou Camo (268, type 27) on ships in exslotEquipLimits:
                        # Type 27 is otherwise exslot-equippable, so KCPS models req_lv=7 via UnacceptedEquipmentMaxLevels (<=6)
                        ef_id = get_or_create_slot6_exclusive(sid)
                        max_unacc = req_lv - 1
                        existing_ul = cur.execute(
                            "SELECT Id, MaxLevel FROM UnacceptedEquipmentMaxLevels WHERE ExclusiveFittingId=? AND EquipmentId=?",
                            (ef_id, eid),
                        ).fetchone()
                        if existing_ul is None:
                            comment = f"[{sid}]{ship_name(sid)}:SlotEx:exc:[{eid}]{equip_name(eid)}<={max_unacc}"
                            cur.execute(
                                "INSERT INTO UnacceptedEquipmentMaxLevels (Id, CreatedAt, ModifiedAt, Comment, ExclusiveFittingId, EquipmentId, MaxLevel) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                (new_guid(), now_ts, now_ts, comment, ef_id, eid, max_unacc),
                            )
                            changes["exSlotMaxLevels"].append({"action": "added", "shipId": sid, "shipName": ship_name(sid), "equipId": eid, "equipName": equip_name(eid), "maxUnacceptedLevel": max_unacc})
                        elif existing_ul[1] != max_unacc:
                            cur.execute("UPDATE UnacceptedEquipmentMaxLevels SET MaxLevel=?, ModifiedAt=? WHERE Id=?", (max_unacc, now_ts, existing_ul[0]))
                            changes["exSlotMaxLevels"].append({"action": "updated", "shipId": sid, "shipName": ship_name(sid), "equipId": eid, "equipName": equip_name(eid), "oldMax": existing_ul[1], "maxUnacceptedLevel": max_unacc})
                    else:
                        # Check if already covered by ctype/stype min-level
                        s_type, s_class = ship_meta_db.get(sid, (None, None))
                        if s_class in target_ctypes or s_type in target_stypes:
                            continue
                        inc_id = get_or_create_slot6_inclusive(ship_id=sid)
                        existing_ml = cur.execute(
                            "SELECT Id, MinLevel FROM AcceptedEquipmentMinLevels WHERE InclusiveFittingId=? AND EquipmentId=?",
                            (inc_id, eid),
                        ).fetchone()
                        if existing_ml is None:
                            comment = f"[{sid}]{ship_name(sid)}:SlotEx:inc:[{eid}]{equip_name(eid)}>={req_lv}"
                            cur.execute(
                                "INSERT INTO AcceptedEquipmentMinLevels (Id, CreatedAt, ModifiedAt, Comment, InclusiveFittingId, EquipmentId, MinLevel) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                (new_guid(), now_ts, now_ts, comment, inc_id, eid, req_lv),
                            )
                            changes["exSlotMinLevels"].append({"action": "added", "scope": f"[{sid}]{ship_name(sid)}", "equipId": eid, "equipName": equip_name(eid), "minLevel": req_lv})
                        elif existing_ml[1] != req_lv:
                            cur.execute("UPDATE AcceptedEquipmentMinLevels SET MinLevel=?, ModifiedAt=? WHERE Id=?", (req_lv, now_ts, existing_ml[0]))
                            changes["exSlotMinLevels"].append({"action": "updated", "scope": f"[{sid}]{ship_name(sid)}", "equipId": eid, "equipName": equip_name(eid), "oldMinLevel": existing_ml[1], "minLevel": req_lv})
                        # Remove unconditional _InclusiveFitting_Equipment if present alongside MinLevel (otherwise MinLevel would be bypassed)
                        has_uncond = cur.execute(
                            "SELECT 1 FROM _InclusiveFitting_Equipment WHERE RelatedInclusiveFittingsId=? AND AcceptedEquipmentsId=?",
                            (inc_id, eid),
                        ).fetchone()
                        if has_uncond:
                            cur.execute(
                                "DELETE FROM _InclusiveFitting_Equipment WHERE RelatedInclusiveFittingsId=? AND AcceptedEquipmentsId=?",
                                (inc_id, eid),
                            )
            else:
                # req_lv == 0: ensure explicitly listed ships have _InclusiveFitting_Equipment
                for sid in target_sids:
                    inc_id = get_or_create_slot6_inclusive(ship_id=sid)
                    has_row = cur.execute(
                        "SELECT 1 FROM _InclusiveFitting_Equipment WHERE RelatedInclusiveFittingsId=? AND AcceptedEquipmentsId=?",
                        (inc_id, eid),
                    ).fetchone()
                    if not has_row:
                        # Check if already covered by class/stype SlotEx inclusive
                        s_type, s_class = ship_meta_db.get(sid, (None, None))
                        covered = False
                        if s_class is not None:
                            c_cov = cur.execute(
                                """SELECT 1 FROM InclusiveFittings inc
                                   JOIN _InclusiveFitting_Equipment ie ON ie.RelatedInclusiveFittingsId = inc.Id
                                   WHERE inc.ShipClassId=? AND inc.Slot=6 AND ie.AcceptedEquipmentsId=?""",
                                (s_class, eid),
                            ).fetchone()
                            if c_cov:
                                covered = True
                        if not covered:
                            cur.execute(
                                "INSERT INTO _InclusiveFitting_Equipment (AcceptedEquipmentsId, RelatedInclusiveFittingsId) VALUES (?, ?)",
                                (eid, inc_id),
                            )
                            changes["exSlotEquips"].append({"shipId": sid, "shipName": ship_name(sid), "equipId": eid, "equipName": equip_name(eid)})

        # ------------------------------------------------------------------
        # 4. Verify $equipShip extra types are present in InclusiveFittings
        #    (Slot IS NULL) for any newly-added ships
        # ------------------------------------------------------------------
        equip_ship_const = const_data.get("equipShip") or {}
        stypes_const = const_data.get("shipTypes") or {}
        for sid_str, s_rule in equip_ship_const.items():
            sid = int(sid_str)
            if sid not in existing_ships or not isinstance(s_rule, dict):
                continue
            eq_type_map = s_rule.get("api_equip_type") or {}
            # Base types allowed by ShipType
            s_info = ships_const.get(sid_str) or {}
            stype_id = s_info.get("api_stype")
            base_types = set()
            if stype_id is not None and str(stype_id) in stypes_const:
                base_types = {int(k) for k, v in (stypes_const[str(stype_id)].get("api_equip_type") or {}).items() if v}
            # Extra types granted to this ship (null means whole type allowed)
            extra_whole_types = {int(k) for k, v in eq_type_map.items() if v is None and int(k) in existing_eq_types} - base_types
            if not extra_whole_types:
                continue

            # Collect all types already granted to this ship via ShipId / SpecializationId / ClassId / ShipTypeId (Slot IS NULL)
            s_type_db, s_class_db = ship_meta_db.get(sid, (None, None))
            spec_id = existing_ships.get(sid)
            covered_ids = []
            for r in cur.execute(
                "SELECT Id FROM InclusiveFittings WHERE Slot IS NULL AND (ShipId=? OR (ShipSpecializationId IS NOT NULL AND ShipSpecializationId=?) OR (ShipClassId IS NOT NULL AND ShipClassId=?) OR (ShipTypeId IS NOT NULL AND ShipTypeId=?))",
                (sid, spec_id, s_class_db, s_type_db),
            ):
                covered_ids.append(r[0])

            cur_t = set()
            for cid in covered_ids:
                for r in cur.execute(
                    "SELECT AcceptedEquipmentTypesId FROM _InclusiveFitting_EquipmentType WHERE RelatedInclusiveFittingsId=?",
                    (cid,),
                ):
                    cur_t.add(r[0])

            missing_t = sorted(extra_whole_types - cur_t)
            if missing_t:
                row = cur.execute(
                    "SELECT Id FROM InclusiveFittings WHERE ShipId=? AND Slot IS NULL AND ShipTypeId IS NULL AND ShipClassId IS NULL AND ShipSpecializationId IS NULL",
                    (sid,),
                ).fetchone()
                if row is None:
                    inc_id = new_guid()
                    comment = f"[{sid}]{ship_name(sid)}"
                    cur.execute(
                        "INSERT INTO InclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES (?, ?, ?, ?, 1, NULL, NULL, NULL, ?, NULL)",
                        (inc_id, now_ts, now_ts, comment, sid),
                    )
                else:
                    inc_id = row[0]
                for tid in missing_t:
                    cur.execute(
                        "INSERT INTO _InclusiveFitting_EquipmentType (AcceptedEquipmentTypesId, RelatedInclusiveFittingsId) VALUES (?, ?)",
                        (tid, inc_id),
                    )
                cur.execute("UPDATE InclusiveFittings SET ModifiedAt=? WHERE Id=?", (now_ts, inc_id))
                changes["shipInclusiveTypes"].append({
                    "shipId": sid,
                    "shipName": ship_name(sid),
                    "addedTypes": missing_t,
                })

        # ------------------------------------------------------------------
        # 5. Integrity & Foreign-Key self-check
        # ------------------------------------------------------------------
        fk_errors = cur.execute("PRAGMA foreign_key_check;").fetchall()
        if fk_errors:
            raise RuntimeError(f"Foreign key check failed ({len(fk_errors)} violations): {fk_errors[:5]}")
        integ = cur.execute("PRAGMA integrity_check;").fetchall()
        if integ != [("ok",)]:
            raise RuntimeError(f"SQLite integrity check failed: {integ}")

        # Summary counts
        total_changes = (
            sum(len(v) for v in changes["entitiesAdded"].values())
            + len(changes["slotExclusions"])
            + len(changes["exSlotMinLevels"])
            + len(changes["exSlotMaxLevels"])
            + len(changes["exSlotEquips"])
            + len(changes["shipInclusiveTypes"])
        )

        if dry_run or total_changes == 0:
            conn.rollback()
        else:
            conn.commit()
            bdir = backup_dir or (db_path.parent / "backups")
            bdir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            backup_path = bdir / f"GameConstants_{stamp}.sqlite3"
            shutil.copy2(db_path, backup_path)
            changes["backupPath"] = str(backup_path)

            dst_conn = sqlite3.connect(db_path)
            try:
                conn.backup(dst_conn)
            finally:
                dst_conn.close()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    changes["totalChanges"] = total_changes
    changes["integrityCheck"] = "ok"
    changes["foreignKeyCheck"] = "ok"
    return changes


def load_rules_data(rules_json: str | None, rules_urls: list[str] | None) -> tuple[dict, str]:
    errors = []
    for url in (rules_urls or []):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "KCPS-GameConstantsSync/1.0"})
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw = resp.read().decode("utf-8-sig")
            data = json.loads(raw)
            if isinstance(data, dict) and isinstance(data.get("slotRules"), list):
                return data, f"remote:{url}"
            errors.append(f"{url}: invalid slot_exclusions schema")
        except Exception as exc:
            errors.append(f"{url}: {exc}")

    if rules_json:
        p = pathlib.Path(rules_json)
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        return data, f"file:{p}"

    raise RuntimeError("Failed to load slot_exclusions rules: " + "; ".join(errors or ["no source specified"]))


def main():
    parser = argparse.ArgumentParser(description="Sync KCPS GameConstants.sqlite3 from slot_exclusions.json and api_start2")
    parser.add_argument("--db", required=True, help="Path to GameConstants.sqlite3")
    parser.add_argument("--const-json", required=True, help="Path to normalized api_start2 const JSON")
    parser.add_argument("--mainjs-rules-json", "--rules-json", dest="rules_json", default=None, help="Path to local slot_exclusions.json")
    parser.add_argument("--rules-url", action="append", default=[], help="Remote URL(s) to fetch slot_exclusions.json (repeatable, tried in order before local fallback)")
    parser.add_argument("--backup-dir", default=None, help="Directory for timestamped backups")
    parser.add_argument("--dry-run", action="store_true", help="Simulate sync without modifying the database")
    parser.add_argument("--report-out", default=None, help="Optional path to write JSON summary report")
    args = parser.parse_args()

    const_data = json.loads(pathlib.Path(args.const_json).read_text(encoding="utf-8-sig"))
    mainjs_data, rules_source = load_rules_data(args.rules_json, args.rules_url)

    report = sync_database(
        db_path=pathlib.Path(args.db),
        const_data=const_data,
        mainjs_data=mainjs_data,
        dry_run=args.dry_run,
        backup_dir=pathlib.Path(args.backup_dir) if args.backup_dir else None,
    )
    report["rulesSource"] = rules_source
    report["rulesGeneratedAt"] = mainjs_data.get("generatedAt")
    report["rulesMainJsSha256"] = mainjs_data.get("mainJsSha256")

    out_text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report_out:
        pathlib.Path(args.report_out).write_text(out_text, encoding="utf-8")
    sys.stdout.write(out_text + "\n")


if __name__ == "__main__":
    main()
