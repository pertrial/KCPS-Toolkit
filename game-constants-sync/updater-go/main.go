package main

import (
	"bufio"
	"bytes"
	"crypto/rand"
	"database/sql"
	_ "embed"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"time"

	_ "modernc.org/sqlite"
)

//go:embed slot_exclusions.json
var embeddedSlotExclusions []byte

// Default cloud rule mirrors hosted by pertrial/KCPS-Toolkit (jsDelivr CDN first for China access, then GitHub Raw)
var defaultRemoteRulesURLs = []string{
	"https://cdn.jsdelivr.net/gh/pertrial/KCPS-Toolkit@main/data/slot_exclusions.json",
	"https://raw.githubusercontent.com/pertrial/KCPS-Toolkit/main/data/slot_exclusions.json",
}

// ---------- Data Models ----------

type SlotExclusionFile struct {
	SchemaVersion      int                  `json:"schemaVersion"`
	GeneratedAt        string               `json:"generatedAt"`
	MainJsSha256       string               `json:"mainJsSha256"`
	SlotRuleCount      int                  `json:"slotRuleCount"`
	SlotRules          []SlotExclusionRule  `json:"slotRules"`
	SpecialEquipRemaps []SpecialEquipRemap  `json:"specialEquipRemaps"`
}

type SlotExclusionRule struct {
	ShipID          int    `json:"shipId"`
	ShipName        string `json:"shipName,omitempty"`
	Slot1Based      int    `json:"slot1Based"`
	ExcludedTypeIDs []int  `json:"excludedTypeIds"`
}

type SpecialEquipRemap struct {
	EquipmentID         int    `json:"equipmentId"`
	TargetEquipTypeName string `json:"targetEquipTypeName"`
	TargetEquipTypeID   int    `json:"targetEquipTypeId"`
}

type ShipMaster struct {
	ID      int
	Name    string
	SType   int
	CType   int
	SlotNum int
}

type ShipTypeMaster struct {
	ID        int
	Name      string
	EquipType map[int]bool
}

type EquipMaster struct {
	ID     int
	Name   string
	TypeID int
}

type EquipTypeMaster struct {
	ID   int
	Name string
}

type ExSlotShipRule struct {
	ShipIDs  []int
	CTypes   []int
	STypes   []int
	ReqLevel int
}

type NormalizedConst struct {
	Source            string
	SourceTime        string
	Ships             map[int]ShipMaster
	ShipTypes         map[int]ShipTypeMaster
	Equips            map[int]EquipMaster
	EquipTypes        map[int]EquipTypeMaster
	EquipShip         map[int]map[int][]int // shipId -> equipTypeId -> nil (whole type) or allowed equipIds
	ExSlotEquips      map[int]bool
	ExSlotEquipShips  map[int]ExSlotShipRule
	ExSlotEquipLimits map[int]map[int]bool
}

type SyncReport struct {
	Mode               string            `json:"mode"`
	DataSource         string            `json:"dataSource"`
	DataSourceTime     string            `json:"dataSourceTime"`
	RulesSource        string            `json:"rulesSource"`
	RulesGeneratedAt   string            `json:"rulesGeneratedAt"`
	DBPath             string            `json:"dbPath"`
	BackupPath         string            `json:"backupPath,omitempty"`
	KCPSRunning        bool              `json:"kcpsRunning"`
	TotalChanges       int               `json:"totalChanges"`
	ForeignKeyCheck    string            `json:"foreignKeyCheck"`
	IntegrityCheck     string            `json:"integrityCheck"`
	EntitiesAdded      map[string]int    `json:"entitiesAdded"`
	SlotExclusions     []string          `json:"slotExclusions"`
	ExSlotMinLevels    []string          `json:"exSlotMinLevels"`
	ExSlotMaxLevels    []string          `json:"exSlotMaxLevels"`
	ExSlotEquips       []string          `json:"exSlotEquips"`
	ShipInclusiveTypes []string          `json:"shipInclusiveTypes"`
	Warnings           []string          `json:"warnings"`
}

// ---------- Helpers ----------

func stripBOM(b []byte) []byte {
	return bytes.TrimPrefix(b, []byte{0xEF, 0xBB, 0xBF})
}

func utcNowEF() string {
	return time.Now().UTC().Format("2006-01-02 15:04:05.000000") + "0"
}

func newGUID() string {
	var b [16]byte
	_, _ = rand.Read(b[:])
	b[6] = (b[6] & 0x0f) | 0x40
	b[8] = (b[8] & 0x3f) | 0x80
	return fmt.Sprintf("%08X-%04X-%04X-%04X-%012X",
		b[0:4], b[4:6], b[6:8], b[8:10], b[10:16])
}

func asInt(v any) (int, bool) {
	switch x := v.(type) {
	case float64:
		return int(x), true
	case int:
		return x, true
	case int64:
		return int(x), true
	case json.Number:
		i, err := x.Int64()
		return int(i), err == nil
	case string:
		i, err := strconv.Atoi(strings.TrimSpace(x))
		return i, err == nil
	default:
		return 0, false
	}
}

func asString(v any) string {
	if s, ok := v.(string); ok {
		return s
	}
	return ""
}

func parseIntKeysOrList(v any) []int {
	seen := map[int]bool{}
	switch x := v.(type) {
	case map[string]any:
		for k, val := range x {
			if val == nil || val == true {
				if id, ok := asInt(k); ok {
					seen[id] = true
				}
			} else if n, ok := asInt(val); ok && n != 0 {
				if id, ok := asInt(k); ok {
					seen[id] = true
				}
			}
		}
	case []any:
		for _, item := range x {
			if id, ok := asInt(item); ok {
				seen[id] = true
			}
		}
	}
	out := make([]int, 0, len(seen))
	for k := range seen {
		out = append(out, k)
	}
	sort.Ints(out)
	return out
}

func joinInts(nums []int) string {
	parts := make([]string, len(nums))
	for i, n := range nums {
		parts[i] = strconv.Itoa(n)
	}
	return strings.Join(parts, ",")
}

func copyFile(src, dst string) error {
	in, err := os.Open(src)
	if err != nil {
		return err
	}
	defer in.Close()
	if err := os.MkdirAll(filepath.Dir(dst), 0755); err != nil {
		return err
	}
	out, err := os.Create(dst)
	if err != nil {
		return err
	}
	defer out.Close()
	if _, err := io.Copy(out, in); err != nil {
		return err
	}
	return out.Sync()
}

// ---------- Discovery ----------

