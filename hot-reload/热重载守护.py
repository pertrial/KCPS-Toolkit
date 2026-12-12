# -*- coding: utf-8 -*-

"""
KCPS 进程内热重载守护脚本 (KCPS Hot Reload Daemon - Portable Edition)

零外部依赖：仅使用 KCPS 内置 IronPython 3.4 与 .NET Desktop Runtime，无需安装 Python / PowerShell 7 / 第三方库。

核心功能：
1. 自动监听本地附加 Python 脚本 (*.py) 变更：
   - 启动时支持自动发现当前已加载配置中所有本地 .py 所在目录（无需手填路径）；
   - 先使用 KCPS 同款 IronPython 引擎离线预编译做语法检查，出错直接拦截不破坏运行中任务；
   - 自动对所有引用该脚本的 ScriptWorkflow 执行安全重载（空闲即刷、运行中延迟到空闲补刷）；
   - 自动还原各执行单元原有的启用/禁用状态，并在日志中输出变更行数摘要。
2. 自动监听配置组文件 (*.conf.json) 变更：
   - 使用 KCPS 同款 Newtonsoft.Json 解析校验，支持无引号键名和注释；
   - 默认忽略 .work / backups / .git / node_modules / temp 等目录，防备份误触；
   - 安全热替换当前 KCPS 中已加载的同名配置组（默认不自动导入未加载的新文件，防误触污染列表）；
   - 运行中的配置组自动延迟到空闲后替换，自动还原列表顺序与执行单元启用状态，并输出变更摘要。
3. 内置仅限本机访问的轻量 HTTP 控制接口 (127.0.0.1:65519，基于 TcpListener，无需管理员权限)：
   - GET  /status          查看守护状态、监听目录、已加载配置组（含准确 0-based index）、待重载队列与日志
   - POST /reload-script   热重载指定 .py 或全部本地 .py
   - POST /reload-config   热重载或导入指定 .conf.json（支持 importIfMissing 与 insertIndex/insertBefore/insertAfter 精准定位）
   - POST /move-group      将已加载的指定配置组直接移动到目标位置（index / before / after，支持上移与下移）
   - POST /reload-settings 重新读取热重载配置.json 并重建监听
4. 采用 MemoWorkflow 挂载且 OnRenderUserControl() 固定返回 None，彻底规避 KCPS 1.6.0.2 中 CustomScriptWorkflow.UserControl 未标记 [JsonIgnore] 导致 default.json 自动保存失败的缺陷。
"""

import clr
clr.AddReference("System")
clr.AddReference("System.Core")
clr.AddReference("Newtonsoft.Json")
clr.AddReference("PresentationFramework")
clr.AddReference("WindowsBase")

import os
import sys
import time
import json
import threading
import traceback
from datetime import datetime

try:
    import difflib
except Exception:
    difflib = None

import System
from System import Action
from System.Collections.Generic import List
from System.IO import FileSystemWatcher, NotifyFilters, File
from System.Net import IPAddress
from System.Net.Sockets import TcpListener
from System.Text import Encoding
from System.Threading import CancellationToken
CT_NONE = getattr(CancellationToken, "None")
from System.Windows import Application
from Newtonsoft.Json.Linq import JArray

from KancollePlayerSimulatorKaiCore import WorkflowUtility, WorkflowGroup, TriggerWorkflow, UserEvent
from KancollePlayerSimulatorKai import ScriptWorkflow, ScriptType


# ===================================================
# 路径检测与默认配置（无任何硬编码个人路径）
# ===================================================

def _is_local_script_path(script_val):
    if not script_val:
        return False
    s = str(script_val).strip()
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
    try:
        return os.path.normpath(os.getcwd())
    except Exception:
        return "."


def _detect_script_self_path():
    try:
        if "__file__" in globals() and __file__:
            return os.path.abspath(str(__file__))
    except Exception:
        pass
    try:
        wf = globals().get("Workflow")
        if wf is not None and wf.Script and _is_local_script_path(wf.Script):
            return os.path.abspath(str(wf.Script).strip())
    except Exception:
        pass
    return os.path.join(_detect_kcps_dir(), u"热重载守护.py")


KCPS_DIR = _detect_kcps_dir()
SCRIPT_SELF_PATH = _detect_script_self_path()
SCRIPT_DIR = os.path.dirname(SCRIPT_SELF_PATH)
SETTINGS_PATH = os.path.join(SCRIPT_DIR, u"热重载配置.json")

DEFAULT_SETTINGS = {
    "watchScriptDirs": [
        u"{SCRIPT_DIR}"
    ],
    "watchConfigDirs": [
        u"{KCPS_DIR}"
    ],
    "autoDiscoverScriptDirs": True,
    "autoReloadScripts": True,
    "autoReloadConfigs": True,
    "autoLoadNewConfigFiles": False,
    "includeSubdirectories": True,
    "debounceMs": 450,
    "httpEnabled": True,
    "httpHost": "127.0.0.1",
    "httpPort": 65519,
    "restoreEnabledState": True,
    "preserveGroupOrder": True,
    "newGroupInsertIndex": None,
    "newGroupInsertBefore": None,
    "newGroupInsertAfter": None,
    "skipExecutingWaitSeconds": 300,
    "ignoreDirNames": [
        u".work",
        u".git",
        u".svn",
        u".vscode",
        u".idea",
        u"backups",
        u"backup",
        u"node_modules",
        u"__pycache__",
        u"logs",
        u"log",
        u"cache",
        u"temp",
        u"tmp"
    ],
    "ignoreFileNames": [
        u"热重载守护.py",
        u"热重载守护.conf.json",
        u"热重载配置.json",
        u"default.json",
        u"config.json"
    ]
}

MAX_LOG_ENTRIES = 100
HTTP_MAX_BODY_BYTES = 1024 * 1024  # 1 MB


# ===================================================
# 通用工具
# ===================================================

def _norm_path(path):
    if not path:
        return ""
    try:
        return os.path.normcase(os.path.abspath(str(path).strip()))
    except Exception:
        return str(path).strip().lower()


def _resolve_dir_entry(raw_entry):
    if not raw_entry:
        return ""
    s = str(raw_entry).strip()
    if not s:
        return ""
    s = s.replace("{KCPS_DIR}", KCPS_DIR).replace("{SCRIPT_DIR}", SCRIPT_DIR)
    s = os.path.expandvars(s)
    if not os.path.isabs(s):
        base = SCRIPT_DIR if s.startswith(".") else KCPS_DIR
        s = os.path.join(base, s)
    return os.path.normpath(os.path.abspath(s))


def _get_dispatcher():
    d = globals().get("Dispatcher")
    if d is not None:
        return d
    app = Application.Current
    if app is not None:
        return app.Dispatcher
    return None


