# -*- coding: utf-8 -*-
"""R2 隐藏用例：Web 界面（junkcleaner/web/app.js）在真 Chromium 里的行为。

    python tests\\test_hidden_r2_web.py

做法：把 web/ 复制到 %TEMP%，在前面插一段假 pywebview 桥接（stub.js），
用无头 Edge + CDP 驱动真实页面。产品代码只读不写；所有数据都是 fixture。

覆盖：XSS（所有进 innerHTML 的字段）、确认链（默认焦点 / 双击 / 直删文案）、
      预览与执行传参、扫描状态机（扫描中再点扫描 / 取消后继续勾选）。
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WEB = os.path.join(ROOT, "junkcleaner", "web")
sys.path.insert(0, ROOT)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

PASSED = 0
FAILED = 0
SKIPPED = 0

EDGE_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    os.path.join(os.environ.get("PROGRAMFILES(X86)", ""), r"Microsoft\Edge\Application\msedge.exe"),
]


def check(name, cond, extra=""):
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  ok   {name}")
    else:
        FAILED += 1
        print(f"  FAIL {name} {extra}")


def skip(name, why):
    global SKIPPED
    SKIPPED += 1
    print(f"  skip {name}（{why}）")


# ---------------------------------------------------------------- stub（假桥接）

STUB = r"""
(function () {
  'use strict';
  window.__XSS = [];
  window.__CALLS = [];
  window.__SCEN = new URLSearchParams(location.search).get('scen') || 'normal';
  function push(name, payload) { window.__CALLS.push([name, JSON.parse(JSON.stringify(payload || {}))]); }
  function can(field) { return '<img src=x onerror="window.__XSS.push(\'' + field + '\')">'; }

  var NORMAL = {
    ok: true,
    items: [
      { id: 'temp:0001', category: 'temp', category_label: '临时文件', name: 'Temp',
        path: 'C:\\Users\\u\\AppData\\Local\\Temp', size: 6291456, size_text: '6 MB',
        safety: 'A', tier: 'safe', tier_label: '零风险', what: '临时目录', impact: '会重建',
        short: '删了会重建', selectable: true, protected: false, protect_reason: '',
        protect_code: '', locked: false, note: '', delete_mode: 'truncate',
        mode_label: '清空内容（保留目录）', files: 2, kind: 'dir', truncated: false,
        mtime: 1700000000, parent: '' },
      { id: 'browser:0001', category: 'browser', category_label: '浏览器缓存', name: 'Cache',
        path: 'C:\\Users\\u\\AppData\\Local\\Chrome\\Cache', size: 1048576, size_text: '1 MB',
        safety: 'A', tier: 'rebuild', tier_label: '会重建', what: '缓存', impact: '首次打开变慢',
        short: '删了会重新下载', selectable: true, protected: false, protect_reason: '',
        protect_code: '', locked: false, note: '', delete_mode: 'recycle',
        mode_label: '移入回收站', files: 9, kind: 'dir', truncated: false,
        mtime: 1700000000, parent: '' },
      { id: 'hiberfil:0001', category: 'hiberfil', category_label: '休眠文件', name: 'hiberfil.sys',
        path: 'C:\\hiberfil.sys', size: 2147483648, size_text: '2 GB', safety: 'C',
        tier: 'report', tier_label: '仅报告', what: '休眠镜像', impact: '需要手动关休眠',
        short: '只能用 powercfg 关', selectable: false, protected: true,
        protect_reason: '系统文件，工具不代劳', protect_code: 'MANUAL', locked: false,
        note: '需要管理员', delete_mode: 'manual', mode_label: '手动处理', files: 1,
        kind: 'file', truncated: false, mtime: 1700000000, parent: '' }
    ],
    summary: {
      total_items: 3, total_size: 7340032, total_size_text: '7 MB',
      safe_items: 1, safe_size: 6291456, safe_size_text: '6 MB',
      selectable_items: 2, selectable_size: 7340032, selectable_size_text: '7 MB',
      report_items: 1, report_size: 2147483648, report_size_text: '2 GB',
      categories: [
        { id: 'temp', label: '临时文件', count: 1, size: 6291456, size_text: '6 MB',
          tier: 'safe', tier_label: '零风险', what: '临时目录', impact: '会重建',
          short: '删了会重建', selectable_count: 1, selectable_size: 6291456, report_count: 0 },
        { id: 'browser', label: '浏览器缓存', count: 1, size: 1048576, size_text: '1 MB',
          tier: 'rebuild', tier_label: '会重建', what: '缓存', impact: '首次打开变慢',
          short: '删了会重新下载', selectable_count: 1, selectable_size: 1048576, report_count: 0 },
        { id: 'hiberfil', label: '休眠文件', count: 1, size: 2147483648, size_text: '2 GB',
          tier: 'report', tier_label: '仅报告', what: '休眠镜像', impact: '需要手动',
          short: '只能 powercfg', selectable_count: 0, selectable_size: 0, report_count: 1 }
      ]
    },
    errors: [], notes: [], duration_sec: 0.75, scanned_at: 1700000000
  };

  function poisoned() {
    var r = JSON.parse(JSON.stringify(NORMAL));
    var it = r.items[0];
    it.name = can('item.name') + '名字';
    it.path = 'C:\\x\\' + can('item.path') + 'p.bin';
    it.category_label = can('item.category_label') + '临时文件';
    it.note = can('item.note') + '原始说明';
    it.protect_reason = can('item.protect_reason') + '保护原因';
    it.protect_code = can('item.protect_code') + 'MANUAL';
    it.mode_label = can('item.mode_label') + '移入回收站';
    var c = r.summary.categories[0];
    c.label = can('cat.label') + '临时文件';
    c.short = can('cat.short') + '短说明';
    c.what = can('cat.what') + '是什么';
    c.impact = can('cat.impact') + '会怎样';
    c.tier_label = can('cat.tier_label') + '零风险';
    r.errors = [{ probe: 'temp', label: can('err.label') + '临时', error: can('err.error') + '读不动' }];
    r.notes = [can('notes') + '一条提示'];
    return r;
  }

  var RESULT = (window.__SCEN === 'xss') ? poisoned() : NORMAL;
  var polls = 0;
  var cancelled = false;

  window.__api = {
    scan_start: function (p) { push('scan_start', p); polls = 0; cancelled = false; return Promise.resolve({ ok: true, scan_id: 's1' }); },
    scan_status: function (p) {
      push('scan_status', { scan_id: p && p.scan_id });
      polls += 1;
      if (window.__SCEN === 'slow') {
        return Promise.resolve({ ok: true, state: 'running', done: Math.min(polls, 3), total: 12, label: '着色器缓存' });
      }
      if (window.__SCEN === 'cancelable') {
        if (!cancelled) {
          return Promise.resolve({ ok: true, state: 'running', done: 3, total: 12, label: '着色器缓存' });
        }
        return Promise.resolve({ ok: true, state: 'cancelled', done: 4, total: 12, label: '',
                                 result: { items: NORMAL.items.slice(0, 1),
                                           summary: { total_items: 1, total_size: 6291456, total_size_text: '6 MB',
                                                      safe_items: 1, safe_size: 6291456, safe_size_text: '6 MB',
                                                      selectable_items: 1, selectable_size: 6291456,
                                                      selectable_size_text: '6 MB', report_items: 0,
                                                      report_size: 0, report_size_text: '0 B',
                                                      categories: [NORMAL.summary.categories[0]] },
                                           errors: [], notes: ['扫描被取消'], duration_sec: 0.4,
                                           scanned_at: 1700000000 } });
      }
      return Promise.resolve({ ok: true, state: 'done', done: 12, total: 12, label: '',
                               result: RESULT, error: '', code: '', duration_sec: 0.75 });
    },
    scan_cancel: function (p) { push('scan_cancel', p); cancelled = true; return Promise.resolve({ ok: true, state: 'cancelling', cancelled: true }); },
    dry_run: function (p) {
      push('dry_run', p);
      var acts = (p.ids || []).map(function (id) {
        return { item_id: id, path: 'C:\\x\\' + id, status: 'planned', code: '', size: 1024,
                 size_text: '1 KB', error: '会移入回收站', category: 'temp', safety: 'A', mode: 'recycle' };
      });
      return Promise.resolve({ ok: true, dry_run: true, actions: acts, planned_count: acts.length,
                               planned_text: '1 KB', failed_count: 0, refused_count: 0,
                               skipped_count: 0, deleted_count: 0, freed_text: '0 B',
                               total_actions: acts.length, duration_sec: 0.1 });
    },
    execute: function (p) {
      push('execute', p);
      var acts = (p.ids || []).map(function (id) {
        return { item_id: id, path: 'C:\\x\\' + id, status: 'deleted', code: '', size: 1024,
                 size_text: '1 KB', error: '已移入回收站', category: 'temp', safety: 'A',
                 mode: p.direct ? 'direct' : 'recycle' };
      });
      var out = { ok: true, dry_run: false, actions: acts, deleted_count: acts.length,
                  freed_bytes: 1024 * acts.length, freed_text: '1 KB', failed_count: 0,
                  refused_count: 0, skipped_count: 0, planned_count: 0,
                  total_actions: acts.length, duration_sec: 0.2 };
      window.__EXEC_RESOLVE = function () { return out; };
      return new Promise(function (resolve) { window.__EXEC_RESOLVE = function () { resolve(out); }; });
    },
    get_rules: function (p) {
      push('get_rules', p);
      return Promise.resolve([{ kind: '前缀', path: 'C:\\Windows', reason: '系统目录' }]);
    },
    reveal: function (p) { push('reveal', p); return Promise.resolve({ ok: true, path: p.path }); },
    version: function (p) { push('version', p); return Promise.resolve({ app: '2.0', python: '3.13', core: '2.0', webview: '5.0', ui: 'web' }); }
  };
  window.pywebview = { api: window.__api };
})();
"""


# ---------------------------------------------------------------- 环境

def build_site() -> str:
    dst = tempfile.mkdtemp(prefix="jc-r1b-web-")
    for name in ("app.js", "styles.css", "motion.css"):
        shutil.copy2(os.path.join(WEB, name), os.path.join(dst, name))
    html = open(os.path.join(WEB, "index.html"), encoding="utf-8").read()
    html = html.replace('<script src="app.js"></script>',
                        '<script src="stub.js"></script>\n<script src="app.js"></script>')
    assert '<script src="stub.js">' in html
    with open(os.path.join(dst, "harness.html"), "w", encoding="utf-8") as fh:
        fh.write(html)
    with open(os.path.join(dst, "stub.js"), "w", encoding="utf-8") as fh:
        fh.write(STUB)
    return dst


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):  # noqa: D102 —— 测试输出里不要 HTTP 噪声
        pass


class Server:
    def __init__(self, directory: str):
        handler = partial(QuietHandler, directory=directory)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/harness.html"

    def close(self) -> None:
        self.httpd.shutdown()


def edge_path() -> str:
    for path in EDGE_CANDIDATES:
        if path and os.path.isfile(path):
            return path
    return ""


class Chrome:
    def __init__(self, edge: str):
        from websockets.sync.client import connect  # noqa: PLC0415
        self._connect = connect
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        self.port = s.getsockname()[1]
        s.close()
        self.user_dir = tempfile.mkdtemp(prefix="jc-r1b-edge-")
        self.proc = subprocess.Popen([
            edge,
            f"--remote-debugging-port={self.port}",
            f"--user-data-dir={self.user_dir}",
            "--remote-allow-origins=*",
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--window-size=1280,900",
            "about:blank",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.ws = None
        self._id = 0
        self._wait()

    def _wait(self, timeout: float = 30.0) -> None:
        deadline = time.time() + timeout
        url = f"http://127.0.0.1:{self.port}/json/list"
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(url, timeout=1) as r:
                    for t in json.loads(r.read().decode("utf-8")):
                        if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                            self.ws = self._connect(t["webSocketDebuggerUrl"], max_size=32 * 1024 * 1024)
                            return
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.2)
        raise RuntimeError("无头 Edge 没起来")

    def send(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        mid = self._id
        self.ws.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv(timeout=60))
            if msg.get("id") == mid:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    def goto(self, url: str, timeout: float = 30.0) -> None:
        self.send("Page.enable")
        self.send("Runtime.enable")
        self.send("Page.navigate", {"url": url})
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if self.eval("document.readyState") == "complete":
                    return
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.1)
        raise RuntimeError("页面没加载完")

    def eval(self, expr: str):
        r = self.send("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                           "awaitPromise": False, "userGesture": True})
        if r.get("exceptionDetails"):
            raise RuntimeError("JS 异常：" + json.dumps(r["exceptionDetails"], ensure_ascii=False)[:600])
        return r.get("result", {}).get("value")

    def wait_for(self, expr: str, timeout: float = 15.0):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                last = self.eval(expr)
                if last:
                    return last
            except Exception as exc:  # noqa: BLE001
                last = exc
            time.sleep(0.1)
        raise RuntimeError(f"等不到 {expr}（最后 {last!r}）")

    def close(self) -> None:
        try:
            if self.ws:
                self.ws.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.proc.terminate()
            self.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            try:
                self.proc.kill()
            except Exception:  # noqa: BLE001
                pass


READY = ("window.__JC_STATE && (window.__JC_STATE.phase === 'ready' || "
         "window.__JC_STATE.phase === 'empty' || window.__JC_STATE.phase === 'error')")

HELPER = """
window.__sel = function (idx, want) {
  var ticks = Array.prototype.slice.call(document.querySelectorAll('#cards .item .tick[data-act="toggle-item"]'));
  var t = ticks[idx];
  if (!t) return 'no-tick';
  var on = t.getAttribute('aria-pressed') === 'true';
  if (on !== want) t.click();
  return t.getAttribute('aria-pressed');
};
window.__selCount = function () { return Object.keys(window.__JC_STATE.selected).length; };
1
"""


def open_page(chrome, base, scen="normal", open_card=True):
    chrome.goto(f"{base}?scen={scen}")
    chrome.wait_for(READY, 25)
    if open_card:
        chrome.eval("document.querySelector('#cards .card-head').click()")
    chrome.eval(HELPER)


# ---------------------------------------------------------------- 用例

def case_xss(chrome, base):
    print("\n[XSS：所有进 innerHTML 的字段都塞 <img onerror>]")
    open_page(chrome, base, "xss")
    # 展开明细、打开抽屉、专家模式、关于、确认层、结果面板，把每条渲染路径都过一遍
    chrome.eval("var r=document.querySelector('#cards .item[data-act=\"open-detail\"]'); if(r) r.click(); 1")
    chrome.eval("document.getElementById('mode-expert').click()")
    chrome.wait_for("window.__JC_STATE.rules !== null || window.__JC_STATE.rulesError !== null", 10)
    chrome.eval("document.getElementById('about-btn').click()")
    chrome.eval("(document.querySelector('[data-act=\"about-close\"]')||{click:function(){}}).click(); 1")
    chrome.eval("window.__sel(0,true)")
    chrome.eval("document.getElementById('btn-clean').click()")
    chrome.eval("(document.querySelector('[data-act=\"dlg-confirm\"]')||{click:function(){}}).click()")
    chrome.eval("window.__EXEC_RESOLVE && window.__EXEC_RESOLVE()")
    chrome.wait_for("!!document.querySelector('.result-card')", 10)

    hits = chrome.eval("window.__XSS.slice()")
    injected = chrome.eval("document.querySelectorAll('#cards img, #cards script, #hero img, #scanbox img, "
                           "#results img, #expert img, #drawer-root img, #overlay-root img, "
                           "#cards svg[onload], #results svg[onload]').length")
    literal = chrome.eval("(document.body.innerText.match(/<img src=x/g) || []).length")
    print(f"       canary={hits} injected_nodes={injected} literal_text={literal}")
    check("payload 没有在任何位置被当成 HTML 执行", not hits, str(hits))
    check("页面里没有注入出来的 img/script 节点", injected == 0, str(injected))
    check("payload 是当纯文本显示的（说明走了 esc）", literal > 0, str(literal))


def case_confirm(chrome, base):
    print("\n[确认链：空选 / 默认焦点 / 回车 / 双击 / 直删文案]")
    open_page(chrome, base, "normal")
    check("没勾东西时「清理所选」是禁用的", chrome.eval("document.getElementById('btn-clean').disabled") is True)
    chrome.eval("document.getElementById('btn-clean').click()")
    check("禁用状态下点它不会弹确认层", chrome.eval("!!document.querySelector('.sheet[role=dialog]')") is False)

    chrome.eval("window.__sel(0,true)")
    chrome.eval("document.getElementById('btn-clean').click()")
    check("勾了一项后能弹确认层", chrome.eval("!!document.querySelector('.sheet[role=dialog]')") is True)
    focus = chrome.eval("document.activeElement ? document.activeElement.textContent.trim() : '(none)'")
    check("确认层默认焦点在「取消」", focus == "取消", focus)
    chrome.eval("document.activeElement.click()")
    check("焦点在取消上按回车 = 取消，不会执行",
          chrome.eval("!!document.querySelector('.sheet[role=dialog]')") is False
          and chrome.eval("window.__CALLS.filter(x=>x[0]==='execute').length") == 0)
    check("取消后勾选还在（不会白勾一遍）", chrome.eval("window.__selCount()") == 1)

    chrome.eval("var t=document.querySelector('#cards .item .tick[data-act=\"toggle-item\"]');"
                "t.focus(); t.dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true,cancelable:true})); 1")
    check("在勾选框上按回车只切换勾选，不会触发清理",
          chrome.eval("window.__CALLS.filter(x=>x[0]==='execute').length") == 0)

    chrome.eval("window.__sel(0,true)")
    chrome.eval("document.getElementById('direct-toggle').click()")
    chrome.eval("document.getElementById('btn-clean').click()")
    text = chrome.eval("(document.querySelector('.sheet')||{innerText:''}).innerText.replace(/\\s+/g,' ')")
    btn = chrome.eval("(document.querySelector('[data-act=\"dlg-confirm\"]')||{textContent:''}).textContent")
    cls = chrome.eval("(document.querySelector('[data-act=\"dlg-confirm\"]')||{className:''}).className")
    print(f"       sheet={text[:150]!r} btn={btn!r} class={cls!r}")
    check("打开直删后确认层写明「直接删除，不进回收站」", "直接删除，不进回收站" in text, text[:120])
    check("打开直删后确认层写明不可还原", "不可还原" in text, text[:120])
    check("打开直删后确认按钮文案跟着变", btn == "确认直接删除", btn)
    check("打开直删后确认按钮带 danger 样式", "danger" in cls, cls)

    chrome.eval("document.querySelector('[data-act=\"dlg-confirm\"]').click()")
    once = chrome.eval("window.__CALLS.filter(x=>x[0]==='execute').length")
    chrome.eval("var b=document.getElementById('btn-clean'); if(!b.disabled) b.click(); 1")
    twice = chrome.eval("window.__CALLS.filter(x=>x[0]==='execute').length")
    payload = chrome.eval("JSON.stringify((window.__CALLS.find(x=>x[0]==='execute')||[])[1])")
    print(f"       execute calls: {once} → {twice}; payload={payload}")
    check("点确认只发一次 execute（第二次点击不会重复删）", once == 1 and twice == 1, f"{once}/{twice}")
    check("execute 带上 direct=true 与 keep_minutes", '"direct":true' in (payload or ""), payload)
    chrome.eval("window.__EXEC_RESOLVE && window.__EXEC_RESOLVE()")


def case_preview_payload(chrome, base):
    print("\n[预览与执行传参一致]")
    open_page(chrome, base, "normal")
    chrome.eval("window.__sel(0,true)")
    chrome.eval("var i=document.getElementById('keep-minutes'); i.value='0'; i.dispatchEvent(new Event('change')); 1")
    chrome.eval("document.getElementById('direct-toggle').click()")
    keep = chrome.eval("window.__JC_STATE.settings.keepMinutes")
    direct = chrome.eval("window.__JC_STATE.settings.direct")
    check("页面设置读到了（基线）", keep == 0 and direct is True, f"{keep}/{direct}")

    chrome.eval("document.getElementById('btn-preview').click()")
    chrome.wait_for("window.__CALLS.some(x=>x[0]==='dry_run')", 10)
    dry = chrome.eval("JSON.stringify((window.__CALLS.find(x=>x[0]==='dry_run')||[])[1])")
    chrome.eval("document.getElementById('btn-clean').click()")
    chrome.eval("document.querySelector('[data-act=\"dlg-confirm\"]').click()")
    exe = chrome.eval("JSON.stringify((window.__CALLS.find(x=>x[0]==='execute')||[])[1])")
    print(f"       dry_run={dry}")
    print(f"       execute={exe}")
    check("预览把 keep_minutes 一起传下去", '"keep_minutes"' in (dry or ""), dry)
    check("预览把 direct 一起传下去", '"direct"' in (dry or ""), dry)
    check("预览与执行用的是同一份保留窗口",
          json.loads(dry or "{}").get("keep_minutes") == json.loads(exe or "{}").get("keep_minutes"),
          f"{dry} vs {exe}")
    check("预览与执行用的是同一个 direct 值",
          json.loads(dry or "{}").get("direct") == json.loads(exe or "{}").get("direct"),
          f"{dry} vs {exe}")
    chrome.eval("window.__EXEC_RESOLVE && window.__EXEC_RESOLVE()")


def case_preview_effect_api():
    """前端只传 ids 的下游后果：用真 executor 跑一遍，看预览和执行的结论是否一致。"""
    print("\n[预览参数缺失的下游后果（真 executor）]")
    from junkcleaner.core.executor import ExecuteOptions, execute
    from junkcleaner.core.models import JunkItem
    from junkcleaner.core.util import norm_path

    root = tempfile.mkdtemp(prefix="jc-r1b-prev-")
    try:
        path = os.path.join(root, "fresh.bin")
        with open(path, "wb") as fh:
            fh.write(b"x" * 4096)
        item = JunkItem(id="temp:0001", path=path, category="temp", category_label="临时文件",
                        safety="A", kind="file", size=4096, delete_mode="recycle",
                        allowed_roots=[norm_path(root)])
        # 前端现在两边传的是同一份 {keep_minutes: 0, direct: true}（见上一条用例）
        preview = execute([item], options=ExecuteOptions(dry_run=True, keep_recent_seconds=0))
        print(f"       预览: planned={preview.counts()['planned']} skipped={preview.counts()['skipped']} "
              f"codes={[a.code for a in preview.actions]}")
        real = execute([item], options=ExecuteOptions(dry_run=False, allow_direct_delete=True,
                                                     keep_recent_seconds=0))
        print(f"       执行: deleted={real.counts()['deleted']} skipped={real.counts()['skipped']} "
              f"codes={[a.code for a in real.actions]} 文件还在={os.path.exists(path)}")
        check("同一份参数下，预览说会处理的条目执行时确实被处理",
              preview.counts()["planned"] == real.counts()["deleted"] == 1,
              f"预览 planned={preview.counts()['planned']} / 执行 deleted={real.counts()['deleted']}、"
              f"预览给的码={[a.code for a in preview.actions]}")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def case_state_machine(chrome, base):
    print("\n[状态机：扫描中再点扫描 / 取消后继续用]")
    chrome.goto(f"{base}?scen=slow")
    chrome.wait_for("window.__JC_STATE.phase === 'scanning'", 20)
    chrome.eval("window.__CALLS.length = 0")
    chrome.eval("document.getElementById('btn-rescan').click()")
    chrome.eval("var b=document.querySelector('[data-act=\"rescan\"]'); if(b) b.click(); 1")
    time.sleep(0.6)
    starts = chrome.eval("window.__CALLS.filter(x=>x[0]==='scan_start').length")
    check("扫描中点「重新扫描」不会再起一个扫描", starts == 0, str(starts))
    check("扫描中「重新扫描」按钮是禁用的", chrome.eval("document.getElementById('btn-rescan').disabled") is True)
    check("扫描中进度条在跑", chrome.eval("!!document.querySelector('.scanbar')") is True)
    check("扫描中「清理所选」是禁用的", chrome.eval("document.getElementById('btn-clean').disabled") is True)

    chrome.eval("document.getElementById('btn-cancel-scan') && document.getElementById('btn-cancel-scan').click(); 1")
    time.sleep(0.5)
    check("点取消会调 scan_cancel", chrome.eval("window.__CALLS.filter(x=>x[0]==='scan_cancel').length") >= 1)

    # 取消后（后端回 cancelled + 部分结果）界面要能继续用
    chrome.goto(f"{base}?scen=cancelable")
    chrome.wait_for("window.__JC_STATE.phase === 'scanning'", 20)
    chrome.eval("document.querySelector('[data-act=\"cancel-scan\"]').click()")
    chrome.wait_for("window.__JC_STATE.phase === 'ready'", 15)
    notice = chrome.eval("(document.getElementById('scanbox').innerText || '').replace(/\\s+/g,' ')")
    print(f"       scanbox={notice[:120]!r}")
    check("取消后落在 ready（不是卡在扫描中）", chrome.eval("window.__JC_STATE.phase") == "ready")
    check("取消后有「结果不完整」提示", "不完整" in notice, notice[:120])
    chrome.wait_for("!!document.querySelector('#cards .card-head')", 10)
    chrome.eval("document.querySelector('#cards .card-head').click()")
    chrome.wait_for("!!document.querySelector('#cards .item .tick[data-act=\"toggle-item\"]')", 10)
    # 勾一项（单独一次 eval：microtask 在表达式返回后才会跑，别把 click 和断言塞进同一个 IIFE）
    sel = chrome.eval("""
      (function () {
        var t = document.querySelector('#cards .item .tick[data-act="toggle-item"]');
        t.click();
        return { tick: t.getAttribute('aria-pressed'),
                 selected: Object.keys(window.__JC_STATE.selected).length,
                 cleanDisabled: document.getElementById('btn-clean').disabled };
      })()
    """)
    chrome.eval("document.getElementById('btn-clean').click(); 1")
    try:
        chrome.wait_for("!!document.querySelector('.sheet[role=dialog]')", 10)
        dialog = True
    except Exception:  # noqa: BLE001
        dialog = False
    print(f"       取消后：{sel} dialog={dialog}")
    check("取消后还能勾选出可清理的条目", bool(sel) and sel.get("selected") == 1 and not sel.get("cleanDisabled"),
          json.dumps(sel, ensure_ascii=False))
    check("取消后点「清理所选」还能打开确认层", dialog is True, json.dumps(sel, ensure_ascii=False))


def main() -> int:
    global FAILED
    edge = edge_path()
    site = build_site()
    server = Server(site)
    print(f"harness: {server.url}  (edge: {edge or '未找到'})")
    chrome = None
    try:
        case_preview_effect_api()
        if not edge:
            skip("Web 行为用例", "本机没有 Edge")
            return 0
        try:
            import websockets  # noqa: F401,PLC0415
        except Exception:  # noqa: BLE001
            skip("Web 行为用例", "没有 websockets 包")
            return 0
        chrome = Chrome(edge)
        for case in (case_xss, case_confirm, case_preview_payload, case_state_machine):
            try:
                case(chrome, server.url)
            except Exception as exc:  # noqa: BLE001
                FAILED += 1
                print(f"  FAIL {case.__name__} 抛异常：{type(exc).__name__}: {exc}")
            finally:
                try:
                    chrome.close()
                except Exception:  # noqa: BLE001
                    pass
                chrome = Chrome(edge)
    finally:
        if chrome is not None:
            chrome.close()
        server.close()
        shutil.rmtree(site, ignore_errors=True)
    print(f"\n通过 {PASSED} / 失败 {FAILED} / 跳过 {SKIPPED}")
    return 0 if FAILED == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