func findKCPSRootAndDB(explicitDB string) (kcpsRoot string, dbPath string, err error) {
	if explicitDB != "" {
		abs, e := filepath.Abs(explicitDB)
		if e != nil {
			return "", "", e
		}
		if _, statErr := os.Stat(abs); statErr != nil {
			return "", "", fmt.Errorf("未找到指定的数据库文件: %s", abs)
		}
		// Guess KCPS root: parent of data/
		parent := filepath.Dir(abs)
		if strings.EqualFold(filepath.Base(parent), "data") {
			return filepath.Dir(parent), abs, nil
		}
		return parent, abs, nil
	}

	candidates := []string{}
	if exe, e := os.Executable(); e == nil {
		dir := filepath.Dir(exe)
		for i := 0; i < 4; i++ {
			candidates = append(candidates, dir)
			next := filepath.Dir(dir)
			if next == dir {
				break
			}
			dir = next
		}
	}
	if wd, e := os.Getwd(); e == nil {
		dir := wd
		for i := 0; i < 4; i++ {
			candidates = append(candidates, dir)
			next := filepath.Dir(dir)
			if next == dir {
				break
			}
			dir = next
		}
	}

	seen := map[string]bool{}
	for _, root := range candidates {
		if seen[root] {
			continue
		}
		seen[root] = true
		p := filepath.Join(root, "data", "GameConstants.sqlite3")
		if _, statErr := os.Stat(p); statErr == nil {
			return root, p, nil
		}
	}
	return "", "", fmt.Errorf("未自动找到 data\\GameConstants.sqlite3。\n请将本程序放到 KCPS 根目录（与 default.json 同级）后双击，或使用 --db 参数指定路径。")
}

func parseKCPSConfigConn(kcpsRoot string) (host string, port int, token string, ok bool) {
	cfgPath := filepath.Join(kcpsRoot, "config.json")
	raw, err := os.ReadFile(cfgPath)
	if err != nil {
		return "", 0, "", false
	}
	s := string(stripBOM(raw))
	reHost := regexp.MustCompile(`(?m)["']?Host["']?\s*:\s*"([^"]+)"`)
	rePort := regexp.MustCompile(`(?m)["']?Port["']?\s*:\s*(\d+)`)
	reTok := regexp.MustCompile(`(?m)["']?Token["']?\s*:\s*"([^"]*)"`)

	hm := reHost.FindStringSubmatch(s)
	pm := rePort.FindStringSubmatch(s)
	tm := reTok.FindStringSubmatch(s)
	if len(pm) < 2 {
		return "", 0, "", false
	}
	port, err = strconv.Atoi(pm[1])
	if err != nil || port <= 0 {
		return "", 0, "", false
	}
	host = "127.0.0.1"
	if len(hm) >= 2 && hm[1] != "" {
		host = hm[1]
	}
	if len(tm) >= 2 {
		token = tm[1]
	}
	return host, port, token, true
}

func isKCPSRunning() bool {
	cmd := exec.Command("tasklist", "/FI", "IMAGENAME eq KancollePlayerSimulatorKaiDesktop.exe", "/NH")
	out, err := cmd.Output()
	if err != nil {
		return false
	}
	return strings.Contains(strings.ToLower(string(out)), "kancolleplayersimulatorkaidesktop.exe")
}

// ---------- Load Const (poi-live or Cache.json) ----------

func loadConstData(kcpsRoot string, offlineOnly bool) (*NormalizedConst, error) {
	if !offlineOnly {
		if host, port, token, ok := parseKCPSConfigConn(kcpsRoot); ok {
			u := fmt.Sprintf("http://%s:%d/data?type=const", host, port)
			if token != "" {
				u += "&token=" + url.QueryEscape(token)
			}
			client := &http.Client{Timeout: 4 * time.Second}
			resp, err := client.Get(u)
			if err == nil {
				defer resp.Body.Close()
				if resp.StatusCode == 200 {
					body, rerr := io.ReadAll(resp.Body)
					if rerr == nil && len(body) > 1000 {
						nc, perr := parsePoiConst(body, fmt.Sprintf("poi-live (http://%s:%d)", host, port))
						if perr == nil {
							return nc, nil
						}
					}
				}
			}
		}
	}

	// Fallback to data/Cache.json
	cachePath := filepath.Join(kcpsRoot, "data", "Cache.json")
	info, err := os.Stat(cachePath)
	if err != nil {
		return nil, fmt.Errorf("无法连接 poi 实时接口，且未找到离线缓存 %s（请先启动一次游戏/KCPS）", cachePath)
	}
	body, err := os.ReadFile(cachePath)
	if err != nil {
		return nil, err
	}
	return parseCacheJSON(body, info.ModTime())
}

func parsePoiConst(raw []byte, sourceLabel string) (*NormalizedConst, error) {
	var top map[string]any
	if err := json.Unmarshal(stripBOM(raw), &top); err != nil {
		return nil, err
	}
	pick := func(k1, k2 string) any {
		if v, ok := top[k1]; ok {
			return v
		}
		return top[k2]
	}
	nc := newNormalizedConst(sourceLabel, time.Now().Format("2006-01-02 15:04:05")+" CST")
	populateConstMaps(nc,
		pick("$ships", "ships"),
		pick("$shipTypes", "shipTypes"),
		pick("$equips", "equips"),
		pick("$equipTypes", "equipTypes"),
		pick("$equipShip", "equipShip"),
		pick("$exslotEquips", "exslotEquips"),
		pick("$exslotEquipShips", "exslotEquipShips"),
		pick("$exslotEquipLimits", "exslotEquipLimits"),
	)
	if len(nc.Ships) == 0 || len(nc.Equips) == 0 {
		return nil, fmt.Errorf("poi /const 返回数据为空")
	}
	return nc, nil
}

func parseCacheJSON(raw []byte, modTime time.Time) (*NormalizedConst, error) {
	var top map[string]any
	if err := json.Unmarshal(stripBOM(raw), &top); err != nil {
		return nil, err
	}
	respMap, ok := top["response"].(map[string]any)
	if !ok {
		return nil, fmt.Errorf("Cache.json 缺少 response 字段")
	}
	start2, ok := respMap["/kcsapi/api_start2/getData"].(map[string]any)
	if !ok {
		return nil, fmt.Errorf("Cache.json 缺少 /kcsapi/api_start2/getData 缓存")
	}
	if ad, ok := start2["api_data"].(map[string]any); ok {
		start2 = ad
	}
	nc := newNormalizedConst("Cache.json (离线缓存)", modTime.Format("2006-01-02 15:04:05")+" CST")
	populateConstMaps(nc,
		start2["api_mst_ship"],
		start2["api_mst_stype"],
		start2["api_mst_slotitem"],
		start2["api_mst_slotitem_equiptype"],
		start2["api_mst_equip_ship"],
		start2["api_mst_equip_exslot"],
		start2["api_mst_equip_exslot_ship"],
		start2["api_mst_equip_limit_exslot"],
	)
	if len(nc.Ships) == 0 || len(nc.Equips) == 0 {
		return nil, fmt.Errorf("Cache.json 中 api_start2 舰船/装备数据为空")
	}
	return nc, nil
}

func newNormalizedConst(src, ts string) *NormalizedConst {
	return &NormalizedConst{
		Source:            src,
		SourceTime:        ts,
		Ships:             map[int]ShipMaster{},
		ShipTypes:         map[int]ShipTypeMaster{},
		Equips:            map[int]EquipMaster{},
		EquipTypes:        map[int]EquipTypeMaster{},
		EquipShip:         map[int]map[int][]int{},
		ExSlotEquips:      map[int]bool{},
		ExSlotEquipShips:  map[int]ExSlotShipRule{},
		ExSlotEquipLimits: map[int]map[int]bool{},
	}
}