def _ui_invoke(func):
    dispatcher = _get_dispatcher()
    if dispatcher is None or dispatcher.CheckAccess():
        return func()
    box = [None, None]
    def _runner():
        try:
            box[0] = func()
        except Exception as ex:
            box[1] = ex
    dispatcher.Invoke(Action(_runner))
    if box[1] is not None:
        raise box[1]
    return box[0]


def _run_ui_async(task_factory):
    """
    无死锁跨线程执行 .NET async Task：
    1) 在 UI 线程发起 async 方法并立即返回 Task（不阻塞 UI 消息泵）；
    2) 在调用方后台线程阻塞等待 Task 完成，允许内部 await 自由切回 WPF SynchronizationContext。
    """
    task = _ui_invoke(task_factory)
    if task is not None:
        task.GetAwaiter().GetResult()


def _read_text_with_retry(path, retries=5, delay=0.08):
    last_err = None
    for _ in range(retries):
        try:
            return File.ReadAllText(path, Encoding.UTF8)
        except Exception as ex:
            last_err = ex
            time.sleep(delay)
    raise last_err


def _compute_line_diff_summary(old_lines, new_lines):
    if old_lines is None:
        return u"首次快照 (%d 行)" % len(new_lines)
    if old_lines == new_lines:
        return u"内容无文本变化"
    if difflib is not None:
        added = 0
        removed = 0
        sm = difflib.SequenceMatcher(None, old_lines, new_lines)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag == "insert":
                added += (j2 - j1)
            elif tag == "delete":
                removed += (i2 - i1)
            elif tag == "replace":
                removed += (i2 - i1)
                added += (j2 - j1)
        return u"+%d/-%d 行 (共 %d 行)" % (added, removed, len(new_lines))
    delta = len(new_lines) - len(old_lines)
    sign = "+" if delta >= 0 else ""
    return u"行数 %d->%d (%s%d)" % (len(old_lines), len(new_lines), sign, delta)


# ===================================================
# 热重载核心守护器
# ===================================================

