#!/usr/bin/env node
/**
 * extract_mainjs_rules.mjs
 *
 * Extracts official KanColle slot-level equipment exclusion rules and EquipType enum
 * directly from kcs2/js/main.js by dynamically locating & executing the obfuscator
 * string decoder, EquipType enum, and SlotUtil.excludeEquipList in an isolated Node vm.
 *
 * Two modes:
 *   1. With --ships-json <path>: evaluates all player ships from api_start2 (attaches ship names).
 *   2. Standalone / Cloud CI mode (no --ships-json, optional --scan-max 1500):
 *      scans shipId = 1..1500 x slot 0..4 with zero login/cookie/api_start2 dependency!
 *
 * Usage:
 *   node extract_mainjs_rules.mjs --main-js <main.js> [--ships-json <ships.json>] [--scan-max 1500] [--out <slot_exclusions.json>]
 */

import crypto from 'node:crypto';
import fs from 'node:fs';
import vm from 'node:vm';

function parseArgs(argv) {
  const args = {};
  for (let i = 2; i < argv.length; i++) {
    const a = argv[i];
    if (a.startsWith('--')) {
      const key = a.slice(2);
      const val = argv[i + 1] && !argv[i + 1].startsWith('--') ? argv[++i] : 'true';
      args[key] = val;
    }
  }
  return args;
}

function buildStringDecoder(src) {
  const umdIdx = src.indexOf(',!function(');
  if (umdIdx < 0) {
    throw new Error('Cannot locate UMD boundary (,!function() after obfuscator header in main.js');
  }
  const topCode = src.slice(0, umdIdx) + ');';

  const decoderMatch = topCode.match(/^function\s+([a-zA-Z0-9_$]+)\s*\(/);
  if (!decoderMatch) {
    throw new Error('Cannot locate top-level string decoder function in main.js');
  }
  const decoderName = decoderMatch[1];

  const arrMatch = topCode.match(/const\s+[a-zA-Z0-9_$]+\s*=\s*([a-zA-Z0-9_$]+)\(\)/);
  if (!arrMatch) {
    throw new Error('Cannot locate string array function call inside decoder');
  }
  const arrFnName = arrMatch[1];

  const arrFnIdx = src.lastIndexOf(`function ${arrFnName}(`);
  if (arrFnIdx < 0) {
    throw new Error(`Cannot locate string array function definition: function ${arrFnName}(`);
  }
  const arrFnCode = src.slice(arrFnIdx).replace(/;\s*$/, '') + ';';

  const offsetMatch = topCode.match(/=\s*[a-zA-Z0-9_$]+\s*-\s*(0x[0-9a-fA-F]+|\d+)/);
  if (!offsetMatch) {
    throw new Error('Cannot locate string array index offset in decoder');
  }
  const offset = Number(offsetMatch[1]);

  const ctx = vm.createContext({ decodeURIComponent, String, parseInt });
  vm.runInContext(`${arrFnCode}\n${topCode}\nglobalThis.__decode = ${decoderName};\nglobalThis.__arr = ${arrFnName};`, ctx);

  const rawArr = ctx.__arr();
  const strToIdx = new Map();
  for (let i = 0; i < rawArr.length; i++) {
    try {
      const s = ctx.__decode(i + offset);
      if (!strToIdx.has(s)) strToIdx.set(s, i + offset);
    } catch {
      // Ignore non-string entries
    }
  }

  function decode(num) {
    return ctx.__decode(num);
  }

  function deobfChunk(chunk) {
    const aliases = new Set([decoderName]);
    let changed = true;
    while (changed) {
      changed = false;
      const re = /\b([a-zA-Z0-9_$]+)\s*=\s*([a-zA-Z0-9_$]+)\b/g;
      let m;
      while ((m = re.exec(chunk)) !== null) {
        if (aliases.has(m[2]) && !aliases.has(m[1])) {
          aliases.add(m[1]);
          changed = true;
        }
      }
    }
    const aliasPat = Array.from(aliases)
      .map((a) => a.replace(/\$/g, '\\$'))
      .join('|');
    const callRe = new RegExp(`\\b(?:${aliasPat})\\((0x[0-9a-fA-F]+|\\d+)\\)`, 'g');
    return chunk.replace(callRe, (full, num) => {
      try {
        return JSON.stringify(decode(Number(num)));
      } catch {
        return full;
      }
    });
  }

  return { decoderName, arrFnName, offset, totalStrings: strToIdx.size, strToIdx, decode, deobfChunk };
}

function extractWebpackModuleAt(src, hitPos) {
  const strictPos = src.lastIndexOf("'use strict'", hitPos);
  if (strictPos < 0) {
    throw new Error(`Cannot locate 'use strict' before offset ${hitPos}`);
  }
  const braceOpen = src.lastIndexOf('{', strictPos);
  if (braceOpen < 0) {
    throw new Error(`Cannot locate module opening brace before offset ${strictPos}`);
  }
  let headerStart = braceOpen;
  while (headerStart > 0 && src[headerStart] !== '(') headerStart--;
  while (headerStart > 0 && /[0-9a-fA-Fx$_]/.test(src[headerStart - 1])) headerStart--;

  let depth = 0;
  let inStr = null;
  let escaped = false;
  let endPos = -1;
  for (let i = braceOpen; i < src.length; i++) {
    const ch = src[i];
    if (inStr) {
      if (escaped) {
        escaped = false;
      } else if (ch === '\\') {
        escaped = true;
      } else if (ch === inStr) {
        inStr = null;
      }
      continue;
    }
    if (ch === "'" || ch === '"' || ch === '`') {
      inStr = ch;
    } else if (ch === '{') {
      depth++;
    } else if (ch === '}') {
      depth--;
      if (depth === 0) {
        endPos = i + 1;
        break;
      }
    }
  }
  if (endPos < 0) {
    throw new Error(`Unbalanced braces while extracting module at ${hitPos}`);
  }
  const modText = src.slice(headerStart, endPos);
  const bodyText = src.slice(braceOpen + 1, endPos - 1);
  const paramsMatch = src.slice(headerStart, braceOpen).match(/\(([^)]*)\)/);
  const params = paramsMatch ? paramsMatch[1].split(',').map((s) => s.trim()).filter(Boolean) : [];
  return { headerStart, braceOpen, endPos, params, modText, bodyText };
}