func iterateItems(v any, fn func(key string, obj map[string]any)) {
	switch x := v.(type) {
	case map[string]any:
		for k, val := range x {
			if m, ok := val.(map[string]any); ok {
				fn(k, m)
			}
		}
	case []any:
		for _, item := range x {
			if m, ok := item.(map[string]any); ok {
				fn("", m)
			}
		}
	}
}

func populateConstMaps(nc *NormalizedConst, shipsV, stypesV, equipsV, etypesV, eqShipV, exEqV, exShipV, exLimV any) {
	iterateItems(etypesV, func(k string, m map[string]any) {
		id, ok := asInt(m["api_id"])
		if !ok {
			id, ok = asInt(k)
		}
		if ok {
			nc.EquipTypes[id] = EquipTypeMaster{ID: id, Name: asString(m["api_name"])}
		}
	})

	iterateItems(stypesV, func(k string, m map[string]any) {
		id, ok := asInt(m["api_id"])
		if !ok {
			id, ok = asInt(k)
		}
		if ok {
			eqMap := map[int]bool{}
			for _, tid := range parseIntKeysOrList(m["api_equip_type"]) {
				eqMap[tid] = true
			}
			nc.ShipTypes[id] = ShipTypeMaster{ID: id, Name: asString(m["api_name"]), EquipType: eqMap}
		}
	})

	iterateItems(shipsV, func(k string, m map[string]any) {
		id, ok := asInt(m["api_id"])
		if !ok {
			id, ok = asInt(k)
		}
		if !ok || id > 1500 {
			return
		}
		st, _ := asInt(m["api_stype"])
		ct, _ := asInt(m["api_ctype"])
		sn, _ := asInt(m["api_slot_num"])
		nc.Ships[id] = ShipMaster{ID: id, Name: asString(m["api_name"]), SType: st, CType: ct, SlotNum: sn}
	})

	iterateItems(equipsV, func(k string, m map[string]any) {
		id, ok := asInt(m["api_id"])
		if !ok {
			id, ok = asInt(k)
		}
		if !ok || id > 1500 {
			return
		}
		tArr, ok := m["api_type"].([]any)
		if !ok || len(tArr) < 3 {
			return
		}
		t2, ok := asInt(tArr[2])
		if !ok {
			return
		}
		nc.Equips[id] = EquipMaster{ID: id, Name: asString(m["api_name"]), TypeID: t2}
	})

	iterateItems(eqShipV, func(k string, m map[string]any) {
		sid, ok := asInt(m["api_ship_id"])
		if !ok {
			sid, ok = asInt(k)
		}
		if !ok {
			return
		}
		etMap, ok := m["api_equip_type"].(map[string]any)
		if !ok {
			return
		}
		parsed := map[int][]int{}
		for tk, tv := range etMap {
			tid, ok := asInt(tk)
			if !ok {
				continue
			}
			if tv == nil {
				parsed[tid] = nil
			} else {
				parsed[tid] = parseIntKeysOrList(tv)
			}
		}
		nc.EquipShip[sid] = parsed
	})

	for _, tid := range parseIntKeysOrList(exEqV) {
		nc.ExSlotEquips[tid] = true
	}

	if exMap, ok := exShipV.(map[string]any); ok {
		for k, val := range exMap {
			eid, ok := asInt(k)
			if !ok {
				continue
			}
			m, ok := val.(map[string]any)
			if !ok {
				continue
			}
			reqLv, _ := asInt(m["api_req_level"])
			nc.ExSlotEquipShips[eid] = ExSlotShipRule{
				ShipIDs:  parseIntKeysOrList(m["api_ship_ids"]),
				CTypes:   parseIntKeysOrList(m["api_ctypes"]),
				STypes:   parseIntKeysOrList(m["api_stypes"]),
				ReqLevel: reqLv,
			}
		}
	}

	switch lx := exLimV.(type) {
	case map[string]any:
		for k, val := range lx {
			sid, ok := asInt(k)
			if !ok {
				continue
			}
			s := map[int]bool{}
			for _, tid := range parseIntKeysOrList(val) {
				s[tid] = true
			}
			nc.ExSlotEquipLimits[sid] = s
		}
	case []any:
		for _, item := range lx {
			m, ok := item.(map[string]any)
			if !ok {
				continue
			}
			sid, ok := asInt(m["api_ship_id"])
			if !ok {
				continue
			}
			s := map[int]bool{}
			for _, tid := range parseIntKeysOrList(m["api_equip_type"]) {
				s[tid] = true
			}
			nc.ExSlotEquipLimits[sid] = s
		}
	}
}

func (nc *NormalizedConst) shipEquippableTypes(shipID int) map[int]bool {
	if m, ok := nc.EquipShip[shipID]; ok && len(m) > 0 {
		res := map[int]bool{}
		for tid := range m {
			res[tid] = true
		}
		return res
	}
	if s, ok := nc.Ships[shipID]; ok {
		if st, ok := nc.ShipTypes[s.SType]; ok {
			res := map[int]bool{}
			for tid := range st.EquipType {
				res[tid] = true
			}
			return res
		}
	}
	return map[int]bool{}
}

// ---------- Load Slot Exclusions (Local / Remote / Embedded) ----------

func loadSlotExclusions(explicitFile string, explicitURLs []string, offlineOnly bool) (*SlotExclusionFile, string, error) {
	parseBuf := func(b []byte) (*SlotExclusionFile, error) {
		var f SlotExclusionFile
		if err := json.Unmarshal(stripBOM(b), &f); err != nil {
			return nil, err
		}
		if len(f.SlotRules) == 0 {
			return nil, fmt.Errorf("slotRules 为空")
		}
		return &f, nil
	}

	// 1. Explicit local file
	if explicitFile != "" {
		b, err := os.ReadFile(explicitFile)
		if err != nil {
			return nil, "", fmt.Errorf("读取指定规则文件失败: %w", err)
		}
		f, err := parseBuf(b)
		if err != nil {
			return nil, "", fmt.Errorf("解析指定规则文件失败: %w", err)
		}
		return f, "local-file:" + explicitFile, nil
	}

	// 2. Check optional sidecar slot_exclusions.json next to exe
	if exe, err := os.Executable(); err == nil {
		sidecar := filepath.Join(filepath.Dir(exe), "slot_exclusions.json")
		if b, err := os.ReadFile(sidecar); err == nil {
			if f, err := parseBuf(b); err == nil {
				return f, "sidecar-file:" + sidecar, nil
			}
		}
	}

	// 3. Remote URLs (CLI --rules-url -> optional sync_urls.txt next to exe -> built-in KCPS-Toolkit mirrors)
	if !offlineOnly {
		urls := append([]string{}, explicitURLs...)
		if exe, err := os.Executable(); err == nil {
			urlFile := filepath.Join(filepath.Dir(exe), "sync_urls.txt")
			if raw, err := os.ReadFile(urlFile); err == nil {
				for _, line := range strings.Split(string(stripBOM(raw)), "\n") {
					line = strings.TrimSpace(line)
					if line != "" && !strings.HasPrefix(line, "#") {
						urls = append(urls, line)
					}
				}
			}
		}
		if len(explicitURLs) == 0 {
			urls = append(urls, defaultRemoteRulesURLs...)
		}
		client := &http.Client{Timeout: 6 * time.Second}
		for _, u := range urls {
			req, err := http.NewRequest("GET", u, nil)
			if err != nil {
				continue
			}
			req.Header.Set("User-Agent", "KCPS-GameConstantsSync-Go/1.0")
			resp, err := client.Do(req)
			if err != nil {
				continue
			}
			body, rerr := io.ReadAll(resp.Body)
			resp.Body.Close()
			if rerr == nil && resp.StatusCode == 200 {
				if f, perr := parseBuf(body); perr == nil {
					return f, "remote:" + u, nil
				}
			}
		}
	}

	// 4. Built-in embedded snapshot fallback (always works offline)
	f, err := parseBuf(embeddedSlotExclusions)
	if err != nil {
		return nil, "", fmt.Errorf("内嵌规则快照解析失败: %w", err)
	}
	return f, "embedded-snapshot", nil
}