class HotReloadDaemon(object):
    def __init__(self):
        self._lock = threading.RLock()
        self._running = False
        self._stop_event = threading.Event()
        self._watchers = []
        self._watched_script_dirs = []
        self._watched_config_dirs = []
        self._settings = dict(DEFAULT_SETTINGS)
        self._settings_mtime = None
        self._logs = []
        self._script_snapshots = {}  # norm_path -> list[str]

        # 防抖与延迟队列
        self._debounce_timers = {}  # key -> threading.Timer
        self._pending_jobs = {}     # key -> dict(kind, path, opts, deadline, reason)
        self._job_queue = []        # list of job dicts
        self._queue_cond = threading.Condition()

        self._worker_thread = None
        self._retry_thread = None
        self._http_thread = None
        self._tcp_listener = None

        self._load_settings(log_it=False)

    # ---------- 日志与 UI 通知 ----------

    def log(self, level, msg):
        ts = datetime.now().strftime("%H:%M:%S")
        line = u"[%s][%s] %s" % (ts, level, msg)
        with self._lock:
            self._logs.append(line)
            if len(self._logs) > MAX_LOG_ENTRIES:
                self._logs = self._logs[-MAX_LOG_ENTRIES:]

        kcps_logger = globals().get("Logger")
        try:
            if kcps_logger is not None:
                if level == "ERROR":
                    kcps_logger.Error(u"[热重载] " + msg)
                elif level == "WARN":
                    kcps_logger.Warn(u"[热重载] " + msg)
                else:
                    kcps_logger.Info(u"[热重载] " + msg)
            else:
                print(line)
        except Exception:
            pass

        self._notify_ui()

    def clear_logs(self):
        with self._lock:
            self._logs = []
        self._notify_ui()

    def _notify_ui(self):
        # 规避 KCPS 1.6.0.2 CustomScriptWorkflow.UserControl 阻断 default.json 保存，不挂载 WPF 面板
        pass

    # ---------- 配置管理 ----------

    def _load_settings(self, log_it=True):
        cfg = dict(DEFAULT_SETTINGS)
        if os.path.isfile(SETTINGS_PATH):
            try:
                raw = _read_text_with_retry(SETTINGS_PATH)
                parsed = json.loads(raw)
                if isinstance(parsed, dict):
                    cfg.update(parsed)
                self._settings_mtime = os.path.getmtime(SETTINGS_PATH)
            except Exception as ex:
                if log_it:
                    self.log("ERROR", u"读取热重载配置失败，沿用默认配置: %s" % ex)
        with self._lock:
            self._settings = cfg
        if log_it:
            self.log("INFO", u"已加载热重载配置: py=%s, conf=%s, port=%s" % (
                cfg.get("autoReloadScripts"), cfg.get("autoReloadConfigs"), cfg.get("httpPort")
            ))
        return cfg

    def get_settings(self):
        with self._lock:
            return dict(self._settings)

    def update_flag(self, key, value):
        with self._lock:
            self._settings[key] = bool(value)
        self.log("INFO", u"切换开关 %s = %s" % (key, value))

    def _is_ignored_file(self, path, watch_root=None):
        name = os.path.basename(path)
        if not name or name.startswith(".") or name.startswith("~") or name.endswith(".tmp") or name.endswith(".bak"):
            return True
        if _norm_path(path) == _norm_path(SCRIPT_SELF_PATH):
            return True
        cfg = self.get_settings()
        ignores = [str(x).lower() for x in cfg.get("ignoreFileNames", [])]
        if name.lower() in ignores:
            return True

        # 检查监听根目录下的相对子目录名，过滤 .work / backups / .git 等目录
        ignore_dirs = set(str(x).lower() for x in cfg.get("ignoreDirNames", []))
        if ignore_dirs:
            try:
                rel_dir = os.path.dirname(path)
                if watch_root:
                    rel_dir = os.path.relpath(rel_dir, watch_root)
                if rel_dir and rel_dir not in (".", ".."):
                    for seg in rel_dir.replace("/", "\\").split("\\"):
                        if seg and seg != "." and seg.lower() in ignore_dirs:
                            return True
            except Exception:
                pass
        return False

    # ---------- 生命周期 ----------

    def start(self):
        with self._lock:
            if self._running:
                return
            self._running = True
            self._stop_event.clear()

        self._load_settings(log_it=True)
        self._start_worker_threads()
        self._rebuild_watchers()
        self._seed_script_snapshots()
        self._start_http_server()
        self.log("INFO", u"热重载守护已启动 (KCPS 目录: %s)" % KCPS_DIR)
        self._notify_ui()

    def stop(self):
        with self._lock:
            if not self._running:
                return
            self._running = False
            self._stop_event.set()
            for t in list(self._debounce_timers.values()):
                try:
                    t.cancel()
                except Exception:
                    pass
            self._debounce_timers.clear()

        self._stop_watchers()
        self._stop_http_server()

        with self._queue_cond:
            self._queue_cond.notify_all()

        self.log("INFO", u"热重载守护已停止")
        self._notify_ui()

    def reload_settings_and_watchers(self):
        self._load_settings(log_it=True)
        if self._running:
            self._rebuild_watchers()
            self._seed_script_snapshots()
        self._notify_ui()
        return {
            "ok": True,
            "settings": self.get_settings(),
            "watchedScriptDirs": list(self._watched_script_dirs),
            "watchedConfigDirs": list(self._watched_config_dirs)
        }

    # ---------- 工作线程与防抖调度 ----------

    def _start_worker_threads(self):
        self._worker_thread = threading.Thread(target=self._worker_loop, name="KCPS-HotReload-Worker")
        self._worker_thread.daemon = True
        self._worker_thread.start()

        self._retry_thread = threading.Thread(target=self._retry_loop, name="KCPS-HotReload-Retry")
        self._retry_thread.daemon = True
        self._retry_thread.start()

    def _schedule_debounced(self, kind, path):
        if self._stop_event.is_set():
            return
        norm = _norm_path(path)
        key = "%s:%s" % (kind, norm)
        delay_sec = max(0.15, float(self.get_settings().get("debounceMs", 450)) / 1000.0)

        def _fire():
            with self._lock:
                self._debounce_timers.pop(key, None)
            if self._stop_event.is_set():
                return
            if kind == "settings":
                self.reload_settings_and_watchers()
            elif kind == "script":
                if self.get_settings().get("autoReloadScripts", True):
                    self.enqueue_job("script", path, {"source": "watcher"})
            elif kind == "config":
                if self.get_settings().get("autoReloadConfigs", True):
                    self.enqueue_job("config", path, {
                        "source": "watcher",
                        "importIfMissing": bool(self.get_settings().get("autoLoadNewConfigFiles", False)),
                        "restoreEnabled": bool(self.get_settings().get("restoreEnabledState", True)),
                        "preserveOrder": bool(self.get_settings().get("preserveGroupOrder", True)),
                    })

        with self._lock:
            old = self._debounce_timers.get(key)
            if old is not None:
                try:
                    old.cancel()
                except Exception:
                    pass
            timer = threading.Timer(delay_sec, _fire)
            timer.daemon = True
            self._debounce_timers[key] = timer
            timer.start()

    def enqueue_job(self, kind, path, opts=None, wait_result=False):
        done_evt = threading.Event() if wait_result else None
        result_box = [None]
        job = {
            "kind": kind,
            "path": path,
            "opts": opts or {},
            "done": done_evt,
            "result": result_box
        }
        with self._queue_cond:
            self._job_queue.append(job)
            self._queue_cond.notify()
        if wait_result:
            done_evt.wait(60.0)
            return result_box[0] if result_box[0] is not None else {"ok": False, "error": u"热重载操作超时"}
        return {"ok": True, "queued": True}

    def _worker_loop(self):
        while not self._stop_event.is_set():
            job = None
            with self._queue_cond:
                while not self._job_queue and not self._stop_event.is_set():
                    self._queue_cond.wait(0.5)
                if self._stop_event.is_set():
                    break
                if self._job_queue:
                    job = self._job_queue.pop(0)
            if job is None:
                continue
            try:
                if job["kind"] == "script":
                    res = self._execute_reload_script(job["path"], job["opts"])
                elif job["kind"] == "config":
                    res = self._execute_reload_config(job["path"], job["opts"])
                elif job["kind"] == "move":
                    res = self._execute_move_group(job["opts"])
                else:
                    res = {"ok": False, "error": "unknown job kind"}
            except Exception as ex:
                tb = traceback.format_exc()
                self.log("ERROR", u"执行热重载异常 (%s): %s" % (job.get("path"), ex))
                res = {"ok": False, "error": str(ex), "traceback": tb}
            job["result"][0] = res
            if job["done"] is not None:
                job["done"].set()
            self._notify_ui()

    def _retry_loop(self):
        while not self._stop_event.is_set():
            self._stop_event.wait(2.0)
            if self._stop_event.is_set():
                break
            now = time.time()
            due = []
            with self._lock:
                for key, entry in list(self._pending_jobs.items()):
                    if now > entry["deadline"]:
                        self._pending_jobs.pop(key, None)
                        self.log("WARN", u"延迟重载超时已放弃: %s (%s)" % (entry["path"], entry["reason"]))
                    else:
                        due.append((key, entry))
            for key, entry in due:
                with self._lock:
                    self._pending_jobs.pop(key, None)
                self.enqueue_job(entry["kind"], entry["path"], entry["opts"], wait_result=False)

    def _defer_job(self, kind, path, opts, reason):
        key = "%s:%s" % (kind, _norm_path(path))
        wait_sec = int(self.get_settings().get("skipExecutingWaitSeconds", 300))
        with self._lock:
            existing = self._pending_jobs.get(key)
            deadline = existing["deadline"] if existing else (time.time() + wait_sec)
            self._pending_jobs[key] = {
                "kind": kind,
                "path": path,
                "opts": opts,
                "deadline": deadline,
                "reason": reason
            }
        self.log("WARN", u"目标正在执行中，已加入空闲延迟队列: %s (%s)" % (os.path.basename(path or "ALL"), reason))

    # ---------- 文件监听器与自动目录发现 ----------

    def _discover_loaded_script_dirs(self):
        self_wf = globals().get("Workflow")
        def _collect():
            dirs = []
            if WorkflowUtility.Groups is None:
                return dirs
            for g in WorkflowUtility.Groups:
                for w in g:
                    if w is self_wf:
                        continue
                    if isinstance(w, ScriptWorkflow) and w.EnableScript and _is_local_script_path(w.Script):
                        p = os.path.abspath(str(w.Script).strip())
                        d = os.path.dirname(p)
                        if d and os.path.isdir(d):
                            dirs.append(d)
            return dirs
        try:
            return _ui_invoke(_collect)
        except Exception:
            return []

    def _seed_script_snapshots(self):
        self_wf = globals().get("Workflow")
        def _collect_paths():
            paths = []
            if WorkflowUtility.Groups is None:
                return paths
            for g in WorkflowUtility.Groups:
                for w in g:
                    if w is self_wf:
                        continue
                    if isinstance(w, ScriptWorkflow) and w.EnableScript and _is_local_script_path(w.Script):
                        paths.append(os.path.abspath(str(w.Script).strip()))
            return paths
        try:
            paths = _ui_invoke(_collect_paths)
        except Exception:
            paths = []
        seen = set()
        for p in paths:
            np = _norm_path(p)
            if np in seen or not os.path.isfile(p):
                continue
            seen.add(np)
            try:
                text = _read_text_with_retry(p, retries=2, delay=0.04)
                with self._lock:
                    self._script_snapshots[np] = text.splitlines()
            except Exception:
                pass

    def _stop_watchers(self):
        with self._lock:
            old = self._watchers
            self._watchers = []
        for w in old:
            try:
                w.EnableRaisingEvents = False
                w.Dispose()
            except Exception:
                pass

    def _rebuild_watchers(self):
        self._stop_watchers()
        cfg = self.get_settings()
        include_sub = bool(cfg.get("includeSubdirectories", True))
        created = []
        watched_py = []
        watched_conf = []

        def _make_watcher(directory, pattern, kind):
            if not directory or not os.path.isdir(directory):
                self.log("WARN", u"监听目录不存在，已跳过: %s" % directory)
                return None
            fsw = FileSystemWatcher()
            fsw.Path = directory
            fsw.Filter = pattern
            fsw.IncludeSubdirectories = (False if kind == "settings" else include_sub)
            fsw.NotifyFilter = (
                NotifyFilters.LastWrite | NotifyFilters.FileName | NotifyFilters.Size | NotifyFilters.CreationTime
            )

            def _on_changed(sender, e):
                try:
                    full_path = e.FullPath
                    if not full_path:
                        return
                    if _norm_path(full_path) == _norm_path(SETTINGS_PATH):
                        self._schedule_debounced("settings", full_path)
                        return
                    if self._is_ignored_file(full_path, watch_root=directory):
                        return
                    if os.path.isfile(full_path):
                        self._schedule_debounced(kind, full_path)
                except Exception:
                    pass

            fsw.Changed += _on_changed
            fsw.Created += _on_changed
            fsw.Renamed += _on_changed
            fsw.EnableRaisingEvents = True
            return fsw

        # 合并配置的脚本目录 + 自动发现的已加载本地 .py 目录
        raw_script_dirs = list(cfg.get("watchScriptDirs", []))
        if cfg.get("autoDiscoverScriptDirs", True):
            raw_script_dirs.extend(self._discover_loaded_script_dirs())

        seen_py = set()
        for entry in raw_script_dirs:
            d = _resolve_dir_entry(entry)
            nd = _norm_path(d)
            if not nd or nd in seen_py:
                continue
            seen_py.add(nd)
            w = _make_watcher(d, "*.py", "script")
            if w is not None:
                created.append(w)
                watched_py.append(d)
                self.log("INFO", u"监听 Python 目录: %s" % d)

        seen_conf = set()
        for entry in cfg.get("watchConfigDirs", []):
            d = _resolve_dir_entry(entry)
            nd = _norm_path(d)
            if not nd or nd in seen_conf:
                continue
            seen_conf.add(nd)
            w = _make_watcher(d, "*.conf.json", "config")
            if w is not None:
                created.append(w)
                watched_conf.append(d)
                self.log("INFO", u"监听配置组目录: %s" % d)

        # 监听热重载配置.json 自身
        if os.path.isdir(SCRIPT_DIR):
            w_cfg = _make_watcher(SCRIPT_DIR, os.path.basename(SETTINGS_PATH), "settings")
            if w_cfg is not None:
                created.append(w_cfg)

        with self._lock:
            self._watchers = created
            self._watched_script_dirs = watched_py
            self._watched_config_dirs = watched_conf

    # ---------- 1. 附加 Python 脚本热重载 ----------

    def _precompile_python_file(self, path):
        if not os.path.isfile(path):
            return False, u"文件不存在: %s" % path, None
        try:
            text = _read_text_with_retry(path)
            src = ScriptWorkflow.Engine.CreateScriptSourceFromFile(path, Encoding.UTF8)
            src.Compile()
            return True, None, text.splitlines()
        except Exception as ex:
            return False, u"Python 语法预编译失败: %s" % ex, None

    def _execute_reload_script(self, target_path, opts):
        self_wf = globals().get("Workflow")
        target_norm = _norm_path(target_path) if target_path else None
        diff_summary = None
        new_lines_cache = {}

        if target_path:
            ok, err, lines = self._precompile_python_file(target_path)
            if not ok:
                self.log("ERROR", u"拒绝重载 %s — %s" % (os.path.basename(target_path), err))
                return {"ok": False, "path": target_path, "error": err}
            new_lines_cache[target_norm] = lines
            with self._lock:
                old_lines = self._script_snapshots.get(target_norm)
            diff_summary = _compute_line_diff_summary(old_lines, lines)

        # 在 UI 线程快照匹配的执行单元
        def _collect():
            matched = []
            for g in WorkflowUtility.Groups:
                for w in g:
                    if w is self_wf:
                        continue
                    if not isinstance(w, ScriptWorkflow):
                        continue
                    if not w.EnableScript or not _is_local_script_path(w.Script):
                        continue
                    w_norm = _norm_path(w.Script)
                    if target_norm is None or w_norm == target_norm:
                        matched.append((g.Name, w, str(w.Script)))
            return matched

        targets = _ui_invoke(_collect)
        if not targets:
            msg = u"当前已加载配置中无执行单元引用脚本: %s" % (os.path.basename(target_path) if target_path else "ALL")
            if opts.get("source") != "watcher":
                self.log("INFO", msg)
            return {"ok": True, "reloaded": 0, "skipped": 0, "message": msg}

        # 全量重载时对涉及的唯一脚本文件逐一做预编译检查
        bad_files = {}
        if target_norm is None:
            checked = set()
            for _, _, spath in targets:
                sn = _norm_path(spath)
                if sn in checked:
                    continue
                checked.add(sn)
                ok, err, lines = self._precompile_python_file(spath)
                if not ok:
                    bad_files[sn] = err
                    self.log("ERROR", u"跳过语法错误的脚本 %s — %s" % (os.path.basename(spath), err))
                else:
                    new_lines_cache[sn] = lines

        reloaded = 0
        deferred = 0
        errors = []

        for group_name, wf, orig_script in targets:
            sn = _norm_path(orig_script)
            if sn in bad_files:
                errors.append({"group": group_name, "workflow": wf.Name, "error": bad_files[sn]})
                continue

            is_exec = _ui_invoke(lambda w=wf: isinstance(w, TriggerWorkflow) and bool(w.IsExecuting))
            if is_exec and not opts.get("force", False):
                deferred += 1
                self._defer_job("script", orig_script, opts, u"%s/%s 正在执行" % (group_name, wf.Name))
                continue

            try:
                was_enabled = _ui_invoke(lambda w=wf: bool(w.Enabled))
                if was_enabled:
                    _run_ui_async(lambda w=wf: w.DisableAsync(CT_NONE))

                def _rebind(w=wf, p=orig_script):
                    w.Script = ""
                    w.Script = p
                _ui_invoke(_rebind)

                if was_enabled:
                    _run_ui_async(lambda w=wf: w.EnableAsync(CT_NONE))

                st = _ui_invoke(lambda w=wf: w.ScriptType)
                if st == ScriptType.Error:
                    err_msg = u"脚本初始化失败 (ScriptType.Error)"
                    errors.append({"group": group_name, "workflow": wf.Name, "error": err_msg})
                    self.log("ERROR", u"重载失败 [%s / %s]: %s" % (group_name, wf.Name, err_msg))
                else:
                    reloaded += 1
            except Exception as ex:
                errors.append({"group": group_name, "workflow": wf.Name, "error": str(ex)})
                self.log("ERROR", u"重载执行单元异常 [%s / %s]: %s" % (group_name, wf.Name, ex))

        if reloaded > 0:
            with self._lock:
                for sn, lines in new_lines_cache.items():
                    if sn not in bad_files:
                        self._script_snapshots[sn] = lines

        label = os.path.basename(target_path) if target_path else u"全部本地脚本"
        extra = (u" | %s" % diff_summary) if diff_summary else u""
        self.log("INFO", u"脚本热重载完成 [%s]: 成功 %d 个, 延迟 %d 个, 失败 %d 个%s" % (
            label, reloaded, deferred, len(errors), extra
        ))
        return {
            "ok": len(errors) == 0,
            "path": target_path,
            "reloaded": reloaded,
            "deferred": deferred,
            "diff": diff_summary,
            "errors": errors
        }

    # ---------- 配置组精准定位移动引擎（支持上移/下移与批量相对保序） ----------

    def _move_group_adjacent_ui(self, grp, ref_grp, mode):
        """
        必须在 UI 线程调用：将单个 grp 移动到 ref_grp 的紧邻前(before)或紧邻后(after)。
        支持上移与下移，避免任何 off-by-one 误差。
        """
        if grp is ref_grp:
            return
        cur_idx = -1
        ref_idx = -1
        for i, item in enumerate(WorkflowUtility.Groups):
            if item is grp:
                cur_idx = i
            if item is ref_grp:
                ref_idx = i
        if cur_idx < 0 or ref_idx < 0:
            return

        if mode == "before":
            target_idx = (ref_idx - 1) if cur_idx < ref_idx else ref_idx
        else:
            target_idx = ref_idx if cur_idx < ref_idx else (ref_idx + 1)

        target_idx = max(0, min(target_idx, WorkflowUtility.Groups.Count - 1))
        move_list = List[WorkflowGroup]()
        move_list.Add(grp)
        while cur_idx > target_idx:
            WorkflowUtility.MoveUpWorkflowGroup(move_list)
            cur_idx -= 1
        while cur_idx < target_idx:
            WorkflowUtility.MoveDownWorkflowGroup(move_list)
            cur_idx += 1

    def _position_groups(self, target_groups, insert_index=None, insert_before=None, insert_after=None):
        """
        将 target_groups（保持其相对顺序）精准移动到指定位置。
        优先级：insert_before > insert_after > insert_index（支持负数索引，如 -1 表示末尾）。
        返回 (ok, warning_or_error, moved_details)
        """
        if not target_groups:
            return True, None, []

        def _find_idx(seq, obj):
            for i, item in enumerate(seq):
                if item is obj:
                    return i
            return -1

        def _in_targets(obj):
            for t in target_groups:
                if t is obj:
                    return True
            return False

        def _do():
            all_gs = list(WorkflowUtility.Groups)
            before_indices = [_find_idx(all_gs, g) for g in target_groups]

            # 1) before 指定锚点配置组
            if insert_before:
                anchor = None
                for g in WorkflowUtility.Groups:
                    if str(g.Name) == str(insert_before) and not _in_targets(g):
                        anchor = g
                        break
                if anchor is None:
                    return False, u"未找到目标锚点配置组 (before): %s" % insert_before, []
                for grp in target_groups:
                    self._move_group_adjacent_ui(grp, anchor, "before")

            # 2) after 指定锚点配置组
            elif insert_after:
                anchor = None
                for g in WorkflowUtility.Groups:
                    if str(g.Name) == str(insert_after) and not _in_targets(g):
                        anchor = g
                        break
                if anchor is None:
                    return False, u"未找到目标锚点配置组 (after): %s" % insert_after, []
                ref = anchor
                for grp in target_groups:
                    self._move_group_adjacent_ui(grp, ref, "after")
                    ref = grp

            # 3) index 绝对位置（归约到非移动元素的 before/after，确保批量移动零误差）
            elif insert_index is not None:
                try:
                    raw_idx = int(insert_index)
                except Exception:
                    return False, u"无效的 insertIndex 值: %s" % insert_index, []
                others = [g for g in WorkflowUtility.Groups if not _in_targets(g)]
                if others:
                    if raw_idx < 0:
                        slot = max(0, len(others) + raw_idx + 1)
                    else:
                        slot = max(0, min(raw_idx, len(others)))
                    if slot < len(others):
                        anchor = others[slot]
                        for grp in target_groups:
                            self._move_group_adjacent_ui(grp, anchor, "before")
                    else:
                        ref = others[-1]
                        for grp in target_groups:
                            self._move_group_adjacent_ui(grp, ref, "after")
                            ref = grp

            after_all = list(WorkflowUtility.Groups)
            moved = []
            for idx_pos, grp in enumerate(target_groups):
                moved.append({
                    "name": str(grp.Name),
                    "from": before_indices[idx_pos],
                    "to": _find_idx(after_all, grp)
                })
            return True, None, moved

        return _ui_invoke(_do)

    def _execute_move_group(self, opts):
        raw_names = opts.get("names")
        if not raw_names:
            single = opts.get("name")
            raw_names = [single] if single else []
        elif isinstance(raw_names, str):
            raw_names = [raw_names]
        names = [str(x).strip() for x in raw_names if x and str(x).strip()]
        if not names:
            return {"ok": False, "error": u"缺少要移动的配置组名称 (name 或 names)"}

        insert_index = opts.get("insertIndex", opts.get("index"))
        insert_before = opts.get("insertBefore", opts.get("before"))
        insert_after = opts.get("insertAfter", opts.get("after"))
        if insert_index is None and not insert_before and not insert_after:
            return {"ok": False, "error": u"缺少目标位置参数 (index / before / after 三选一)"}

        def _find_targets():
            found = []
            missing = []
            all_gs = list(WorkflowUtility.Groups)
            for n in names:
                matched = [g for g in all_gs if str(g.Name) == n]
                if not matched:
                    missing.append(n)
                else:
                    for m in matched:
                        if m not in found:
                            found.append(m)
            return found, missing

        targets, missing = _ui_invoke(_find_targets)
        if missing:
            err = u"未找到要移动的配置组: %s" % ", ".join(missing)
            self.log("WARN", err)
            return {"ok": False, "error": err, "missing": missing}

        ok, err, moved = self._position_groups(
            targets,
            insert_index=insert_index,
            insert_before=insert_before,
            insert_after=insert_after
        )
        if not ok:
            self.log("WARN", err)
            return {"ok": False, "error": err}

        summary = ", ".join([u"%s(%d->%d)" % (m["name"], m["from"], m["to"]) for m in moved])
        self.log("INFO", u"配置组位置已调整: %s" % summary)
        return {"ok": True, "moved": moved}

    # ---------- 2. .conf.json 配置组热重载 ----------

    def _parse_conf_group_names(self, path):
        if not os.path.isfile(path):
            return None, u"配置文件不存在: %s" % path
        try:
            text = _read_text_with_retry(path)
            arr = JArray.Parse(text)
            names = []
            for item in arr:
                n = item["Name"]
                if n is not None:
                    names.append(str(n))
            if not names:
                return None, u"配置文件中未找到任何配置组"
            return names, None
        except Exception as ex:
            return None, u"JSON 解析失败: %s" % ex

    def _execute_reload_config(self, path, opts):
        if not path:
            return {"ok": False, "error": u"缺少配置文件 path"}

        group_names, err = self._parse_conf_group_names(path)
        if err is not None:
            self.log("ERROR", u"拒绝重载配置 %s — %s" % (os.path.basename(path), err))
            return {"ok": False, "path": path, "error": err}

        self_wf = globals().get("Workflow")
        self_group = _ui_invoke(lambda: self_wf.ParentGroup if self_wf is not None else None)
        self_group_name = _ui_invoke(lambda: str(self_group.Name) if self_group is not None else None)

        if self_group_name and self_group_name in group_names:
            msg = u"跳过包含守护自身的配置文件: %s" % os.path.basename(path)
            self.log("WARN", msg)
            return {"ok": False, "path": path, "error": msg}

        import_if_missing = bool(opts.get("importIfMissing", False))
        restore_enabled = bool(opts.get("restoreEnabled", True))
        preserve_order = bool(opts.get("preserveOrder", True))
        force = bool(opts.get("force", False))

        # 快照现有同名配置组
        def _inspect_existing():
            existing = []
            executing = []
            all_groups = list(WorkflowUtility.Groups)
            for idx, g in enumerate(all_groups):
                gname = str(g.Name)
                if gname in group_names:
                    wf_states_by_guid = {}
                    wf_states_by_name = {}
                    wf_names = []
                    for w in g:
                        wf_states_by_guid[str(w.Guid)] = bool(w.Enabled)
                        wf_states_by_name[str(w.Name)] = bool(w.Enabled)
                        wf_names.append(str(w.Name))
                        if isinstance(w, TriggerWorkflow) and bool(w.IsExecuting):
                            executing.append(u"%s/%s" % (gname, w.Name))
                    existing.append({
                        "group": g,
                        "name": gname,
                        "index": idx,
                        "by_guid": wf_states_by_guid,
                        "by_name": wf_states_by_name,
                        "wf_names": wf_names
                    })
            return existing, executing

        existing_list, executing_wfs = _ui_invoke(_inspect_existing)

        if not existing_list and not import_if_missing:
            msg = u"忽略未加载的配置（如需主动导入请传 importIfMissing 或开启 autoLoadNewConfigFiles）: %s" % os.path.basename(path)
            if opts.get("source") != "watcher":
                self.log("INFO", msg)
            return {"ok": True, "skipped": True, "reason": "not_loaded", "groups": group_names, "message": msg}

        if executing_wfs and not force:
            self._defer_job("config", path, opts, u"执行中: %s" % ", ".join(executing_wfs))
            return {"ok": True, "deferred": True, "executing": executing_wfs, "path": path}

        old_meta = {}
        for info in existing_list:
            if info["name"] not in old_meta:
                old_meta[info["name"]] = info

        # Step 1: 移除所有同名旧配置组
        for info in existing_list:
            g = info["group"]
            _run_ui_async(lambda grp=g: WorkflowUtility.RemoveWorkflowGroupAsync(grp))

        # Step 2: 记录加载前数量并调用官方 LoadWorkflowGroupsAsync
        before_count = _ui_invoke(lambda: WorkflowUtility.Groups.Count)
        _run_ui_async(lambda p=path: WorkflowUtility.LoadWorkflowGroupsAsync(p, CT_NONE))

        # Step 3: 收集刚加载的新配置组
        def _get_new_groups():
            gs = list(WorkflowUtility.Groups)
            return gs[before_count:]
        new_groups = _ui_invoke(_get_new_groups)

        # Step 4: 定位新载入的配置组（显式目标位置优先；其次替换时按原位还原；新导入时按配置默认位置）
        cfg = self.get_settings()
        req_index = opts.get("insertIndex", opts.get("index"))
        req_before = opts.get("insertBefore", opts.get("before"))
        req_after = opts.get("insertAfter", opts.get("after"))
        has_explicit_pos = (req_index is not None) or bool(req_before) or bool(req_after)

        position_warning = None
        if has_explicit_pos:
            pos_ok, pos_err, _ = self._position_groups(
                new_groups,
                insert_index=req_index,
                insert_before=req_before,
                insert_after=req_after
            )
            if not pos_ok:
                position_warning = pos_err
                self.log("WARN", u"指定位置调整未生效（已保留在载入位置）: %s" % pos_err)
        elif preserve_order and old_meta:
            # Step 4a: 先把原本就存在的老组按原索引升序归位
            placed = [False] * len(new_groups)
            ordered_pairs = []
            for idx_in_file, ng in enumerate(new_groups):
                gname = _ui_invoke(lambda g=ng: str(g.Name))
                if gname in old_meta:
                    ordered_pairs.append((old_meta[gname]["index"], idx_in_file, ng))
            ordered_pairs.sort(key=lambda item: item[0])

            for target_idx, idx_in_file, ng in ordered_pairs:
                self._position_groups([ng], insert_index=target_idx)
                placed[idx_in_file] = True

            # Step 4b: 对同文件里新增的组，按 .conf.json 内排列顺序自动紧邻同文件组落位
            if any(placed) and not all(placed):
                def _place_new_siblings():
                    for idx_in_file, ng in enumerate(new_groups):
                        if placed[idx_in_file]:
                            continue
                        prev_anchor = None
                        for j in range(idx_in_file - 1, -1, -1):
                            if placed[j]:
                                prev_anchor = new_groups[j]
                                break
                        if prev_anchor is not None:
                            self._move_group_adjacent_ui(ng, prev_anchor, "after")
                            placed[idx_in_file] = True
                            continue
                        next_anchor = None
                        for j in range(idx_in_file + 1, len(new_groups)):
                            if placed[j]:
                                next_anchor = new_groups[j]
                                break
                        if next_anchor is not None:
                            self._move_group_adjacent_ui(ng, next_anchor, "before")
                            placed[idx_in_file] = True
                _ui_invoke(_place_new_siblings)
            elif not any(placed):
                def_before = cfg.get("newGroupInsertBefore")
                def_after = cfg.get("newGroupInsertAfter")
                def_index = cfg.get("newGroupInsertIndex")
                if def_before or def_after or (def_index is not None):
                    pos_ok, pos_err, _ = self._position_groups(
                        new_groups,
                        insert_index=def_index,
                        insert_before=def_before,
                        insert_after=def_after
                    )
                    if not pos_ok:
                        position_warning = pos_err
                        self.log("WARN", u"默认新配置位置未生效: %s" % pos_err)
        elif not old_meta:
            def_before = cfg.get("newGroupInsertBefore")
            def_after = cfg.get("newGroupInsertAfter")
            def_index = cfg.get("newGroupInsertIndex")
            if def_before or def_after or (def_index is not None):
                pos_ok, pos_err, _ = self._position_groups(
                    new_groups,
                    insert_index=def_index,
                    insert_before=def_before,
                    insert_after=def_after
                )
                if not pos_ok:
                    position_warning = pos_err
                    self.log("WARN", u"默认新配置位置未生效: %s" % pos_err)

        # Step 5: 还原执行单元的启用/禁用状态并统计单元数变化
        restored_count = 0
        group_changes = []
        for ng in new_groups:
            gname = _ui_invoke(lambda g=ng: str(g.Name))
            wfs = _ui_invoke(lambda g=ng: list(g))
            new_wf_names = [_ui_invoke(lambda x=w: str(x.Name)) for w in wfs]
            meta = old_meta.get(gname)

            if meta:
                old_cnt = len(meta["wf_names"])
                new_cnt = len(new_wf_names)
                if old_cnt != new_cnt:
                    group_changes.append(u"%s(单元 %d->%d)" % (gname, old_cnt, new_cnt))
                else:
                    group_changes.append(u"%s(%d单元)" % (gname, new_cnt))
            else:
                group_changes.append(u"%s(新导入 %d单元)" % (gname, len(new_wf_names)))

            if restore_enabled and meta:
                for w in wfs:
                    guid_s = _ui_invoke(lambda x=w: str(x.Guid))
                    name_s = _ui_invoke(lambda x=w: str(x.Name))
                    if guid_s in meta["by_guid"]:
                        want = meta["by_guid"][guid_s]
                    elif name_s in meta["by_name"]:
                        want = meta["by_name"][name_s]
                    else:
                        continue
                    cur = _ui_invoke(lambda x=w: bool(x.Enabled))
                    if want and not cur:
                        _run_ui_async(lambda x=w: x.EnableAsync(CT_NONE))
                        restored_count += 1
                    elif (not want) and cur:
                        _run_ui_async(lambda x=w: x.DisableAsync(CT_NONE))
                        restored_count += 1

        loaded_info = _ui_invoke(lambda: [
            {"name": str(g.Name), "index": list(WorkflowUtility.Groups).index(g)}
            for g in new_groups if g in list(WorkflowUtility.Groups)
        ])
        loaded_names = [x["name"] for x in loaded_info]
        pos_str = ", ".join([u"%s@#%d" % (x["name"], x["index"]) for x in loaded_info])
        self.log("INFO", u"配置热重载完成 [%s]: 替换 %d 组 -> 新载入 %d 组 [%s] (位置: %s), 同步状态 %d 项" % (
            os.path.basename(path), len(existing_list), len(loaded_names), ", ".join(group_changes), pos_str, restored_count
        ))
        res_obj = {
            "ok": True,
            "path": path,
            "removed": len(existing_list),
            "loaded": loaded_names,
            "positions": loaded_info,
            "changes": group_changes,
            "restoredStates": restored_count
        }
        if position_warning:
            res_obj["positionWarning"] = position_warning
        return res_obj

    # ---------- 状态查询 ----------

    def get_status(self):
        def _snap_groups():
            out = []
            for idx, g in enumerate(WorkflowUtility.Groups):
                enabled_cnt = 0
                exec_cnt = 0
                py_cnt = 0
                for w in g:
                    if w.Enabled:
                        enabled_cnt += 1
                    if isinstance(w, TriggerWorkflow) and w.IsExecuting:
                        exec_cnt += 1
                    if isinstance(w, ScriptWorkflow) and w.EnableScript and _is_local_script_path(w.Script):
                        py_cnt += 1
                out.append({
                    "index": idx,
                    "name": str(g.Name),
                    "workflows": g.Count,
                    "enabled": enabled_cnt,
                    "executing": exec_cnt,
                    "localScripts": py_cnt
                })
            return out

        groups = _ui_invoke(_snap_groups)
        with self._lock:
            pending = [
                {"kind": v["kind"], "path": v["path"], "reason": v["reason"]}
                for v in self._pending_jobs.values()
            ]
            logs = list(self._logs[-30:])
            running = self._running
            w_py = list(self._watched_script_dirs)
            w_conf = list(self._watched_config_dirs)
        return {
            "ok": True,
            "running": running,
            "kcpsDir": KCPS_DIR,
            "scriptPath": SCRIPT_SELF_PATH,
            "settingsPath": SETTINGS_PATH,
            "watchedScriptDirs": w_py,
            "watchedConfigDirs": w_conf,
            "settings": self.get_settings(),
            "groups": groups,
            "pending": pending,
            "logs": logs
        }

    # ---------- 3. 本地 Loopback HTTP 服务 (TcpListener，无需管理员权限) ----------

    def _start_http_server(self):
        cfg = self.get_settings()
        if not cfg.get("httpEnabled", True):
            return
        port = int(cfg.get("httpPort", 65519))
        try:
            listener = TcpListener(IPAddress.Loopback, port)
            listener.Start()
            self._tcp_listener = listener
            self._http_thread = threading.Thread(target=self._http_accept_loop, name="KCPS-HotReload-HTTP")
            self._http_thread.daemon = True
            self._http_thread.start()
            self.log("INFO", u"本地 HTTP 控制接口已启动: http://127.0.0.1:%d" % port)
        except Exception as ex:
            self._tcp_listener = None
            self.log("ERROR", u"启动本地 HTTP 控制接口失败 (端口 %d): %s" % (port, ex))

    def _stop_http_server(self):
        listener = self._tcp_listener
        self._tcp_listener = None
        if listener is not None:
            try:
                listener.Stop()
            except Exception:
                pass

    def _http_accept_loop(self):
        while not self._stop_event.is_set() and self._tcp_listener is not None:
            try:
                client = self._tcp_listener.AcceptTcpClient()
            except Exception:
                if self._stop_event.is_set():
                    break
                time.sleep(0.2)
                continue
            t = threading.Thread(target=self._handle_http_client, args=(client,))
            t.daemon = True
            t.start()

    def _handle_http_client(self, client):
        try:
            client.ReceiveTimeout = 5000
            client.SendTimeout = 5000
            stream = client.GetStream()
            buf = bytearray()
            tmp = System.Array.CreateInstance(System.Byte, 4096)

            header_end = -1
            content_length = 0

            while True:
                n = stream.Read(tmp, 0, tmp.Length)
                if n <= 0:
                    break
                for i in range(n):
                    buf.append(tmp[i])
                if header_end < 0:
                    idx = buf.find(b"\r\n\r\n")
                    if idx >= 0:
                        header_end = idx
                        head_text = bytes(buf[:header_end]).decode("utf-8", "replace")
                        for line in head_text.split("\r\n")[1:]:
                            if ":" in line:
                                k, v = line.split(":", 1)
                                if k.strip().lower() == "content-length":
                                    try:
                                        content_length = int(v.strip())
                                    except Exception:
                                        content_length = 0
                if header_end >= 0:
                    body_len = len(buf) - (header_end + 4)
                    if content_length > HTTP_MAX_BODY_BYTES:
                        self._write_http_json(stream, 413, {"ok": False, "error": "Payload too large"})
                        return
                    if body_len >= content_length:
                        break

            if header_end < 0:
                return

            head_text = bytes(buf[:header_end]).decode("utf-8", "replace")
            req_line = head_text.split("\r\n")[0]
            parts = req_line.split(" ")
            method = parts[0].upper() if len(parts) >= 1 else "GET"
            raw_path = parts[1] if len(parts) >= 2 else "/"
            route = raw_path.split("?", 1)[0]

            body_bytes = bytes(buf[header_end + 4: header_end + 4 + content_length]) if content_length > 0 else b""
            payload = {}
            if body_bytes:
                try:
                    payload = json.loads(body_bytes.decode("utf-8"))
                except Exception as ex:
                    self._write_http_json(stream, 400, {"ok": False, "error": "Invalid JSON body: %s" % ex})
                    return

            if method == "GET" and route in ("/", "/status"):
                self._write_http_json(stream, 200, self.get_status())
            elif method == "POST" and route == "/reload-script":
                res = self.enqueue_job("script", payload.get("path"), {
                    "source": "http",
                    "force": bool(payload.get("force", False))
                }, wait_result=True)
                self._write_http_json(stream, 200 if res.get("ok") else 400, res)
            elif method == "POST" and route == "/reload-config":
                cfg = self.get_settings()
                res = self.enqueue_job("config", payload.get("path"), {
                    "source": "http",
                    "importIfMissing": bool(payload.get("importIfMissing", False)),
                    "restoreEnabled": bool(payload.get("restoreEnabled", cfg.get("restoreEnabledState", True))),
                    "preserveOrder": bool(payload.get("preserveOrder", cfg.get("preserveGroupOrder", True))),
                    "insertIndex": payload.get("insertIndex", payload.get("index")),
                    "insertBefore": payload.get("insertBefore", payload.get("before")),
                    "insertAfter": payload.get("insertAfter", payload.get("after")),
                    "force": bool(payload.get("force", False))
                }, wait_result=True)
                self._write_http_json(stream, 200 if res.get("ok") else 400, res)
            elif method == "POST" and route == "/move-group":
                res = self.enqueue_job("move", None, {
                    "source": "http",
                    "name": payload.get("name"),
                    "names": payload.get("names"),
                    "insertIndex": payload.get("insertIndex", payload.get("index")),
                    "insertBefore": payload.get("insertBefore", payload.get("before")),
                    "insertAfter": payload.get("insertAfter", payload.get("after"))
                }, wait_result=True)
                self._write_http_json(stream, 200 if res.get("ok") else 400, res)
            elif method == "POST" and route == "/reload-settings":
                res = self.reload_settings_and_watchers()
                self._write_http_json(stream, 200, res)
            else:
                self._write_http_json(stream, 404, {"ok": False, "error": "Not found: %s %s" % (method, route)})
        except Exception as ex:
            try:
                self._write_http_json(client.GetStream(), 500, {"ok": False, "error": str(ex)})
            except Exception:
                pass
        finally:
            try:
                client.Close()
            except Exception:
                pass

    def _write_http_json(self, stream, status_code, obj):
        reason = {200: "OK", 400: "Bad Request", 404: "Not Found", 413: "Payload Too Large", 500: "Internal Server Error"}.get(status_code, "OK")
        body_str = json.dumps(obj, ensure_ascii=False, indent=2)
        body_bytes = Encoding.UTF8.GetBytes(body_str)
        header_str = (
            "HTTP/1.1 %d %s\r\n"
            "Content-Type: application/json; charset=utf-8\r\n"
            "Content-Length: %d\r\n"
            "Connection: close\r\n"
            "\r\n"
        ) % (status_code, reason, body_bytes.Length)
        header_bytes = Encoding.ASCII.GetBytes(header_str)
        stream.Write(header_bytes, 0, header_bytes.Length)
        stream.Write(body_bytes, 0, body_bytes.Length)
        stream.Flush()