function extractEquipTypeEnum(src, dec) {
  const keyIdx = dec.strToIdx.get('_01_SYOUKOUKEI');
  const modKeyIdx = dec.strToIdx.get('EquipType');
  if (keyIdx === undefined || modKeyIdx === undefined) {
    throw new Error('Cannot find EquipType / _01_SYOUKOUKEI in main.js string table');
  }
  const hex = '0x' + keyIdx.toString(16);
  const re = new RegExp(`\\(${hex}\\)`, 'g');
  let m;
  while ((m = re.exec(src)) !== null) {
    const mod = extractWebpackModuleAt(src, m.index);
    const decoded = dec.deobfChunk(mod.bodyText);
    if (decoded.includes('"EquipType"=void 0x0') || decoded.includes('["EquipType"]=void 0')) {
      const exportsObj = {};
      const modObj = { exports: exportsObj };
      const fn = new vm.Script(`(function(${mod.params.join(',')}){${decoded}})`);
      const sandbox = vm.createContext({ [dec.decoderName]: dec.decode });
      const compiled = fn.runInContext(sandbox);
      compiled(modObj, exportsObj, () => ({}));
      const equipType = exportsObj.EquipType || modObj.exports.EquipType;
      if (equipType && equipType._01_SYOUKOUKEI === 1) {
        const clean = {};
        for (const [k, v] of Object.entries(equipType)) {
          if (typeof v === 'number') clean[k] = v;
        }
        return clean;
      }
    }
  }
  throw new Error('Failed to extract EquipType enum from main.js');
}