// ---------- Core SQLite Sync ----------

func runSync(dbPath, backupDir string, nc *NormalizedConst, rules *SlotExclusionFile, dryRun bool) (*SyncReport, error) {
	nowTS := utcNowEF()
	report := &SyncReport{
		Mode:               "Apply",
		DataSource:         nc.Source,
		DataSourceTime:     nc.SourceTime,
		RulesGeneratedAt:   rules.GeneratedAt,
		DBPath:             dbPath,
		EntitiesAdded:      map[string]int{},
		SlotExclusions:     []string{},
		ExSlotMinLevels:    []string{},
		ExSlotMaxLevels:    []string{},
		ExSlotEquips:       []string{},
		ShipInclusiveTypes: []string{},
		Warnings:           []string{},
	}
	if dryRun {
		report.Mode = "DryRun"
	}

	// Stage on a temporary copy so real DB is never touched on any error
	tmpDir, err := os.MkdirTemp("", "kcps_gc_stage_*")
	if err != nil {
		return nil, err
	}
	defer os.RemoveAll(tmpDir)

	stagePath := filepath.Join(tmpDir, "stage.sqlite3")
	if err := copyFile(dbPath, stagePath); err != nil {
		return nil, fmt.Errorf("创建暂存副本失败: %w", err)
	}

	db, err := sql.Open("sqlite", stagePath)
	if err != nil {
		return nil, err
	}
	defer db.Close()

	if _, err := db.Exec("PRAGMA foreign_keys = ON;"); err != nil {
		return nil, err
	}

	tx, err := db.Begin()
	if err != nil {
		return nil, err
	}
	committed := false
	defer func() {
		if !committed {
			_ = tx.Rollback()
		}
	}()

	// 1. Load & ensure base entities
	existingEqTypes := map[int]bool{}
	rows, err := tx.Query("SELECT Id FROM EquipmentTypes")
	if err != nil {
		return nil, err
	}
	for rows.Next() {
		var id int
		_ = rows.Scan(&id)
		existingEqTypes[id] = true
	}
	rows.Close()

	for _, et := range sortedKeys(nc.EquipTypes) {
		if !existingEqTypes[et] {
			exFlag := 0
			if nc.ExSlotEquips[et] {
				exFlag = 1
			}
			name := nc.EquipTypes[et].Name
			if name == "" {
				name = fmt.Sprintf("Type%d", et)
			}
			if _, err := tx.Exec(
				"INSERT INTO EquipmentTypes (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ExtraSlotEquippable) VALUES (?, ?, ?, ?, 1, ?)",
				et, nowTS, nowTS, name, exFlag,
			); err != nil {
				return nil, err
			}
			existingEqTypes[et] = true
			report.EntitiesAdded["EquipmentTypes"]++
		}
	}

	existingSTypes := map[int]bool{}
	rows, err = tx.Query("SELECT Id FROM ShipTypes")
	if err != nil {
		return nil, err
	}
	for rows.Next() {
		var id int
		_ = rows.Scan(&id)
		existingSTypes[id] = true
	}
	rows.Close()

	for _, st := range sortedKeys(nc.ShipTypes) {
		if !existingSTypes[st] {
			name := nc.ShipTypes[st].Name
			if name == "" {
				name = fmt.Sprintf("SType%d", st)
			}
			if _, err := tx.Exec(
				"INSERT INTO ShipTypes (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated) VALUES (?, ?, ?, ?, 1)",
				st, nowTS, nowTS, name,
			); err != nil {
				return nil, err
			}
			existingSTypes[st] = true
			report.EntitiesAdded["ShipTypes"]++
		}
	}

	existingClasses := map[int]bool{}
	rows, err = tx.Query("SELECT Id FROM ShipClasses")
	if err != nil {
		return nil, err
	}
	for rows.Next() {
		var id int
		_ = rows.Scan(&id)
		existingClasses[id] = true
	}
	rows.Close()

	neededClasses := map[int]bool{}
	for _, s := range nc.Ships {
		if s.CType > 0 {
			neededClasses[s.CType] = true
		}
	}
	for _, r := range nc.ExSlotEquipShips {
		for _, c := range r.CTypes {
			neededClasses[c] = true
		}
	}
	for _, cid := range sortedKeys(neededClasses) {
		if !existingClasses[cid] {
			if _, err := tx.Exec(
				"INSERT INTO ShipClasses (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated) VALUES (?, ?, ?, ?, 1)",
				cid, nowTS, nowTS, fmt.Sprintf("ctype=%d", cid),
			); err != nil {
				return nil, err
			}
			existingClasses[cid] = true
			report.EntitiesAdded["ShipClasses"]++
		}
	}

	type shipDBInfo struct {
		TypeID  int
		ClassID sql.NullInt64
		SpecID  sql.NullString
		Comment sql.NullString
	}
	existingShips := map[int]shipDBInfo{}
	rows, err = tx.Query("SELECT Id, TypeId, ClassId, SpecializationId, Comment FROM Ships")
	if err != nil {
		return nil, err
	}
	for rows.Next() {
		var id int
		var info shipDBInfo
		_ = rows.Scan(&id, &info.TypeID, &info.ClassID, &info.SpecID, &info.Comment)
		existingShips[id] = info
	}
	rows.Close()

	for _, sid := range sortedKeys(nc.Ships) {
		s := nc.Ships[sid]
		if _, exists := existingShips[sid]; !exists && existingSTypes[s.SType] {
			var classArg any = nil
			var classNull sql.NullInt64
			if existingClasses[s.CType] {
				classArg = s.CType
				classNull = sql.NullInt64{Int64: int64(s.CType), Valid: true}
			}
			if _, err := tx.Exec(
				"INSERT INTO Ships (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, TypeId, ClassId, SpecializationId) VALUES (?, ?, ?, ?, 1, ?, ?, NULL)",
				sid, nowTS, nowTS, s.Name, s.SType, classArg,
			); err != nil {
				return nil, err
			}
			existingShips[sid] = shipDBInfo{
				TypeID:  s.SType,
				ClassID: classNull,
				Comment: sql.NullString{String: s.Name, Valid: true},
			}
			report.EntitiesAdded["Ships"]++
		}
	}

	existingEquips := map[int]int{}
	rows, err = tx.Query("SELECT Id, TypeId FROM Equipments")
	if err != nil {
		return nil, err
	}
	for rows.Next() {
		var id, tid int
		_ = rows.Scan(&id, &tid)
		existingEquips[id] = tid
	}
	rows.Close()

	for _, eid := range sortedKeys(nc.Equips) {
		eq := nc.Equips[eid]
		if _, exists := existingEquips[eid]; !exists && existingEqTypes[eq.TypeID] {
			if _, err := tx.Exec(
				"INSERT INTO Equipments (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, TypeId, ExtraSlotEquippable) VALUES (?, ?, ?, ?, 1, ?, NULL)",
				eid, nowTS, nowTS, eq.Name, eq.TypeID,
			); err != nil {
				return nil, err
			}
			existingEquips[eid] = eq.TypeID
			report.EntitiesAdded["Equipments"]++
		}
	}

	shipName := func(sid int) string {
		if s, ok := nc.Ships[sid]; ok && s.Name != "" {
			return s.Name
		}
		if info, ok := existingShips[sid]; ok && info.Comment.Valid {
			return info.Comment.String
		}
		return strconv.Itoa(sid)
	}
	equipName := func(eid int) string {
		if eq, ok := nc.Equips[eid]; ok && eq.Name != "" {
			return eq.Name
		}
		return strconv.Itoa(eid)
	}

	// 2. Sync Slot-level ExclusiveFittings (Slots 1..5)
	for _, rule := range rules.SlotRules {
		sid := rule.ShipID
		slot := rule.Slot1Based
		sInfo, exists := existingShips[sid]
		if !exists {
			report.Warnings = append(report.Warnings, fmt.Sprintf("跳过未在本地库中的舰船 shipId=%d Slot%d", sid, slot))
			continue
		}
		equippable := nc.shipEquippableTypes(sid)
		targetSet := map[int]bool{}
		for _, tid := range rule.ExcludedTypeIDs {
			if !existingEqTypes[tid] {
				continue
			}
			if len(equippable) == 0 || equippable[tid] {
				targetSet[tid] = true
			}
		}
		if len(targetSet) == 0 {
			continue
		}
		targetSorted := sortedKeys(targetSet)

		var efID string
		viaSpec := false
		err := tx.QueryRow(
			"SELECT Id FROM ExclusiveFittings WHERE ShipId=? AND Slot=? AND ShipTypeId IS NULL AND ShipClassId IS NULL AND ShipSpecializationId IS NULL",
			sid, slot,
		).Scan(&efID)
		if err == sql.ErrNoRows && sInfo.SpecID.Valid {
			err = tx.QueryRow(
				"SELECT Id FROM ExclusiveFittings WHERE ShipSpecializationId=? AND Slot=?",
				sInfo.SpecID.String, slot,
			).Scan(&efID)
			if err == nil {
				viaSpec = true
			}
		}

		if err == sql.ErrNoRows {
			efID = newGUID()
			comment := fmt.Sprintf("[%d]%s:Slot%d", sid, shipName(sid), slot)
			if _, err := tx.Exec(
				"INSERT INTO ExclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES (?, ?, ?, ?, 1, NULL, NULL, NULL, ?, ?)",
				efID, nowTS, nowTS, comment, sid, slot,
			); err != nil {
				return nil, err
			}
			for _, tid := range targetSorted {
				if _, err := tx.Exec(
					"INSERT INTO _ExclusiveFitting_EquipmentType (RelatedExclusiveFittingsId, UnacceptedEquipmentTypesId) VALUES (?, ?)",
					efID, tid,
				); err != nil {
					return nil, err
				}
			}
			report.SlotExclusions = append(report.SlotExclusions, fmt.Sprintf("+ [%d]%s Slot%d -> 禁用:%s", sid, shipName(sid), slot, joinInts(targetSorted)))
		} else if err != nil {
			return nil, err
		} else {
			curTypes := map[int]bool{}
			r2, err := tx.Query("SELECT UnacceptedEquipmentTypesId FROM _ExclusiveFitting_EquipmentType WHERE RelatedExclusiveFittingsId=?", efID)
			if err != nil {
				return nil, err
			}
			for r2.Next() {
				var tid int
				_ = r2.Scan(&tid)
				curTypes[tid] = true
			}
			r2.Close()

			var toAdd, toRem []int
			for _, tid := range targetSorted {
				if !curTypes[tid] {
					toAdd = append(toAdd, tid)
				}
			}
			if !viaSpec {
				for _, tid := range sortedKeys(curTypes) {
					if !targetSet[tid] {
						toRem = append(toRem, tid)
					}
				}
			}
			if len(toAdd) > 0 || len(toRem) > 0 {
				for _, tid := range toAdd {
					if _, err := tx.Exec(
						"INSERT INTO _ExclusiveFitting_EquipmentType (RelatedExclusiveFittingsId, UnacceptedEquipmentTypesId) VALUES (?, ?)",
						efID, tid,
					); err != nil {
						return nil, err
					}
				}
				for _, tid := range toRem {
					if _, err := tx.Exec(
						"DELETE FROM _ExclusiveFitting_EquipmentType WHERE RelatedExclusiveFittingsId=? AND UnacceptedEquipmentTypesId=?",
						efID, tid,
					); err != nil {
						return nil, err
					}
				}
				if _, err := tx.Exec("UPDATE ExclusiveFittings SET ModifiedAt=? WHERE Id=?", nowTS, efID); err != nil {
					return nil, err
				}
				report.SlotExclusions = append(report.SlotExclusions, fmt.Sprintf("~ [%d]%s Slot%d -> +%s / -%s", sid, shipName(sid), slot, joinInts(toAdd), joinInts(toRem)))
			}
		}
	}

	// 3. Sync SlotEx (Slot=6) MinLevel / MaxLevel / ExSlot Equips
	getOrCreateSlot6Inc := func(shipID, ctypeID, stypeID int) (string, error) {
		var id string
		var err error
		switch {
		case shipID > 0:
			err = tx.QueryRow("SELECT Id FROM InclusiveFittings WHERE ShipId=? AND Slot=6 AND ShipTypeId IS NULL AND ShipClassId IS NULL AND ShipSpecializationId IS NULL", shipID).Scan(&id)
			if err == sql.ErrNoRows {
				id = newGUID()
				_, err = tx.Exec("INSERT INTO InclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES (?, ?, ?, ?, 1, NULL, NULL, NULL, ?, 6)",
					id, nowTS, nowTS, fmt.Sprintf("[%d]%s:SlotEx:inc", shipID, shipName(shipID)), shipID)
			}
		case ctypeID > 0:
			err = tx.QueryRow("SELECT Id FROM InclusiveFittings WHERE ShipClassId=? AND Slot=6 AND ShipId IS NULL AND ShipTypeId IS NULL AND ShipSpecializationId IS NULL", ctypeID).Scan(&id)
			if err == sql.ErrNoRows {
				id = newGUID()
				_, err = tx.Exec("INSERT INTO InclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES (?, ?, ?, ?, 1, NULL, ?, NULL, NULL, 6)",
					id, nowTS, nowTS, fmt.Sprintf("ctype=%d:SlotEx:inc", ctypeID), ctypeID)
			}
		case stypeID > 0:
			err = tx.QueryRow("SELECT Id FROM InclusiveFittings WHERE ShipTypeId=? AND Slot=6 AND ShipId IS NULL AND ShipClassId IS NULL AND ShipSpecializationId IS NULL", stypeID).Scan(&id)
			if err == sql.ErrNoRows {
				id = newGUID()
				_, err = tx.Exec("INSERT INTO InclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES (?, ?, ?, ?, 1, ?, NULL, NULL, NULL, 6)",
					id, nowTS, nowTS, fmt.Sprintf("stype=%d:SlotEx:inc", stypeID), stypeID)
			}
		}
		return id, err
	}

	getOrCreateSlot6Exc := func(shipID int) (string, error) {
		var id string
		err := tx.QueryRow("SELECT Id FROM ExclusiveFittings WHERE ShipId=? AND Slot=6 AND ShipTypeId IS NULL AND ShipClassId IS NULL AND ShipSpecializationId IS NULL", shipID).Scan(&id)
		if err == sql.ErrNoRows {
			id = newGUID()
			_, err = tx.Exec("INSERT INTO ExclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES (?, ?, ?, ?, 1, NULL, NULL, NULL, ?, 6)",
				id, nowTS, nowTS, fmt.Sprintf("[%d]%s:SlotEx:exc", shipID, shipName(shipID)), shipID)
		}
		return id, err
	}

	for _, eid := range sortedKeys(nc.ExSlotEquipShips) {
		eqType, exists := existingEquips[eid]
		if !exists {
			continue
		}
		rule := nc.ExSlotEquipShips[eid]
		ctypeSet := map[int]bool{}
		for _, c := range rule.CTypes {
			if existingClasses[c] {
				ctypeSet[c] = true
			}
		}
		stypeSet := map[int]bool{}
		for _, st := range rule.STypes {
			if st != 99 && existingSTypes[st] {
				stypeSet[st] = true
			}
		}

		if rule.ReqLevel > 0 {
			upsertMinLv := func(incID, scopeLabel string) error {
				var mlID string
				var curLv int
				err := tx.QueryRow("SELECT Id, MinLevel FROM AcceptedEquipmentMinLevels WHERE InclusiveFittingId=? AND EquipmentId=?", incID, eid).Scan(&mlID, &curLv)
				if err == sql.ErrNoRows {
					comment := fmt.Sprintf("%s:SlotEx:inc:[%d]%s>=%d", scopeLabel, eid, equipName(eid), rule.ReqLevel)
					if _, err := tx.Exec("INSERT INTO AcceptedEquipmentMinLevels (Id, CreatedAt, ModifiedAt, Comment, InclusiveFittingId, EquipmentId, MinLevel) VALUES (?, ?, ?, ?, ?, ?, ?)",
						newGUID(), nowTS, nowTS, comment, incID, eid, rule.ReqLevel); err != nil {
						return err
					}
					report.ExSlotMinLevels = append(report.ExSlotMinLevels, fmt.Sprintf("+ %s : [%d]%s >= ★%d", scopeLabel, eid, equipName(eid), rule.ReqLevel))
				} else if err == nil && curLv != rule.ReqLevel {
					if _, err := tx.Exec("UPDATE AcceptedEquipmentMinLevels SET MinLevel=?, ModifiedAt=? WHERE Id=?", rule.ReqLevel, nowTS, mlID); err != nil {
						return err
					}
					report.ExSlotMinLevels = append(report.ExSlotMinLevels, fmt.Sprintf("~ %s : [%d]%s ★%d->★%d", scopeLabel, eid, equipName(eid), curLv, rule.ReqLevel))
				} else if err != nil {
					return err
				}
				return nil
			}

			for _, cid := range sortedKeys(ctypeSet) {
				incID, err := getOrCreateSlot6Inc(0, cid, 0)
				if err != nil {
					return nil, err
				}
				if err := upsertMinLv(incID, fmt.Sprintf("ctype=%d", cid)); err != nil {
					return nil, err
				}
			}
			for _, stid := range sortedKeys(stypeSet) {
				incID, err := getOrCreateSlot6Inc(0, 0, stid)
				if err != nil {
					return nil, err
				}
				if err := upsertMinLv(incID, fmt.Sprintf("stype=%d", stid)); err != nil {
					return nil, err
				}
			}
			for _, sid := range rule.ShipIDs {
				sInfo, ok := existingShips[sid]
				if !ok {
					continue
				}
				if limTypes, hasLim := nc.ExSlotEquipLimits[sid]; hasLim && limTypes[eqType] {
					efID, err := getOrCreateSlot6Exc(sid)
					if err != nil {
						return nil, err
					}
					maxUnacc := rule.ReqLevel - 1
					var ulID string
					var curMax int
					err = tx.QueryRow("SELECT Id, MaxLevel FROM UnacceptedEquipmentMaxLevels WHERE ExclusiveFittingId=? AND EquipmentId=?", efID, eid).Scan(&ulID, &curMax)
					if err == sql.ErrNoRows {
						comment := fmt.Sprintf("[%d]%s:SlotEx:exc:[%d]%s<=%d", sid, shipName(sid), eid, equipName(eid), maxUnacc)
						if _, err := tx.Exec("INSERT INTO UnacceptedEquipmentMaxLevels (Id, CreatedAt, ModifiedAt, Comment, ExclusiveFittingId, EquipmentId, MaxLevel) VALUES (?, ?, ?, ?, ?, ?, ?)",
							newGUID(), nowTS, nowTS, comment, efID, eid, maxUnacc); err != nil {
							return nil, err
						}
						report.ExSlotMaxLevels = append(report.ExSlotMaxLevels, fmt.Sprintf("+ [%d]%s : [%d]%s <= ★%d", sid, shipName(sid), eid, equipName(eid), maxUnacc))
					} else if err == nil && curMax != maxUnacc {
						if _, err := tx.Exec("UPDATE UnacceptedEquipmentMaxLevels SET MaxLevel=?, ModifiedAt=? WHERE Id=?", maxUnacc, nowTS, ulID); err != nil {
							return nil, err
						}
						report.ExSlotMaxLevels = append(report.ExSlotMaxLevels, fmt.Sprintf("~ [%d]%s : [%d]%s <= ★%d", sid, shipName(sid), eid, equipName(eid), maxUnacc))
					} else if err != nil {
						return nil, err
					}
				} else {
					if (sInfo.ClassID.Valid && ctypeSet[int(sInfo.ClassID.Int64)]) || stypeSet[sInfo.TypeID] {
						continue
					}
					incID, err := getOrCreateSlot6Inc(sid, 0, 0)
					if err != nil {
						return nil, err
					}
					if err := upsertMinLv(incID, fmt.Sprintf("[%d]%s", sid, shipName(sid))); err != nil {
						return nil, err
					}
					_, _ = tx.Exec("DELETE FROM _InclusiveFitting_Equipment WHERE RelatedInclusiveFittingsId=? AND AcceptedEquipmentsId=?", incID, eid)
				}
			}
		} else {
			for _, sid := range rule.ShipIDs {
				sInfo, ok := existingShips[sid]
				if !ok {
					continue
				}
				incID, err := getOrCreateSlot6Inc(sid, 0, 0)
				if err != nil {
					return nil, err
				}
				var dummy int
				err = tx.QueryRow("SELECT 1 FROM _InclusiveFitting_Equipment WHERE RelatedInclusiveFittingsId=? AND AcceptedEquipmentsId=?", incID, eid).Scan(&dummy)
				if err == sql.ErrNoRows {
					covered := false
					if sInfo.ClassID.Valid {
						if tx.QueryRow(`SELECT 1 FROM InclusiveFittings inc JOIN _InclusiveFitting_Equipment ie ON ie.RelatedInclusiveFittingsId = inc.Id WHERE inc.ShipClassId=? AND inc.Slot=6 AND ie.AcceptedEquipmentsId=?`,
							sInfo.ClassID.Int64, eid).Scan(&dummy) == nil {
							covered = true
						}
					}
					if !covered {
						if _, err := tx.Exec("INSERT INTO _InclusiveFitting_Equipment (AcceptedEquipmentsId, RelatedInclusiveFittingsId) VALUES (?, ?)", eid, incID); err != nil {
							return nil, err
						}
						report.ExSlotEquips = append(report.ExSlotEquips, fmt.Sprintf("+ [%d]%s : [%d]%s", sid, shipName(sid), eid, equipName(eid)))
					}
				}
			}
		}
	}

	// 4. Sync $equipShip extra whole types (Slot IS NULL)
	for _, sid := range sortedKeys(nc.EquipShip) {
		sInfo, exists := existingShips[sid]
		if !exists {
			continue
		}
		baseTypes := map[int]bool{}
		if st, ok := nc.ShipTypes[sInfo.TypeID]; ok {
			baseTypes = st.EquipType
		}
		extraTypes := map[int]bool{}
		for tid, allowedList := range nc.EquipShip[sid] {
			if allowedList == nil && existingEqTypes[tid] && !baseTypes[tid] {
				extraTypes[tid] = true
			}
		}
		if len(extraTypes) == 0 {
			continue
		}

		// Union all InclusiveFittings covering this ship (Slot IS NULL)
		var specArg any = nil
		if sInfo.SpecID.Valid {
			specArg = sInfo.SpecID.String
		}
		var classArg any = nil
		if sInfo.ClassID.Valid {
			classArg = sInfo.ClassID.Int64
		}
		curT := map[int]bool{}
		rInc, err := tx.Query(`
			SELECT et.AcceptedEquipmentTypesId
			FROM InclusiveFittings inc
			JOIN _InclusiveFitting_EquipmentType et ON et.RelatedInclusiveFittingsId = inc.Id
			WHERE inc.Slot IS NULL AND (
				inc.ShipId = ?
				OR (inc.ShipSpecializationId IS NOT NULL AND inc.ShipSpecializationId = ?)
				OR (inc.ShipClassId IS NOT NULL AND inc.ShipClassId = ?)
				OR (inc.ShipTypeId IS NOT NULL AND inc.ShipTypeId = ?)
			)`, sid, specArg, classArg, sInfo.TypeID)
		if err != nil {
			return nil, err
		}
		for rInc.Next() {
			var tid int
			_ = rInc.Scan(&tid)
			curT[tid] = true
		}
		rInc.Close()

		var missing []int
		for _, tid := range sortedKeys(extraTypes) {
			if !curT[tid] {
				missing = append(missing, tid)
			}
		}
		if len(missing) > 0 {
			var incID string
			err := tx.QueryRow("SELECT Id FROM InclusiveFittings WHERE ShipId=? AND Slot IS NULL AND ShipTypeId IS NULL AND ShipClassId IS NULL AND ShipSpecializationId IS NULL", sid).Scan(&incID)
			if err == sql.ErrNoRows {
				incID = newGUID()
				if _, err := tx.Exec("INSERT INTO InclusiveFittings (Id, CreatedAt, ModifiedAt, Comment, IsRuntimeGenerated, ShipTypeId, ShipClassId, ShipSpecializationId, ShipId, Slot) VALUES (?, ?, ?, ?, 1, NULL, NULL, NULL, ?, NULL)",
					incID, nowTS, nowTS, fmt.Sprintf("[%d]%s", sid, shipName(sid)), sid); err != nil {
					return nil, err
				}
			} else if err != nil {
				return nil, err
			}
			for _, tid := range missing {
				if _, err := tx.Exec("INSERT INTO _InclusiveFitting_EquipmentType (AcceptedEquipmentTypesId, RelatedInclusiveFittingsId) VALUES (?, ?)", tid, incID); err != nil {
					return nil, err
				}
			}
			if _, err := tx.Exec("UPDATE InclusiveFittings SET ModifiedAt=? WHERE Id=?", nowTS, incID); err != nil {
				return nil, err
			}
			report.ShipInclusiveTypes = append(report.ShipInclusiveTypes, fmt.Sprintf("+ [%d]%s -> +%s", sid, shipName(sid), joinInts(missing)))
		}
	}

	// 5. Commit on staging DB and run SQLite FK & integrity self-checks
	if err := tx.Commit(); err != nil {
		return nil, err
	}
	committed = true

	fkRows, err := db.Query("PRAGMA foreign_key_check;")
	if err != nil {
		return nil, err
	}
	fkCount := 0
	for fkRows.Next() {
		fkCount++
	}
	fkRows.Close()
	if fkCount > 0 {
		return nil, fmt.Errorf("外键完整性校验失败（%d 处冲突），已中止写入", fkCount)
	}
	report.ForeignKeyCheck = "ok"

	var integ string
	if err := db.QueryRow("PRAGMA integrity_check;").Scan(&integ); err != nil || integ != "ok" {
		return nil, fmt.Errorf("SQLite 完整性校验失败: %s (%v)", integ, err)
	}
	report.IntegrityCheck = "ok"
	_ = db.Close()

	// Total changes
	entSum := 0
	for _, n := range report.EntitiesAdded {
		entSum += n
	}
	report.TotalChanges = entSum + len(report.SlotExclusions) + len(report.ExSlotMinLevels) + len(report.ExSlotMaxLevels) + len(report.ExSlotEquips) + len(report.ShipInclusiveTypes)

	// Only backup and write back when not dry-run AND there are actual changes
	if !dryRun && report.TotalChanges > 0 {
		if backupDir == "" {
			backupDir = filepath.Join(filepath.Dir(dbPath), "backups")
		}
		bakName := fmt.Sprintf("GameConstants_%s.sqlite3", time.Now().Format("20060102_150405"))
		bakPath := filepath.Join(backupDir, bakName)
		if err := copyFile(dbPath, bakPath); err != nil {
			return nil, fmt.Errorf("备份原数据库失败: %w", err)
		}
		report.BackupPath = bakPath

		if err := copyFile(stagePath, dbPath); err != nil {
			return nil, fmt.Errorf("写入新数据库失败（原库已备份至 %s）: %w", bakPath, err)
		}
	}

	return report, nil
}