# 单例守护实例
_DAEMON = HotReloadDaemon()


# ===================================================
# KCPS ScriptWorkflow / MemoWorkflow 官方生命周期导出函数
# ===================================================

def OnEnabled():
    _DAEMON.start()


def OnDisabled():
    _DAEMON.stop()


def OnDispose():
    _DAEMON.stop()


def OnEvent(e):
    # 支持通过 KCPS 内置 UserEvent 触发重载（例如 UserEvent("HotReload:Scripts")）
    try:
        if isinstance(e, UserEvent) and e.Message:
            msg = str(e.Message).strip()
            if msg == "HotReload:Scripts":
                _DAEMON.enqueue_job("script", None, {"source": "event"})
            elif msg.startswith("HotReload:Script:"):
                _DAEMON.enqueue_job("script", msg[len("HotReload:Script:"):].strip(), {"source": "event"})
            elif msg.startswith("HotReload:Config:"):
                _DAEMON.enqueue_job("config", msg[len("HotReload:Config:"):].strip(), {
                    "source": "event",
                    "importIfMissing": False,
                    "restoreEnabled": True,
                    "preserveOrder": True
                })
    except Exception as ex:
        _DAEMON.log("ERROR", u"处理热重载事件异常: %s" % ex)
    return False


def OnProcess():
    # 手动点击“立即触发”时，重载全部本地 Python 脚本
    _DAEMON.enqueue_job("script", None, {"source": "manual_trigger"})


def OnRenderUserControl():
    """
    KCPS 1.6.0.2 的 CustomScriptWorkflow.UserControl 属性未标记 [JsonIgnore]，
    后台线程保存 default.json 时会对返回的 WPF UserControl 做跨线程序列化并抛异常，
    导致 default.json 自动保存持续静默失败。
    因此固定返回 None，改由 MemoWorkflow + 本地 HTTP 接口 (127.0.0.1:65519) 提供状态与控制。
    """
    return None


# ===================================================
# 兼容“调试 -> 在新线程执行脚本文件”独立启动模式
# ===================================================

if globals().get("Workflow") is None and __name__ in ("__main__", "<module>"):
    _DAEMON.start()
