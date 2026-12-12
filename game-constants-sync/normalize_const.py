#!/usr/bin/env python3
"""
normalize_const.py

Normalizes either:
  - poi live /const JSON (keys: $ships, $shipTypes, $equips, $equipTypes, $equipShip, $exslotEquips, $exslotEquipShips, $exslotEquipLimits)
  - KCPS offline data/Cache.json (response['/kcsapi/api_start2/getData'])

Outputs:
  1. --out-const: normalized const JSON for sync_game_constants.py
  2. --out-ships: compact ship list + equipTypeIds JSON for extract_mainjs_rules.mjs
"""

import argparse
import json
import pathlib


def list_or_dict_to_map(obj, id_field: str) -> dict:
    if isinstance(obj, dict):
        return {str(k): v for k, v in obj.items()}
    if isinstance(obj, list):
        out = {}
        for item in obj:
            if isinstance(item, dict) and id_field in item:
                out[str(item[id_field])] = item
        return out
    return {}


def normalize_poi_const(raw: dict) -> dict:
    # poi-plugin-kcps-terminal /data?type=const (or similar) returns keys with '$' prefix
    return {
        "source": "poi-live",
        "ships": list_or_dict_to_map(raw.get("$ships") or raw.get("ships") or {}, "api_id"),
        "shipTypes": list_or_dict_to_map(raw.get("$shipTypes") or raw.get("shipTypes") or {}, "api_id"),
        "equips": list_or_dict_to_map(raw.get("$equips") or raw.get("equips") or {}, "api_id"),
        "equipTypes": list_or_dict_to_map(raw.get("$equipTypes") or raw.get("equipTypes") or {}, "api_id"),
        "equipShip": list_or_dict_to_map(raw.get("$equipShip") or raw.get("equipShip") or {}, "api_ship_id"),
        "exslotEquips": raw.get("$exslotEquips") or raw.get("exslotEquips") or [],
        "exslotEquipShips": raw.get("$exslotEquipShips") or raw.get("exslotEquipShips") or {},
        "exslotEquipLimits": raw.get("$exslotEquipLimits") or raw.get("exslotEquipLimits") or {},
    }


def normalize_cache_json(cache: dict) -> dict:
    resp = cache.get("response") or {}
    start2 = resp.get("/kcsapi/api_start2/getData")
    if isinstance(start2, dict) and "api_data" in start2:
        start2 = start2["api_data"]
    if not isinstance(start2, dict):
        raise ValueError("Cache.json does not contain response['/kcsapi/api_start2/getData']")

    # api_mst_equip_ship can be a list of {api_ship_id, api_equip_type} or a dict
    raw_eq_ship = start2.get("api_mst_equip_ship") or {}
    if isinstance(raw_eq_ship, list):
        equip_ship = {str(x["api_ship_id"]): x for x in raw_eq_ship if isinstance(x, dict) and "api_ship_id" in x}
    elif isinstance(raw_eq_ship, dict):
        equip_ship = {str(k): v for k, v in raw_eq_ship.items()}
    else:
        equip_ship = {}

    raw_limit_ex = start2.get("api_mst_equip_limit_exslot") or {}
    if isinstance(raw_limit_ex, list):
        exslot_limits = {}
        for x in raw_limit_ex:
            if isinstance(x, dict) and "api_ship_id" in x:
                exslot_limits[str(x["api_ship_id"])] = x.get("api_equip_type") or x.get("api_equip_types") or []
    elif isinstance(raw_limit_ex, dict):
        exslot_limits = {str(k): v for k, v in raw_limit_ex.items()}
    else:
        exslot_limits = {}

    return {
        "source": "cache-json",
        "ships": list_or_dict_to_map(start2.get("api_mst_ship") or [], "api_id"),
        "shipTypes": list_or_dict_to_map(start2.get("api_mst_stype") or [], "api_id"),
        "equips": list_or_dict_to_map(start2.get("api_mst_slotitem") or [], "api_id"),
        "equipTypes": list_or_dict_to_map(start2.get("api_mst_slotitem_equiptype") or [], "api_id"),
        "equipShip": equip_ship,
        "exslotEquips": start2.get("api_mst_equip_exslot") or [],
        "exslotEquipShips": start2.get("api_mst_equip_exslot_ship") or {},
        "exslotEquipLimits": exslot_limits,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, help="Raw poi /const JSON or Cache.json")
    parser.add_argument("--mode", choices=["auto", "poi", "cache"], default="auto")
    parser.add_argument("--out-const", required=True)
    parser.add_argument("--out-ships", required=True)
    args = parser.parse_args()

    raw = json.loads(pathlib.Path(args.input).read_text(encoding="utf-8-sig"))
    mode = args.mode
    if mode == "auto":
        mode = "cache" if ("response" in raw and "/kcsapi/api_start2/getData" in (raw.get("response") or {})) else "poi"

    norm = normalize_cache_json(raw) if mode == "cache" else normalize_poi_const(raw)
    pathlib.Path(args.out_const).write_text(json.dumps(norm, ensure_ascii=False), encoding="utf-8")

    # Build compact ship list for main.js sandbox evaluation (player ships id <= 1500)
    ships_out = []
    for k, s in norm["ships"].items():
        if not isinstance(s, dict):
            continue
        sid = int(k)
        if sid > 1500:
            continue
        ships_out.append({
            "id": sid,
            "name": s.get("api_name", ""),
            "stype": int(s.get("api_stype") or 0),
            "ctype": int(s.get("api_ctype") or 0),
            "slotNum": int(s.get("api_slot_num") or 0),
        })
    ships_out.sort(key=lambda x: x["id"])

    equip_type_ids = sorted(int(k) for k in norm["equipTypes"].keys())
    pathlib.Path(args.out_ships).write_text(
        json.dumps({"ships": ships_out, "equipTypeIds": equip_type_ids}, ensure_ascii=False),
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