func sortedKeys[V any](m map[int]V) []int {
	keys := make([]int, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	sort.Ints(keys)
	return keys
}

type multiFlag []string

func (m *multiFlag) String() string     { return strings.Join(*m, ",") }
func (m *multiFlag) Set(v string) error { *m = append(*m, v); return nil }

func pauseIfInteractive(noPause bool) {
	if noPause {
		return
	}
	fmt.Print("\n按回车键退出...")
	_, _ = bufio.NewReader(os.Stdin).ReadString('\n')
}

func main() {
	var (
		dryRun     bool
		offline    bool
		jsonOutput bool
		noPause    bool
		dbFlag     string
		backupFlag string
		rulesFile  string
		rulesURLs  multiFlag
	)
	flag.BoolVar(&dryRun, "dry-run", false, "仅预演检查，不修改数据库")
	flag.BoolVar(&offline, "offline", false, "离线模式：仅读本地 Cache.json 与内嵌/本地规则")
	flag.BoolVar(&jsonOutput, "json", false, "以 JSON 格式输出结果")
	flag.BoolVar(&noPause, "no-pause", false, "执行完直接退出，不等待按回车")
	flag.StringVar(&dbFlag, "db", "", "手动指定 GameConstants.sqlite3 路径")
	flag.StringVar(&backupFlag, "backup-dir", "", "手动指定备份目录")
	flag.StringVar(&rulesFile, "rules-json", "", "手动指定本地 slot_exclusions.json 路径")
	flag.Var(&rulesURLs, "rules-url", "远程 slot_exclusions.json URL（可重复传入多个做镜像回退）")
	flag.Parse()

	// If invoked with any CLI flags, default to no-pause unless explicitly omitted
	if flag.NFlag() > 0 || jsonOutput {
		noPause = true
	}

	fail := func(err error) {
		if jsonOutput {
			out, _ := json.MarshalIndent(map[string]any{"ok": false, "error": err.Error()}, "", "  ")
			fmt.Println(string(out))
		} else {
			fmt.Printf("\n[错误] %s\n", err.Error())
		}
		pauseIfInteractive(noPause)
		os.Exit(1)
	}

	kcpsRoot, dbPath, err := findKCPSRootAndDB(dbFlag)
	if err != nil {
		fail(err)
	}

	nc, err := loadConstData(kcpsRoot, offline)
	if err != nil {
		fail(err)
	}

	rules, rulesSource, err := loadSlotExclusions(rulesFile, rulesURLs, offline)
	if err != nil {
		fail(err)
	}

	report, err := runSync(dbPath, backupFlag, nc, rules, dryRun)
	if err != nil {
		fail(err)
	}
	report.RulesSource = rulesSource
	report.KCPSRunning = isKCPSRunning()

	if jsonOutput {
		out, _ := json.MarshalIndent(report, "", "  ")
		fmt.Println(string(out))
		return
	}

	modeLabel := "正式写入"
	if dryRun {
		modeLabel = "预演 DryRun"
	}
	fmt.Println("============================================================")
	fmt.Printf("  KCPS 装备规则自动同步工具 [%s]\n", modeLabel)
	fmt.Println("============================================================")
	fmt.Printf("游戏数据 : %s (%s)\n", report.DataSource, report.DataSourceTime)
	fmt.Printf("槽位规则 : %s (生成于 %s, 共 %d 条)\n", report.RulesSource, report.RulesGeneratedAt, rules.SlotRuleCount)
	fmt.Printf("目标库   : %s\n", report.DBPath)
	if report.BackupPath != "" {
		fmt.Printf("自动备份 : %s\n", report.BackupPath)
	}
	fmt.Printf("总变更数 : %d | 外键校验: %s | 完整性校验: %s\n", report.TotalChanges, report.ForeignKeyCheck, report.IntegrityCheck)

	if len(report.EntitiesAdded) > 0 {
		fmt.Println("\n[1] 新增基础实体:")
		for k, v := range report.EntitiesAdded {
			fmt.Printf("    - %s: +%d\n", k, v)
		}
	}
	if len(report.SlotExclusions) > 0 {
		fmt.Printf("\n[2] 分槽位禁用规则 (%d):\n", len(report.SlotExclusions))
		for _, s := range report.SlotExclusions {
			fmt.Println("   ", s)
		}
	}
	if len(report.ExSlotMinLevels) > 0 {
		fmt.Printf("\n[3] 补强槽星级门槛 (%d):\n", len(report.ExSlotMinLevels))
		for _, s := range report.ExSlotMinLevels {
			fmt.Println("   ", s)
		}
	}
	if len(report.ExSlotMaxLevels) > 0 {
		fmt.Printf("\n[4] 补强槽星级上限排除 (%d):\n", len(report.ExSlotMaxLevels))
		for _, s := range report.ExSlotMaxLevels {
			fmt.Println("   ", s)
		}
	}
	if len(report.ExSlotEquips) > 0 {
		fmt.Printf("\n[5] 补强槽特例装备 (%d):\n", len(report.ExSlotEquips))
		for i, s := range report.ExSlotEquips {
			if i >= 12 {
				fmt.Printf("    ... 共 %d 项\n", len(report.ExSlotEquips))
				break
			}
			fmt.Println("   ", s)
		}
	}
	if len(report.ShipInclusiveTypes) > 0 {
		fmt.Printf("\n[6] 舰船额外可装类型 (%d):\n", len(report.ShipInclusiveTypes))
		for _, s := range report.ShipInclusiveTypes {
			fmt.Println("   ", s)
		}
	}
	if report.TotalChanges == 0 {
		fmt.Println("\n数据库已是最新状态，无需修改。")
	}
	if !dryRun && report.TotalChanges > 0 && report.KCPSRunning {
		fmt.Println("\n[提示] 检测到 KCPS 主程序正在运行，请重启 KCPS 以使新规则立即生效！")
	}

	pauseIfInteractive(noPause)
}