function extractSlotExclusions(src, dec, equipTypeEnum, shipMetaList, allEquipTypeIds) {
  const keyIdx = dec.strToIdx.get('excludeEquipList');
  if (keyIdx === undefined) {
    throw new Error('Cannot find excludeEquipList in main.js string table');
  }
  const hex = '0x' + keyIdx.toString(16);
  const re = new RegExp(`\\(${hex}\\)`, 'g');
  let slotUtilMod = null;
  let decodedBody = null;
  let m;
  while ((m = re.exec(src)) !== null) {
    const mod = extractWebpackModuleAt(src, m.index);
    const decBody = dec.deobfChunk(mod.bodyText);
    if (decBody.includes('"SlotUtil"') && decBody.includes('"excludeEquipList"')) {
      slotUtilMod = mod;
      decodedBody = decBody;
      break;
    }
  }
  if (!slotUtilMod || !decodedBody) {
    throw new Error('Failed to locate SlotUtil module containing excludeEquipList');
  }

  const specialEquipRemaps = [];
  const remapRe = /(0x[0-9a-fA-F]+|\d+)\s*===\s*[a-zA-Z0-9_$]+\["mstID"\]\s*\?\s*[a-zA-Z0-9_$]+\["EquipType"\]\["([^"]+)"\]/g;
  let rm;
  while ((rm = remapRe.exec(decodedBody)) !== null) {
    const eqId = Number(rm[1]);
    const targetTypeName = rm[2];
    specialEquipRemaps.push({
      equipmentId: eqId,
      targetEquipTypeName: targetTypeName,
      targetEquipTypeId: equipTypeEnum[targetTypeName] ?? null,
    });
  }

  let currentShipMstId = 0;
  let currentShipType = 0;
  let currentShipCtype = 0;
  const mockRoot = {
    default: {
      model: {
        ship: {
          get: () => ({
            mstID: currentShipMstId,
            shipTypeID: currentShipType,
            ctype: currentShipCtype,
          }),
        },
        slot: {
          getEquipTypeAll: () => allEquipTypeIds.map((id) => ({ id })),
          getEquipTypeIdAllSp: () => allEquipTypeIds.slice(),
        },
      },
    },
  };

  const sharedDep = {
    __esModule: true,
    default: mockRoot.default,
    EquipType: equipTypeEnum,
    SlotConst: { FILTERING_CATEGORIES: {}, FILTERING_DETAIL_CATEGORIES: {} },
    SlotSetState: { SET: 1, UNSET: 0 },
    TargetSlotType: { NORMAL: 0, EXTRA: 1 },
  };
  const mockRequire = () => sharedDep;

  const exportsObj = {};
  const modObj = { exports: exportsObj };
  const sandbox = vm.createContext({
    [dec.decoderName]: dec.decode,
    Set,
    Array,
    Object,
    Number,
    Math,
    parseInt,
    console,
  });
  const compiled = new vm.Script(`(function(${slotUtilMod.params.join(',')}){${decodedBody}})`).runInContext(sandbox);
  compiled(modObj, exportsObj, mockRequire);

  const slotUtil = exportsObj.SlotUtil || modObj.exports.SlotUtil;
  if (!slotUtil || typeof slotUtil.excludeEquipList !== 'function') {
    throw new Error('SlotUtil.excludeEquipList was not exported after sandbox execution');
  }

  const slotRules = [];
  for (const ship of shipMetaList) {
    currentShipMstId = ship.id;
    currentShipType = ship.stype ?? 0;
    currentShipCtype = ship.ctype ?? 0;
    const maxSlots = Math.max(ship.slotNum ?? 5, 5);
    for (let slotIdx = 0; slotIdx < maxSlots; slotIdx++) {
      const excluded = slotUtil.excludeEquipList(ship.id, slotIdx, false);
      if (Array.isArray(excluded) && excluded.length > 0) {
        const uniq = Array.from(new Set(excluded.filter((x) => typeof x === 'number'))).sort((a, b) => a - b);
        if (uniq.length > 0) {
          const entry = {
            shipId: ship.id,
            slot1Based: slotIdx + 1,
            excludedTypeIds: uniq,
          };
          if (ship.name) entry.shipName = ship.name;
          slotRules.push(entry);
        }
      }
    }
  }

  return { slotRules, specialEquipRemaps };
}

function main() {
  const args = parseArgs(process.argv);
  if (!args['main-js']) {
    console.error('Usage: node extract_mainjs_rules.mjs --main-js <main.js> [--ships-json <ships.json>] [--scan-max 1500] [--out <out.json>]');
    process.exit(2);
  }

  const mainJsPath = args['main-js'];
  const stat = fs.statSync(mainJsPath);
  const buf = fs.readFileSync(mainJsPath);
  const mainJsSha256 = crypto.createHash('sha256').update(buf).digest('hex');
  const src = buf.toString('utf8');

  let shipMetaList = [];
  let allEquipTypeIds = [];
  let scanMode = 'standalone-range';

  if (args['ships-json']) {
    const shipsInput = JSON.parse(fs.readFileSync(args['ships-json'], 'utf8'));
    shipMetaList = shipsInput.ships || [];
    allEquipTypeIds = shipsInput.equipTypeIds || [];
    scanMode = 'ships-json';
  } else {
    const scanMax = Number(args['scan-max'] || 1500);
    for (let id = 1; id <= scanMax; id++) {
      shipMetaList.push({ id, slotNum: 5 });
    }
  }

  const dec = buildStringDecoder(src);
  const equipTypeEnum = extractEquipTypeEnum(src, dec);

  const mergedTypeIds = Array.from(
    new Set([
      ...allEquipTypeIds,
      ...Object.values(equipTypeEnum).filter((v) => typeof v === 'number' && v > 0),
    ])
  ).sort((a, b) => a - b);

  const { slotRules, specialEquipRemaps } = extractSlotExclusions(
    src,
    dec,
    equipTypeEnum,
    shipMetaList,
    mergedTypeIds
  );

  const result = {
    schemaVersion: 1,
    generatedAt: new Date().toISOString(),
    scanMode,
    mainJsSha256,
    mainJsSize: stat.size,
    mainJsMtime: stat.mtime.toISOString(),
    equipTypeEnumCount: Object.keys(equipTypeEnum).length,
    slotRuleCount: slotRules.length,
    slotRules,
    specialEquipRemaps,
  };

  const jsonText = JSON.stringify(result, null, 2);
  if (args.out) {
    fs.writeFileSync(args.out, jsonText, 'utf8');
  } else {
    process.stdout.write(jsonText);
  }
}

main();
