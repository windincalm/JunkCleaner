/*!
 * JunkCleaner Web UI · v2（无框架 / 无外部资源 / 无本地 tier 表）
 * ------------------------------------------------------------------
 * 数据来源只有一处：window.pywebview.api（见 web/CONTRACT.md v2）。
 *
 * 硬约定（契约 §0）：
 *   1. execute 只在用户点「确认清理」后调用；
 *   2. 前端不做任何安全判断，能不能删由 executor.precheck 决定；
 *   3. 前端不算 tier、不存规则表、不造分类：tier / tier_label / what / impact /
 *      short 全部直接用后端字段，规则全部来自 get_rules()。
 *
 * 没有 pywebview 时（开发预览）走 dev/mock.json，页面顶部挂横幅，
 * 数据是假的、一个文件都不动。生产路径（pywebview）永远不加载 mock。
 */
(function () {
  'use strict';

  /* ============================ 常量（全是视觉，没有业务判断） ============================ */

  var CHECK = '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M1.7 6.2l2.8 2.9L10.3 3.4" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"/></svg>';

  /* 分类图标与渐变色：纯装饰。分类名/文案/安全等级一律来自后端。 */
  var GRAD = {
    browser: 'linear-gradient(135deg,#F9CE34 0%,#EE2A7B 55%,#8134AF 100%)',
    temp: 'linear-gradient(135deg,#5AC8FA 0%,#007AFF 100%)',
    shader: 'linear-gradient(135deg,#B388FF 0%,#6C4CF1 100%)',
    dumps: 'linear-gradient(135deg,#FF8A8A 0%,#DD2476 100%)',
    logs: 'linear-gradient(135deg,#4FC3F7 0%,#0288D1 100%)',
    devcache: 'linear-gradient(135deg,#4ADE80 0%,#059669 100%)',
    winupdate: 'linear-gradient(135deg,#7CA8FF 0%,#2563EB 100%)',
    windows_old: 'linear-gradient(135deg,#A0AEC0 0%,#4A5568 100%)',
    hiberfil: 'linear-gradient(135deg,#8B93F8 0%,#4338CA 100%)',
    recyclebin: 'linear-gradient(135deg,#FBBF24 0%,#F97316 100%)',
    installers: 'linear-gradient(135deg,#FB7185 0%,#E11D48 100%)',
    bigfiles: 'linear-gradient(135deg,#F472B6 0%,#DB2777 100%)'
  };

  var SHAPE = {
    browser: '<circle cx="12" cy="12" r="8.2"/><path d="M3.9 12h16.2M12 3.8c2.6 2.4 2.6 14 0 16.4M12 3.8c-2.6 2.4-2.6 14 0 16.4"/>',
    temp: '<path d="M7 3.2h10M7 20.8h10M8.4 3.2c0 4.2 3.6 5.2 3.6 8.8s-3.6 4.6-3.6 8.8M15.6 3.2c0 4.2-3.6 5.2-3.6 8.8s3.6 4.6 3.6 8.8"/>',
    shader: '<path d="M12 3.2l8 4.4-8 4.4-8-4.4 8-4.4z"/><path d="M4 12l8 4.4 8-4.4M4 16.4l8 4.4 8-4.4"/>',
    dumps: '<path d="M12 4.2l8.2 15.6H3.8L12 4.2z"/><path d="M12 10v4.1M12 16.9v.9"/>',
    logs: '<rect x="5" y="3.6" width="14" height="16.8" rx="3.2"/><path d="M8.8 8.6h6.4M8.8 12h6.4M8.8 15.4h3.8"/>',
    devcache: '<path d="M9.2 7.2L4.6 12l4.6 4.8M14.8 7.2L19.4 12l-4.6 4.8"/>',
    winupdate: '<circle cx="12" cy="12" r="8.2"/><path d="M12 7.6v6.1m0 0l-2.6-2.6M12 13.7l2.6-2.6M8.4 16.8h7.2"/>',
    windows_old: '<path d="M3.6 9.2a2.2 2.2 0 012.2-2.2h2.9l1.8 2.2h5.9a2.2 2.2 0 012.2 2.2v6.4a2.2 2.2 0 01-2.2 2.2H5.8a2.2 2.2 0 01-2.2-2.2V9.2z"/><path d="M4.4 14.6l4.2-2.4 3 1.5 3.4-2.6 4 2.3"/>',
    hiberfil: '<path d="M20 14.6A8.3 8.3 0 019.4 4a8.5 8.5 0 1010.6 10.6z"/>',
    recyclebin: '<path d="M4.6 7h14.8M9.2 7V4.9h5.6V7M6.6 7l.9 12.1h9l.9-12.1M10.2 10.6v5.8M13.8 10.6v5.8"/>',
    installers: '<path d="M12 3.2l8 3.9v9.8l-8 3.9-8-3.9V7.1l8-3.9z"/><path d="M4 7.1l8 4 8-4M12 11.1v9.7"/>',
    bigfiles: '<rect x="3.6" y="6.4" width="16.8" height="12.4" rx="2.6"/><path d="M3.6 10.4h16.8M8.4 15.2h3.2"/>'
  };

  /* 错误码 → 人话。分支只看 code，绝不匹配中文串（契约 §5）。 */
  var CODE_TEXT = {
    NO_SCAN: '还没有扫描结果，先扫一遍',
    BAD_IDS: '没有选中任何条目',
    UNKNOWN_ID: '有条目已经不在这次扫描结果里了，重新扫一遍',
    SCANNING: '已经在扫描了，等这一次结束',
    CANCELLED: '操作已取消',
    PROTECTED: '命中保护规则，后端跳过了',
    OUT_OF_ROOT: '不在本次授权范围内',
    GONE: '文件已经不在了',
    LOCKED: '文件正被占用，这次跳过',
    COVERED_BY_PARENT: '父项已经一并处理',
    TOO_LONG: '路径超长，当前版本不支持',
    RECYCLE_ERR: '回收站返回错误',
    EXPORT_MISSING: '后端没有 export 方法（版本不匹配）',
    NO_OK: '后端没回 ok，导出可能没落盘',
    IO: '读写出错',
    INTERNAL: '内部错误'
  };

  var MOCK_URL = '../dev/mock.json';

  /* ============================ 工具 ============================ */

  function $(sel, root) { return (root || document).querySelector(sel); }
  function $$(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }

  function esc(s) {
    return String(s === null || s === undefined ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  /* 与 core/util.human_size 同规则：<10 两位小数，<100 一位，其余取整。 */
  function fmtBytes(n) {
    n = Number(n) || 0;
    if (!n) return '0 B';
    var units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'], i = -1, v = Math.abs(n);
    if (v < 1024) return Math.round(n) + ' B';
    while (v >= 1024 && i < units.length - 2) { v /= 1024; i += 1; }
    var d = v < 10 ? 2 : (v < 100 ? 1 : 0);
    var s = v.toFixed(d);
    if (s.indexOf('.') > -1) s = s.replace(/0+$/, '').replace(/\.$/, '');
    return s + ' ' + units[i + 1];
  }

  function pct(part, whole) {
    if (!whole) return 0;
    return Math.max(0, Math.min(100, (part / whole) * 100));
  }

  function iconSvg(id) {
    return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" ' +
      'stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">' +
      (SHAPE[id] || SHAPE.temp) + '</svg>';
  }

  function gradOf(id) { return GRAD[id] || GRAD.temp; }

  function baseName(p) {
    var parts = String(p || '').split(/[\\/]/);
    return parts[parts.length - 1] || String(p || '');
  }

  function parentName(p) {
    var parts = String(p || '').split(/[\\/]/).filter(Boolean);
    return parts.length > 1 ? parts[parts.length - 2] : '';
  }

  function normPath(p) { return String(p || '').toLowerCase().replace(/[\\/]+$/, ''); }

  function fmtTime(sec) {
    var t = Number(sec) || 0;
    if (!t) return '未知';
    var d = new Date(t * 1000);
    var p2 = function (n) { return n < 10 ? '0' + n : String(n); };
    return d.getFullYear() + '-' + p2(d.getMonth() + 1) + '-' + p2(d.getDate()) + ' ' +
      p2(d.getHours()) + ':' + p2(d.getMinutes());
  }

  function debounce(fn, ms) {
    var t = 0;
    return function () {
      var args = arguments, self = this;
      clearTimeout(t);
      t = setTimeout(function () { fn.apply(self, args); }, ms);
    };
  }

  function codeText(res, fallback) {
    var code = res && res.code ? String(res.code) : '';
    return CODE_TEXT[code] || (res && res.error) || fallback || '未知错误';
  }

  /* ============================ 状态 ============================ */

  var state = {
    phase: 'boot',            // boot | scanning | ready | empty | error
    mode: 'simple',           // simple | expert
    source: 'none',           // none | live | mock
    items: [],
    byId: {},
    byPath: {},
    cats: [],                 // summary.categories，直接来自后端
    summary: null,            // 直接来自后端；live 路径绝不由前端生成
    errors: [],
    notes: [],
    duration: 0,
    scannedAt: 0,
    selected: {},
    openCats: {},
    openItems: {},
    limit: {},
    filter: '',
    settings: { keepMinutes: 15, direct: false },
    progress: { done: 0, total: 0, label: '', state: '' },
    scanId: '',
    scanError: null,
    partial: false,
    busy: false,
    stale: false,
    rules: null,
    rulesError: null,
    rulesBusy: false,
    version: null,
    versionError: null,
    lastResult: null,
    detailId: '',
    confirmOpen: false,
    confirmBusy: false,
    confirmPayload: null,
    dryRun: null,
    aboutOpen: false,
    cardsReady: false,
    toastTimer: 0
  };

  window.__JC_STATE = state;   // 自检/截图用，只读

  /* ============================ 桥接 ============================ */

  function api() {
    return (window.pywebview && window.pywebview.api) ? window.pywebview.api : null;
  }

  function hasApi() { return !!api(); }

  /* 所有 API 调用的唯一入口：同步抛错和 Promise 拒绝都收成一个 Error。 */
  function callApi(name, payload) {
    var a = api();
    if (!a) return Promise.reject(new Error('pywebview 桥接未就绪'));
    try {
      var out = a[name](payload);
      return Promise.resolve(out).catch(function (err) {
        throw new Error((err && err.message) || String(err));
      });
    } catch (err) {
      return Promise.reject(new Error((err && err.message) || String(err)));
    }
  }

  /* ============================ 错误条 / 轻提示 / 自检埋点 ============================ */

  var jsErrors = [];

  function logErr(msg) {
    jsErrors.push(msg);
    var el = document.getElementById('js-error-log');
    if (el) {
      el.hidden = false;
      el.dataset.count = String(jsErrors.length);
      el.textContent = jsErrors.join(' | ');
    }
    console.log('[JunkCleaner][error] ' + msg);
  }

  function showErrorBar(msg) {
    var bar = document.getElementById('api-error');
    if (!bar) {
      bar = document.createElement('div');
      bar.id = 'api-error';
      bar.className = 'api-error';
      bar.setAttribute('role', 'alert');
      bar.innerHTML = '<span class="api-error-text"></span>' +
        '<button type="button" class="api-error-x" aria-label="关闭">×</button>';
      document.body.appendChild(bar);
      bar.addEventListener('click', function (ev) {
        if (ev.target && ev.target.closest && ev.target.closest('.api-error-x')) hideErrorBar();
      });
    }
    bar.querySelector('.api-error-text').textContent = String(msg || '未知错误');
    bar.classList.add('on');
    logErr(msg);
  }

  function hideErrorBar() {
    var bar = document.getElementById('api-error');
    if (bar) bar.classList.remove('on');
  }

  function toast(msg) {
    var el = $('#toast');
    if (!el) return;
    el.textContent = String(msg);
    el.classList.add('on');
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(function () { el.classList.remove('on'); }, 2800);
  }

  window.addEventListener('error', function (e) {
    logErr((e.message || 'error') + ' @' + (e.filename || '') + ':' + (e.lineno || 0));
  });
  window.addEventListener('unhandledrejection', function (e) {
    var r = e.reason;
    logErr('unhandledrejection: ' + ((r && r.message) || String(r)));
  });

  /* ============================ 扫描 ============================ */

  var pollTimer = 0;
  var mockTimer = 0;

  function stopTimers() {
    if (pollTimer) { clearTimeout(pollTimer); pollTimer = 0; }
    if (mockTimer) { clearTimeout(mockTimer); mockTimer = 0; }
  }

  function startScan() {
    stopTimers();
    hideErrorBar();
    state.phase = 'scanning';
    state.selected = {};
    state.openCats = {};
    state.openItems = {};
    state.limit = {};
    state.filter = '';
    state.partial = false;
    state.stale = false;
    state.lastResult = null;
    state.scanError = null;
    state.progress = { done: 0, total: 0, label: '', state: 'running' };
    state.items = [];
    state.byId = {};
    state.byPath = {};
    state.cats = [];
    state.summary = null;
    state.errors = [];
    state.notes = [];
    var input = $('#filter');
    if (input) input.value = '';
    if (state.source === 'mock') { mockScan(); return; }
    renderAll();
    liveScan();
  }

  function liveScan() {
    callApi('scan_start', { include_large: false }).then(function (res) {
      if (!res || res.ok === false) { scanFailed(res); return; }
      state.scanId = String(res.scan_id || '');
      pollTimer = setTimeout(pollOnce, 250);
    }).catch(function (err) {
      scanFailed({ code: 'INTERNAL', error: (err && err.message) || String(err) });
    });
  }

  function pollOnce() {
    pollTimer = 0;
    if (state.phase !== 'scanning') return;
    callApi('scan_status', { scan_id: state.scanId }).then(function (st) {
      if (!st || st.ok === false) { scanFailed(st); return; }
      var phase = String(st.state || st.status || 'running');
      state.progress = {
        done: Number(st.done) || 0,
        total: Number(st.total) || 0,
        label: String(st.label || ''),
        state: phase
      };
      renderScanBox();
      renderScanNote();
      if (phase === 'running') { pollTimer = setTimeout(pollOnce, 250); return; }
      if (phase === 'done') { applyScanResult(st.result, { cancelled: false }); return; }
      if (phase === 'cancelled') { applyScanResult(st.result, { cancelled: true }); return; }
      scanFailed({ code: st.code || 'INTERNAL', error: st.error || '扫描出错' });
    }).catch(function (err) {
      scanFailed({ code: 'INTERNAL', error: (err && err.message) || String(err) });
    });
  }

  function cancelScan() {
    if (state.phase !== 'scanning') return;
    if (state.source === 'mock') { mockFinish(true); return; }
    callApi('scan_cancel', { scan_id: state.scanId }).then(function (res) {
      if (res && res.ok === false) {
        showErrorBar('取消失败（' + esc(res.code || 'INTERNAL') + '）：' + codeText(res, ''));
      }
      /* 不在这里改相位：等 scan_status 回来报 cancelled，那条路径带部分结果。 */
    }).catch(function (err) {
      showErrorBar('取消失败：' + ((err && err.message) || String(err)));
    });
  }

  /* 把 ScanResult 灌进 state。live 路径的 summary 必须由后端给，前端不算。 */
  function applyScanResult(data, opts) {
    opts = opts || {};
    if (!data || !Array.isArray(data.items)) {
      scanFailed({ code: (data && data.code) || 'INTERNAL', error: '扫描结果里没有 items' });
      return;
    }
    var summary = data.summary || null;
    if (!summary) {
      if (state.source === 'mock') {
        summary = mockComputeSummary(data.items, data.categories || []);
      } else {
        scanFailed({ code: 'INTERNAL', error: '后端没有返回 summary（前端不许自己算）' });
        return;
      }
    }
    state.items = data.items.map(normalizeItem);
    state.byId = {};
    state.byPath = {};
    state.items.forEach(function (it) {
      state.byId[it.id] = it;
      if (it.path) state.byPath[normPath(it.path)] = it;
    });
    state.summary = summary;
    state.cats = Array.isArray(summary.categories) ? summary.categories : [];
    state.errors = Array.isArray(data.errors) ? data.errors : [];
    state.notes = Array.isArray(data.notes) ? data.notes : [];
    state.duration = Number(data.duration_sec) || 0;
    state.scannedAt = Number(data.scanned_at) || 0;
    state.partial = !!opts.cancelled;
    state.scanError = null;
    state.progress.state = opts.cancelled ? 'cancelled' : 'done';
    state.phase = state.items.length ? 'ready' : 'empty';
    renderAll();
    markCardsRendered();
    if (opts.cancelled) toast('扫描已取消，下面是已经扫到的部分');
  }

  /* 字段归一：只补类型，不补判断。tier / tier_label / what / impact / short 原样留着。 */
  function normalizeItem(it) {
    var out = {};
    for (var k in it) { if (Object.prototype.hasOwnProperty.call(it, k)) out[k] = it[k]; }
    out.id = String(it.id || '');
    out.category = String(it.category || '');
    out.category_label = String(it.category_label || '');
    out.name = String(it.name || baseName(it.path));
    out.path = String(it.path || '');
    out.size = Number(it.size) || 0;
    out.size_text = String(it.size_text || fmtBytes(out.size));
    out.safety = String(it.safety || '');
    out.tier = String(it.tier || '');
    out.tier_label = String(it.tier_label || '');
    out.what = String(it.what || '');
    out.impact = String(it.impact || '');
    out.short = String(it.short || '');
    out.selectable = !!it.selectable;
    out.protected = !!it.protected;
    out.protect_reason = String(it.protect_reason || '');
    out.protect_code = String(it.protect_code || '');
    out.locked = !!it.locked;
    out.note = String(it.note || '');
    out.delete_mode = String(it.delete_mode || '');
    out.mode_label = String(it.mode_label || it.delete_mode || '');
    out.files = Number(it.files) || 0;
    out.kind = String(it.kind || 'dir');
    out.truncated = !!it.truncated;
    out.mtime = Number(it.mtime) || 0;
    out.parent = String(it.parent || '');
    return out;
  }

  function scanFailed(res) {
    stopTimers();
    state.phase = 'error';
    state.scanError = { code: (res && res.code) || 'INTERNAL', error: (res && res.error) || '' };
    renderAll();
    showErrorBar('扫描失败（' + state.scanError.code + '）：' + codeText(res, '扫描失败'));
  }

  /* ============================ 离线预览（mock） ============================ */

  /* 只有「没有 pywebview」+ 「file: / 本机 http / ?mock=1」才会走到这里。
     生产路径（pywebview）永远不加载 mock。 */
  function offlineAllowed() {
    var host = String(location.hostname || '');
    var params = new URLSearchParams(location.search);
    if (params.has('mock')) return true;
    if (location.protocol === 'file:') return true;
    return host === '127.0.0.1' || host === 'localhost' || host === '[::1]';
  }

  function loadMock() {
    return fetch(MOCK_URL, { cache: 'no-store' }).then(function (res) {
      if (!res.ok) throw new Error('HTTP ' + res.status);
      return res.json();
    }).then(function (raw) {
      if (!raw || !Array.isArray(raw.items)) throw new Error('mock 里没有 items');
      return raw;
    });
  }

  function startOfflinePreview() {
    if (!offlineAllowed()) {
      scanFailed({
        code: 'NO_BRIDGE',
        error: '这个页面要用 pywebview 启动才有后端；浏览器直开只用于离线预览'
      });
      return;
    }
    state.source = 'mock';
    var banner = $('#offline-banner');
    if (banner) banner.hidden = false;
    document.body.dataset.mock = '1';
    renderFoot();
    loadMock().then(function (raw) {
      state.mockRaw = raw;
      loadVersion();
      var labels = (raw.offline && raw.offline.scan_labels) || [];
      if (!labels.length) labels = (raw.summary && raw.summary.categories || []).map(function (c) { return c.label; });
      state.mockLabels = labels;
      state.mockDone = 0;
      startScan();
    }).catch(function (err) {
      scanFailed({ code: 'MOCK_MISSING', error: '读取 ' + MOCK_URL + ' 失败：' + ((err && err.message) || String(err)) });
    });
  }

  /* 离线扫描进度：按分类走一遍，好让「进度 + 取消」这两个元素在预览里也能验。 */
  function mockScan() {
    state.progress = { done: 0, total: state.mockLabels.length, label: '', state: 'running' };
    renderAll();
    var tick = function () {
      if (state.phase !== 'scanning') return;
      state.mockDone += 1;
      state.progress = {
        done: state.mockDone,
        total: state.mockLabels.length,
        label: state.mockLabels[Math.min(state.mockDone, state.mockLabels.length - 1)] || '',
        state: 'running'
      };
      renderScanBox();
      renderScanNote();
      if (state.mockDone >= state.mockLabels.length) { mockFinish(false); return; }
      mockTimer = setTimeout(tick, 140);
    };
    mockTimer = setTimeout(tick, 140);
  }

  function mockFinish(cancelled) {
    stopTimers();
    var raw = state.mockRaw || { items: [], summary: null };
    if (!cancelled) {
      applyScanResult(raw, { cancelled: false });
      runDemo();
      return;
    }
    var doneLabels = state.mockLabels.slice(0, Math.max(1, state.mockDone));
    var cats = (raw.summary && raw.summary.categories) || [];
    var keep = {};
    doneLabels.forEach(function (label) {
      cats.forEach(function (c) { if (c.label === label) keep[c.id] = true; });
    });
    var items = raw.items.filter(function (i) { return keep[i.category]; });
    applyScanResult({
      items: items,
      summary: mockComputeSummary(items, cats),
      errors: [],
      notes: ['扫描被取消，结果不完整（已扫到 ' + doneLabels.length + '/' + state.mockLabels.length + ' 个分类）'],
      duration_sec: 0.9
    }, { cancelled: true });
  }

  /* ⚠️ 仅离线预览用：mock 没有后端算 summary，这里替它算一份。
     live 路径绝不调用——那边 summary 一律来自后端。 */
  function mockComputeSummary(items, catMeta) {
    var rows = catMeta.map(function (c) {
      var owned = items.filter(function (i) { return i.category === c.id; });
      var pick = owned.filter(function (i) { return i.selectable; });
      var size = owned.reduce(function (s, i) { return s + i.size; }, 0);
      return {
        id: c.id, label: c.label, count: owned.length, size: size, size_text: fmtBytes(size),
        tier: c.tier, tier_label: c.tier_label, what: c.what, impact: c.impact, short: c.short,
        selectable_count: pick.length,
        selectable_size: pick.reduce(function (s, i) { return s + i.size; }, 0),
        report_count: owned.filter(function (i) { return i.tier === 'report'; }).length
      };
    }).filter(function (c) { return c.count > 0; });
    var total = items.reduce(function (s, i) { return s + i.size; }, 0);
    var safe = items.filter(function (i) { return i.tier === 'safe'; });
    var safeSize = safe.reduce(function (s, i) { return s + i.size; }, 0);
    var pickAll = items.filter(function (i) { return i.selectable; });
    var pickSize = pickAll.reduce(function (s, i) { return s + i.size; }, 0);
    var report = items.filter(function (i) { return i.tier === 'report'; });
    var reportSize = report.reduce(function (s, i) { return s + i.size; }, 0);
    return {
      total_items: items.length, total_size: total, total_size_text: fmtBytes(total),
      safe_items: safe.length, safe_size: safeSize, safe_size_text: fmtBytes(safeSize),
      selectable_items: pickAll.length, selectable_size: pickSize, selectable_size_text: fmtBytes(pickSize),
      report_items: report.length, report_size: reportSize, report_size_text: fmtBytes(reportSize),
      categories: rows
    };
  }

  /* ============================ 选择 ============================ */

  function catAllItems(catId) {
    return state.items.filter(function (i) { return i.category === catId; })
      .sort(function (a, b) { return b.size - a.size; });
  }

  function matches(it) {
    if (!state.filter) return true;
    var q = state.filter.toLowerCase();
    return [it.name, it.path, it.category_label, it.what, it.impact, it.short, it.note,
      it.protect_reason, it.mode_label].join(' ').toLowerCase().indexOf(q) > -1;
  }

  function catItems(catId) {
    return catAllItems(catId).filter(matches);
  }

  function catPickable(catId) {
    return catAllItems(catId).filter(function (i) { return i.selectable; });
  }

  function isRoot(it) {
    if (!it.parent) return true;
    return !state.byPath[normPath(it.parent)];
  }

  function childrenOf(it) {
    if (!it.path) return [];
    var key = normPath(it.path);
    return catAllItems(it.category).filter(function (c) { return c.parent && normPath(c.parent) === key; });
  }

  function selectedItems() {
    return state.items.filter(function (i) { return state.selected[i.id]; });
  }

  function selectedCount() { return selectedItems().length; }

  function selectedBytes() {
    return selectedItems().reduce(function (s, i) { return s + i.size; }, 0);
  }

  function selectableIdle() {
    return state.phase !== 'scanning' && !state.busy && !state.confirmBusy;
  }

  function setSelected(id, on) {
    if (on) state.selected[id] = true;
    else delete state.selected[id];
  }

  /* T1：勾选只补受影响的那张卡 + 底栏，绝不重写 #cards。 */
  function toggleItem(id) {
    var it = state.byId[id];
    if (!it || !it.selectable || !selectableIdle()) return;
    setSelected(id, !state.selected[id]);
    paintSelection(it.category);
    if (state.detailId === id) renderDrawer();
  }

  function toggleCat(catId) {
    if (!selectableIdle()) return;
    var pick = catPickable(catId);
    if (!pick.length) return;
    var all = pick.every(function (i) { return state.selected[i.id]; });
    pick.forEach(function (i) { setSelected(i.id, !all); });
    paintSelection(catId);
  }

  function selectSafeAll() {
    if (!selectableIdle()) return;
    var n = 0;
    state.items.forEach(function (i) {
      if (i.tier === 'safe' && i.selectable && !state.selected[i.id]) { state.selected[i.id] = true; n += 1; }
    });
    paintSelection();
    toast(n ? ('勾上 ' + n + ' 项零风险内容，还没删') : '零风险项已经全勾上了');
  }

  function clearSelection() {
    state.selected = {};
    paintSelection();
  }

  /* 只更新：受影响卡片里的圆点、卡内已选计数、底栏。 */
  function paintSelection(onlyCat) {
    var cards = $$('#cards .card');
    cards.forEach(function (card) {
      var catId = card.getAttribute('data-cat');
      if (onlyCat && catId !== onlyCat) return;
      var pick = catPickable(catId);
      var sel = pick.filter(function (i) { return state.selected[i.id]; }).length;
      var head = card.querySelector('.card-head .tick');
      if (head) setTick(head, sel === pick.length && pick.length > 0, sel > 0 && sel < pick.length, pick.length === 0);
      $$('.item[data-id]', card).forEach(function (row) {
        var id = row.getAttribute('data-id');
        var tick = row.querySelector('.tick');
        if (tick) setTick(tick, !!state.selected[id], false, false);
        row.classList.toggle('is-sel', !!state.selected[id]);
      });
      var meta = card.querySelector('.cat-sel');
      if (meta) meta.textContent = sel ? ('已选 ' + sel + ' 项') : '';
    });
    renderDock();
  }

  function setTick(el, on, part, off) {
    if (!el) return;
    el.classList.toggle('on', !!on);
    el.classList.toggle('part', !!part);
    el.classList.toggle('off', !!off);
    if (el.hasAttribute('aria-pressed')) el.setAttribute('aria-pressed', on ? 'true' : 'false');
    if (off) el.setAttribute('aria-disabled', 'true');
    else el.removeAttribute('aria-disabled');
  }

  /* ============================ 渲染：概览 ============================ */

  function renderHero() {
    var el = $('#hero');
    if (!el) return;
    if (state.phase === 'boot' || state.phase === 'scanning') { el.innerHTML = skeletonHero(); return; }
    if (state.phase === 'error') {
      var e = state.scanError || { code: 'INTERNAL', error: '' };
      el.innerHTML = '<div class="error-box">' +
        '<b>扫描失败</b>' +
        '<p><code class="code">' + esc(e.code) + '</code> ' + esc(codeText(e, e.error || '扫描失败')) + '</p>' +
        '<button type="button" class="btn ghost" data-act="rescan">重试</button>' +
        '</div>';
      return;
    }
    var s = state.summary || {};
    var total = Number(s.total_size) || 0;
    var safe = Number(s.safe_size) || 0;
    var selectable = Number(s.selectable_size) || 0;
    var reportSize = Number(s.report_size) || 0;
    var share = pct(safe, total);
    var visual = total > 0
      ? '<div class="bar" role="img" aria-label="零风险占 ' + share.toFixed(1) + '%">' +
          '<span class="bar-seg bar-safe" style="width:' + share.toFixed(2) + '%"></span></div>' +
        '<ul class="legend">' +
          '<li><i class="dot dot-safe"></i>零风险 <b>' + esc(s.safe_size_text || fmtBytes(safe)) + '</b></li>' +
          '<li><i class="dot dot-report"></i>仅报告 <b>' + esc(s.report_size_text || fmtBytes(reportSize)) + '</b></li>' +
          '<li class="legend-total">共扫到 <b>' + esc(s.total_size_text || fmtBytes(total)) + '</b></li>' +
        '</ul>' +
        '<p class="hero-line">共扫到 <b>' + esc(s.total_size_text || fmtBytes(total)) + '</b>' +
          ' · 其中可清理 <b>' + esc(s.selectable_size_text || fmtBytes(selectable)) + '</b></p>'
      : '<p class="hero-line">这次什么都没扫到。</p>';

    el.innerHTML =
      '<div class="hero-eyebrow"><span class="dot dot-green"></span>可以清理</div>' +
      '<div class="hero-num"><strong class="big" id="hero-big">' + esc(s.safe_size_text || fmtBytes(safe)) + '</strong>' +
        '<span class="hero-count">' + esc(String(Number(s.safe_items) || 0)) + ' 项</span></div>' +
      '<p class="hero-sub">只算零风险项，删了不影响任何软件；会重新生成和需要你判断的都在下面等你自己勾。</p>' +
      visual +
      (state.stale ? '<p class="stale-chip">数字还是上次扫描的，<button type="button" class="linkbtn" data-act="rescan">重新扫描</button>刷新</p>' : '');
  }

  function skeletonHero() {
    return '<div class="hero-scan">' +
      '<div class="skel skel-eyebrow"></div>' +
      '<div class="skel skel-big"></div>' +
      '<div class="skel skel-bar"></div>' +
      '<div class="skel-lines"><span class="skel skel-line w30"></span><span class="skel skel-line w20"></span></div>' +
      '</div>';
  }

  /* ============================ 渲染：扫描进度 / 取消 / 取消提示 ============================ */

  function renderScanBox() {
    var el = $('#scanbox');
    if (!el) return;

    if (state.phase === 'scanning') {
      var p = state.progress;
      if (!el.querySelector('.scanbar')) {
        el.innerHTML = '<div class="scanbar" role="status">' +
          '<div class="scanbar-top">' +
            '<span class="spinner" aria-hidden="true"></span>' +
            '<span class="scanbar-label">正在扫描 · <b id="prog-count">0/0</b>' +
              ' · <span id="prog-cat">准备中</span></span>' +
            '<button type="button" class="btn ghost sm" data-act="cancel-scan" id="btn-cancel-scan">取消</button>' +
          '</div>' +
          '<div class="scanbar-track"><span class="scanbar-fill" id="prog-fill" style="width:0%"></span></div>' +
          '<p class="scanbar-note">只读扫描，不会动任何文件。</p>' +
        '</div>';
      }
      var count = $('#prog-count'), cat = $('#prog-cat'), fill = $('#prog-fill');
      if (count) count.textContent = p.done + '/' + (p.total || '?');
      if (cat) cat.textContent = p.label || '准备中';
      if (fill) fill.style.width = (p.total ? pct(p.done, p.total) : 0).toFixed(1) + '%';
      return;
    }

    var out = '';
    if (state.partial) {
      out += '<div class="notice notice-warn"><b>扫描已取消，结果不完整</b>' +
        '<span>下面是取消前已经扫到的部分。想拿全量结果就重新扫一次。</span>' +
        '<button type="button" class="btn ghost sm" data-act="rescan">重新扫描</button></div>';
    }
    (state.errors || []).forEach(function (e) {
      out += '<p class="scan-warn"><span class="warn-ico" aria-hidden="true">!</span>' +
        '<span>' + esc(e.label || e.probe || '某处') + '：' + esc(e.error || '') + '</span></p>';
    });
    (state.notes || []).forEach(function (n) {
      out += '<p class="scan-note-line">' + esc(n) + '</p>';
    });
    el.innerHTML = out;
  }

  function renderScanNote() {
    var el = $('#scan-note');
    if (!el) return;
    if (state.phase === 'scanning') {
      el.textContent = '扫描中 · ' + state.progress.done + '/' + (state.progress.total || '?') +
        (state.progress.label ? ' · ' + state.progress.label : '');
      return;
    }
    if (state.phase === 'error') { el.textContent = '扫描失败'; return; }
    if (state.source === 'mock') { el.textContent = '离线预览 · 假数据'; return; }
    var secs = state.duration ? (String(Math.round(state.duration * 10) / 10) + ' 秒') : '';
    el.textContent = (state.partial ? '扫描已取消 · ' : '扫描完成 · ') +
      (state.summary ? state.summary.total_items + ' 项' : '') + (secs ? ' · ' + secs : '');
  }

  /* ============================ 渲染：工具条 / 配置 ============================ */

  function renderToolbar() {
    var simple = $('#mode-simple'), expert = $('#mode-expert');
    if (simple) simple.setAttribute('aria-pressed', state.mode === 'simple' ? 'true' : 'false');
    if (expert) expert.setAttribute('aria-pressed', state.mode === 'expert' ? 'true' : 'false');
    var pickSafe = state.items.filter(function (i) { return i.tier === 'safe' && i.selectable; }).length;
    var a = $('#btn-safe-all');
    if (a) a.disabled = !pickSafe || !selectableIdle();
    var c = $('#btn-clear');
    if (c) c.disabled = !selectedCount() || !selectableIdle();
    var x = $('#btn-export');
    if (x) x.disabled = !state.items.length;
    var r = $('#btn-rescan');
    if (r) r.disabled = state.phase === 'scanning' || state.busy;
    var f = $('#filter-clear');
    if (f) f.hidden = !state.filter;
  }

  function renderConfig() {
    var input = $('#keep-minutes');
    if (input && document.activeElement !== input) input.value = String(state.settings.keepMinutes);
    var toggle = $('#direct-toggle');
    if (toggle) {
      toggle.setAttribute('aria-checked', state.settings.direct ? 'true' : 'false');
      toggle.classList.toggle('on', state.settings.direct);
    }
    var hint = $('#direct-hint');
    if (hint) {
      hint.classList.toggle('danger', state.settings.direct);
      hint.textContent = state.settings.direct
        ? '打开状态：直接删除只对 A 级零风险项生效，不进回收站，删了不可还原。'
        : '关着的时候一律进回收站，能还原；打开后只对 A 级零风险项生效。';
    }
  }

  /* ============================ 渲染：专家模式规则 ============================ */

  function renderExpert() {
    var el = $('#expert');
    if (!el) return;
    if (state.mode !== 'expert') { el.innerHTML = ''; return; }

    if (state.rulesError) {
      var e = state.rulesError;
      el.innerHTML = '<section class="expert-panel expert-error">' +
        '<div class="expert-head"><b>规则读取失败</b>' +
          '<span class="expert-sub">get_rules 没拿到数据</span></div>' +
        '<p class="rules-error"><code class="code">' + esc(e.code || 'INTERNAL') + '</code> ' +
          esc(codeText(e, '规则读取失败')) + '</p>' +
        '<button type="button" class="btn ghost sm" data-act="rules-retry">重新读取</button>' +
        '</section>';
      return;
    }

    if (!state.rules) {
      el.innerHTML = '<section class="expert-panel">' +
        '<div class="expert-head"><b>保护规则</b><span class="expert-sub">正在读取 get_rules…</span></div>' +
        '<ul class="rules rules-skel"><li class="skel skel-line w60"></li><li class="skel skel-line w40"></li>' +
        '<li class="skel skel-line w60"></li></ul></section>';
      return;
    }

    var limit = state.rulesLimit || 8;
    var shown = state.rules.slice(0, limit);
    var rows = shown.map(function (r) {
      return '<li><code>' + esc(r.kind || '') + '</code>' +
        '<span class="rule-path">' + esc(r.path || '') + '</span>' +
        '<em>' + esc(r.reason || '') + '</em></li>';
    }).join('');
    var more = state.rules.length > limit
      ? '<button type="button" class="more" data-act="rules-more">展开全部 ' + state.rules.length + ' 条</button>'
      : '';

    el.innerHTML = '<section class="expert-panel">' +
      '<div class="expert-head">' +
        '<span class="shield" aria-hidden="true">' +
          '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">' +
          '<path d="M12 3.4l7 2.6v5.2c0 4.4-3 7.4-7 9-4-1.6-7-4.6-7-9V6l7-2.6z"/><path d="M9.2 12.1l2 2 3.6-3.8"/></svg>' +
        '</span>' +
        '<b>保护规则</b>' +
        '<span class="expert-sub">' +
          (state.rulesSource === 'mock'
            ? '离线快照 · ' + state.rules.length + ' 条（导出自 core/whitelist.py）'
            : 'get_rules 返回 ' + state.rules.length + ' 条，命中就直接跳过，专家模式也不越过') +
        '</span>' +
      '</div>' +
      '<ul class="rules">' + rows + '</ul>' + more +
      '</section>';
  }

  function ensureRules() {
    if (state.rules || state.rulesBusy) return;
    if (state.source === 'mock') {
      /* 离线预览：规则是 mock 里的真规则快照（导出自 core/whitelist.py），
         不是前端写死的表；live 路径只认 get_rules()。 */
      var snap = (state.mockRaw && state.mockRaw.offline && state.mockRaw.offline.rules) || null;
      if (Array.isArray(snap) && snap.length) {
        state.rules = snap;
        state.rulesSource = 'mock';
        state.rulesError = null;
      } else {
        state.rulesError = { code: 'MOCK_MISSING', error: 'dev/mock.json 里没有规则快照' };
      }
      renderExpert();
      return;
    }
    if (!hasApi()) {
      state.rulesError = { code: 'NO_BRIDGE', error: '没有后端，拿不到 get_rules' };
      renderExpert();
      return;
    }
    state.rulesBusy = true;
    state.rulesError = null;
    renderExpert();
    callApi('get_rules', {}).then(function (res) {
      state.rulesBusy = false;
      if (Array.isArray(res)) { state.rules = res; state.rulesSource = 'live'; state.rulesError = null; }
      else if (res && res.ok === false) { state.rulesError = { code: res.code || 'INTERNAL', error: res.error || '' }; }
      else { state.rulesError = { code: 'INTERNAL', error: 'get_rules 返回的形状不是规则数组' }; }
      renderExpert();
    }).catch(function (err) {
      state.rulesBusy = false;
      state.rulesError = { code: 'INTERNAL', error: (err && err.message) || String(err) };
      renderExpert();
    });
  }

  /* ============================ 渲染：列表 ============================ */

  function visibleCats() {
    var cats = state.cats.slice();
    if (state.mode === 'simple') {
      cats = cats.filter(function (c) { return c.tier === 'safe' || c.tier === 'rebuild'; });
    }
    return cats.filter(function (c) { return catItems(c.id).length > 0; });
  }

  function skeletonList() {
    var out = '';
    for (var i = 0; i < 4; i++) {
      out += '<div class="skel-card"><span class="skel skel-icon"></span><div class="skel-col">' +
        '<span class="skel skel-line w60"></span><span class="skel skel-line w40"></span></div>' +
        '<span class="skel skel-size"></span></div>';
    }
    return out;
  }

  function emptyHtml() {
    return '<div class="empty">' +
      '<div class="empty-glyph" aria-hidden="true">' +
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">' +
        '<path d="M12 3.6l1.9 4.9 4.9 1.9-4.9 1.9L12 17.2l-1.9-4.9L5.2 10.4l4.9-1.9L12 3.6z"/>' +
        '<path d="M18.4 15.4l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8.8-2z"/></svg>' +
      '</div>' +
      '<h2>很干净</h2>' +
      '<p>没扫到可以清理的东西。你的机器状态不错，过阵子再来看看。</p>' +
      '<button type="button" class="btn ghost" data-act="rescan">重新扫描</button>' +
      '</div>';
  }

  function modeEmptyHtml() {
    return '<div class="empty">' +
      '<div class="empty-glyph" aria-hidden="true">' +
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">' +
        '<path d="M12 3.6l1.9 4.9 4.9 1.9-4.9 1.9L12 17.2l-1.9-4.9L5.2 10.4l4.9-1.9L12 3.6z"/></svg>' +
      '</div>' +
      '<h2>这个模式里没有东西</h2>' +
      '<p>谨慎项和仅报告的条目还在，专家模式能看到它们，删不删你说了算。</p>' +
      '<button type="button" class="btn ghost" data-act="mode" data-mode="expert">切到专家模式</button>' +
      '</div>';
  }

  function renderList() {
    var head = $('#list-head'), sub = $('#list-sub'), cards = $('#cards');
    if (!head || !cards) return;

    if (state.phase === 'boot' || state.phase === 'scanning') {
      sub.textContent = state.phase === 'boot' ? '准备中…' : '扫描中…';
      cards.innerHTML = skeletonList();
      return;
    }
    if (state.phase === 'error') {
      sub.textContent = '扫描失败';
      cards.innerHTML = '';
      return;
    }
    if (state.phase === 'empty' || !state.items.length) {
      sub.textContent = '';
      cards.innerHTML = emptyHtml();
      return;
    }
    var cats = visibleCats();
    if (!cats.length) {
      sub.textContent = state.filter ? '没有匹配「' + state.filter + '」的内容' : '';
      cards.innerHTML = state.filter ? '<p class="detail-empty">换个关键词试试，或者清空过滤。</p>' : modeEmptyHtml();
      return;
    }
    var count = state.filter
      ? state.items.filter(matches).length
      : state.items.length;
    sub.textContent = cats.length + ' 个分类 · ' +
      (state.filter ? '过滤后 ' + count + ' 项' : '共 ' + count + ' 项') +
      (state.mode === 'simple' ? ' · 只看零风险和会重建' : ' · 全部分类');
    cards.innerHTML = cats.map(cardHtml).join('');
    paintSelection();   // 重建后把圆点状态补回去（只改 class，不重写 DOM）
  }

  function cardHtml(cat) {
    var items = catItems(cat.id);
    var pick = catPickable(cat.id);
    var sel = pick.filter(function (i) { return state.selected[i.id]; }).length;
    var all = pick.length > 0 && sel === pick.length;
    var part = sel > 0 && !all;
    var open = !!state.openCats[cat.id];
    var total = catAllItems(cat.id).reduce(function (s, i) { return s + i.size; }, 0);
    var shownText = state.filter
      ? items.length + ' 项匹配'
      : (cat.count !== undefined ? cat.count + ' 项' : items.length + ' 项');

    var chip = (cat.tier === 'safe') ? '' :
      '<span class="chip chip-' + esc(cat.tier) + '">' + esc(cat.tier_label) + '</span>';
    var report = Number(cat.report_count) > 0
      ? '<span class="chip chip-report">' + esc(String(cat.report_count)) + ' 项仅报告</span>' : '';

    return '<article class="card' + (open ? ' open' : '') + '" data-cat="' + esc(cat.id) + '" data-tier="' + esc(cat.tier) + '">' +
      '<div class="card-head" data-act="toggle-open" data-cat="' + esc(cat.id) + '" role="button" tabindex="0" ' +
        'aria-expanded="' + (open ? 'true' : 'false') + '">' +
        '<span class="cat-icon" style="background:' + esc(gradOf(cat.id)) + '">' + iconSvg(cat.id) + '</span>' +
        '<div class="cat-text">' +
          '<div class="cat-title"><h3>' + esc(cat.label) + '</h3>' + chip + report + '</div>' +
          '<p>' + esc(cat.short) + ' · ' + esc(shownText) + '<span class="cat-sel">' +
            (sel ? '已选 ' + sel + ' 项' : '') + '</span></p>' +
        '</div>' +
        '<div class="cat-right">' +
          '<div class="cat-size">' + esc(cat.size_text || fmtBytes(total)) + '</div>' +
          '<span class="tick' + (all ? ' on' : '') + (part ? ' part' : '') + (pick.length ? '' : ' off') + '" ' +
            'role="button" tabindex="0" ' +
            (pick.length
              ? 'data-act="toggle-cat" data-cat="' + esc(cat.id) + '" aria-pressed="' + (all ? 'true' : 'false') + '" aria-label="全选 ' + esc(cat.label) + '"'
              : 'aria-disabled="true" aria-label="该分类没有可勾选的条目"') + '>' + CHECK + '</span>' +
        '</div>' +
      '</div>' +
      (open ? '<div class="detail">' + detailHtml(cat) + '</div>' : '') +
      '</article>';
  }

  function detailHtml(cat) {
    var items = catItems(cat.id).filter(isRoot);
    var limit = state.limit[cat.id] || 6;
    var shown = items.slice(0, limit);
    var rows = shown.map(rowWithKids).join('');
    if (!items.length) rows = '<p class="detail-empty">这个分类里没有匹配的条目。</p>';
    var more = items.length > limit
      ? '<button type="button" class="more" data-act="more" data-cat="' + esc(cat.id) + '">展开全部 ' + items.length + ' 项</button>'
      : '';
    var expertBox = '';
    if (state.mode === 'expert') {
      expertBox = '<div class="detail-expert">' +
        '<div><span>是什么</span><p>' + esc(cat.what) + '</p></div>' +
        '<div><span>删了会怎样</span><p>' + esc(cat.impact) + '</p></div>' +
        '<div><span>删除方式</span><p class="mono">' + esc(items[0] ? (items[0].mode_label || items[0].delete_mode) : '') + '</p></div>' +
        '</div>';
    }
    return '<div class="items">' + rows + '</div>' + more + expertBox;
  }

  function rowWithKids(it) {
    var kids = childrenOf(it);
    var open = !!state.openItems[it.id];
    var out = itemRow(it, false, kids.length > 0, open);
    if (open && kids.length) {
      out += '<div class="item-kids">' + kids.map(function (k) { return itemRow(k, true, false, false); }).join('') + '</div>';
    }
    return out;
  }

  function itemRow(it, isChild, hasKids, kidsOpen) {
    var on = !!state.selected[it.id];
    var tagRight = '';
    if (it.tier === 'report' || !it.selectable) {
      tagRight = it.protected
        ? '<span class="tag tag-protect" title="' + esc(it.protect_reason) + '">保护</span>'
        : '<span class="tag">' + esc(it.mode_label || '需手动处理') + '</span>';
    } else {
      tagRight = '<span class="tick tick-sm' + (on ? ' on' : '') + '" role="button" tabindex="0" data-act="toggle-item" ' +
        'data-id="' + esc(it.id) + '" aria-pressed="' + (on ? 'true' : 'false') + '" aria-label="选择 ' + esc(it.name) + '">' + CHECK + '</span>';
    }
    var caret = hasKids
      ? '<button type="button" class="caret' + (kidsOpen ? ' open' : '') + '" data-act="toggle-children" data-id="' + esc(it.id) + '" ' +
        'aria-expanded="' + (kidsOpen ? 'true' : 'false') + '" aria-label="展开子项">' +
        '<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M4 2.4L8 6l-4 3.6" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>' +
        '</button>'
      : (isChild ? '<span class="caret-spacer" aria-hidden="true"></span>' : '');
    return '<div class="item' + (isChild ? ' item-child' : '') + (on ? ' is-sel' : '') +
      (it.selectable ? '' : ' is-off') + '" data-id="' + esc(it.id) + '" data-act="open-detail">' +
      caret +
      '<div class="item-main">' +
        '<div class="item-name">' + esc(it.name) +
          (it.locked ? '<span class="tag tag-lock">占用中</span>' : '') + '</div>' +
        '<div class="item-sub"><span class="file">' + esc(baseName(it.path)) + '</span>' +
          '<span class="sep"> · </span>' + esc(parentName(it.path) || it.category_label) + '</div>' +
      '</div>' +
      '<div class="item-size">' + esc(it.size_text) + '</div>' + tagRight +
      '</div>';
  }

  /* 展开/收起：只换这一张卡的明细，不动别的卡，也不重放入场动画。 */
  function refreshCardDetail(catId) {
    var card = $('#cards .card[data-cat="' + cssEscape(catId) + '"]');
    if (!card) return;
    var cat = null;
    state.cats.forEach(function (c) { if (c.id === catId) cat = c; });
    if (!cat) return;
    var open = !!state.openCats[catId];
    card.classList.toggle('open', open);
    var head = $('.card-head', card);
    if (head) head.setAttribute('aria-expanded', open ? 'true' : 'false');
    var detail = $('.detail', card);
    if (!open) {
      if (detail) detail.parentNode.removeChild(detail);
      return;
    }
    if (detail) { detail.innerHTML = detailHtml(cat); }
    else { card.insertAdjacentHTML('beforeend', '<div class="detail">' + detailHtml(cat) + '</div>'); }
    paintSelection(catId);
  }

  function cssEscape(v) { return String(v).replace(/["\\]/g, '\\$&'); }

  function idsOf(map) { return map ? Object.keys(map) : []; }

  function markCardsRendered() {
    if (state.cardsReady) return;
    var cards = $('#cards');
    if (!cards) return;
    /* 等入场动画跑完（最长 110ms 延迟 + 220ms 时长）再锁，避免半路取消导致跳变。 */
    setTimeout(function () {
      cards.setAttribute('data-ready', '1');
      state.cardsReady = true;
    }, 420);
  }

  /* ============================ 渲染：结果面板（failed 红 / refused 灰） ============================ */

  function renderResults() {
    var el = $('#results');
    if (!el) return;
    var r = state.lastResult;
    if (!r) { el.innerHTML = ''; return; }
    var d = r.data || {};
    var actions = Array.isArray(d.actions) ? d.actions : [];
    var failed = actions.filter(function (a) { return a.status === 'failed'; });
    var refused = actions.filter(function (a) { return a.status === 'refused'; });
    var skipped = actions.filter(function (a) { return a.status === 'skipped'; });
    var deleted = actions.filter(function (a) { return a.status === 'deleted'; });
    var planned = actions.filter(function (a) { return a.status === 'planned'; });

    var head = r.kind === 'dry_run'
      ? '<b>预览完成</b><span>预演，一个文件都没动</span>'
      : '<b>' + esc(String(Number(d.deleted_count) || 0)) + ' 项已清理</b><span>释放 ' +
        esc(d.freed_text || '0 B') + ' · 用时 ' + esc(String(Number(d.duration_sec) || 0)) + ' 秒</span>';

    var bars = '';
    if (r.kind === 'dry_run') {
      bars += '<p class="rbar rbar-ok">计划处理 ' + esc(String(Number(d.planned_count) || planned.length)) +
        ' 项' + (d.planned_text ? ' · ' + esc(d.planned_text) : '') + '，这次不动任何文件。</p>';
    } else if (deleted.length) {
      bars += '<p class="rbar rbar-ok">真删/回收成功 ' + deleted.length + ' 项。</p>';
    }
    if (Number(d.failed_count) > 0) {
      bars += '<div class="rbar rbar-fail"><b>' + esc(String(d.failed_count)) + ' 项失败</b>' +
        '<ul>' + failed.slice(0, 6).map(function (a) {
          return '<li><span class="rpath">' + esc(baseName(a.path) || a.item_id) + '</span>' +
            '<code class="code">' + esc(a.code || 'IO') + '</code>' + esc(codeText(a, a.error || '失败')) + '</li>';
        }).join('') + '</ul></div>';
    }
    if (Number(d.refused_count) > 0) {
      bars += '<div class="rbar rbar-refused"><b>' + esc(String(d.refused_count)) + ' 项被拒绝（策略）</b>' +
        '<ul>' + refused.slice(0, 6).map(function (a) {
          return '<li><span class="rpath">' + esc(baseName(a.path) || a.item_id) + '</span>' +
            '<code class="code">' + esc(a.code || 'PROTECTED') + '</code>' + esc(codeText(a, a.error || '被拒绝')) + '</li>';
        }).join('') + '</ul></div>';
    }
    if (Number(d.skipped_count) > 0) {
      bars += '<div class="rbar rbar-skip"><b>' + esc(String(d.skipped_count)) + ' 项跳过</b>' +
        '<ul>' + skipped.slice(0, 6).map(function (a) {
          return '<li><span class="rpath">' + esc(baseName(a.path) || a.item_id) + '</span>' +
            '<code class="code">' + esc(a.code || 'LOCKED') + '</code>' + esc(codeText(a, a.error || '跳过')) + '</li>';
        }).join('') + '</ul></div>';
    }

    el.innerHTML = '<div class="result-card">' +
      '<div class="result-head">' + head +
        '<button type="button" class="linkbtn muted" data-act="result-close">收起</button>' +
      '</div>' + bars +
      (r.kind === 'execute' ? '<p class="result-foot">列表里的数字还是这次扫描的。' +
        '<button type="button" class="linkbtn" data-act="rescan">重新扫描</button>刷新。</p>' : '') +
      '</div>';
  }

  /* ============================ 渲染：底栏 ============================ */

  function renderDock() {
    var n = selectedCount();
    var size = selectedBytes();
    var idle = $('#dock-idle'), sel = $('#dock-sel');
    if (idle && sel) {
      idle.hidden = n > 0;
      sel.hidden = n === 0;
    }
    var nn = $('#dock-n'), ss = $('#dock-size');
    if (nn) nn.textContent = String(n);
    if (ss) ss.textContent = fmtBytes(size);
    var can = n > 0 && selectableIdle();
    var p = $('#btn-preview'), c = $('#btn-clean');
    if (p) p.disabled = !can;
    if (c) {
      c.disabled = !can;
      c.textContent = state.busy ? '处理中…' : (state.confirmBusy ? '预演中…' : (state.settings.direct ? '清理所选（直删）' : '清理所选'));
      c.classList.toggle('danger', !!state.settings.direct);
    }
  }

  /* ============================ 渲染：确认层 / 详情 / 关于 ============================ */

  function renderOverlay() {
    var el = $('#overlay-root');
    if (!el) return;
    if (!state.confirmOpen && !state.aboutOpen) {
      el.innerHTML = '';
      if (!state.detailId) document.body.classList.remove('locked');
      return;
    }
    document.body.classList.add('locked');

    if (state.aboutOpen) {
      var v = state.version || {};
      var rows = '';
      Object.keys(v).forEach(function (k) {
        rows += '<div class="srow"><span>' + esc(k) + '</span><b>' + esc(v[k]) + '</b></div>';
      });
      if (!rows) rows = '<div class="srow"><span>版本</span><b>' + esc(state.versionError ? ('读取失败（' + state.versionError.code + '）') : '暂无') + '</b></div>';
      el.innerHTML = '<div class="overlay" data-act="overlay">' +
        '<div class="sheet" role="dialog" aria-modal="true" aria-labelledby="about-title">' +
          '<h2 id="about-title">关于 JunkCleaner</h2>' +
          '<p class="sheet-sub">清理的是 Windows 和开发工具的垃圾文件，不是你的资料。</p>' +
          '<div class="sheet-rows">' + rows + '</div>' +
          '<div class="sheet-actions"><button type="button" class="btn primary" data-act="about-close">知道了</button></div>' +
        '</div></div>';
      return;
    }

    var picked = selectedItems();
    /* 条数和体积只认后端 dry_run 的 planned_*，这里是"点下去会发生什么"的唯一说法。 */
    var dry = state.dryRun || {};
    var planned = Number(dry.planned_count) || 0;
    var plannedBytes = Number(dry.planned_bytes) || 0;
    var plannedText = dry.planned_text ? String(dry.planned_text) : fmtBytes(plannedBytes);
    var skippedN = Number(dry.skipped_count) || 0;
    var refusedN = Number(dry.refused_count) || 0;
    var nothing = planned === 0;
    var direct = state.confirmPayload ? !!state.confirmPayload.direct : !!state.settings.direct;
    var keep = state.confirmPayload ? (Number(state.confirmPayload.keep_minutes) || 0) : state.settings.keepMinutes;
    var nonA = picked.filter(function (i) { return i.safety !== 'A'; }).length;

    el.innerHTML = '<div class="overlay" data-act="overlay">' +
      '<div class="sheet' + (direct ? ' sheet-danger' : '') + '" role="dialog" aria-modal="true" aria-labelledby="dlg-title">' +
        '<div class="sheet-badge" aria-hidden="true">' +
          '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">' +
          '<path d="M4.6 7h14.8M9.2 7V4.9h5.6V7M6.6 7l.9 12.1h9l.9-12.1M10.2 10.6v5.8M13.8 10.6v5.8"/></svg>' +
        '</div>' +
        '<h2 id="dlg-title">' + (nothing ? '这次没有可处理的项' : '确认清理这 ' + esc(String(planned)) + ' 项？') + '</h2>' +
        '<p class="sheet-sub">' + (nothing
          ? '后端预演说这批一条都不会动。换个保留窗口，或者重新勾。'
          : '只动你勾上的，没勾的一个不碰。') + '</p>' +
        '<div class="sheet-rows">' +
          '<div class="srow"><span>将处理</span><b>' + esc(String(planned)) + ' 项</b></div>' +
          '<div class="srow"><span>合计</span><b>' + esc(plannedText) + '</b></div>' +
          (skippedN ? '<div class="srow"><span>会跳过</span><b>' + esc(String(skippedN)) + ' 项（占用 / 近期改过）</b></div>' : '') +
          (refusedN ? '<div class="srow"><span>会拒绝</span><b>' + esc(String(refusedN)) + ' 项（策略）</b></div>' : '') +
          '<div class="srow"><span>删除去向</span><b class="' + (direct ? 'danger-text' : '') + '">' +
            (direct ? '直接删除，不进回收站' : '移入回收站，可还原') + '</b></div>' +
          '<div class="srow"><span>保留窗口</span><b>' +
            (keep > 0 ? '最近 ' + esc(String(keep)) + ' 分钟内的跳过' : '不保留，全处理') + '</b></div>' +
          (nonA ? '<div class="srow"><span>其中非 A 级</span><b>' + esc(String(nonA)) + ' 项（直删不适用于它们）</b></div>' : '') +
        '</div>' +
        (direct
          ? '<p class="sheet-note danger-text">直接删除：删掉的东西不进回收站，<b>不可还原</b>。只有 A 级零风险项会走这条路。</p>'
          : '<p class="sheet-note">确认后移入回收站，随时可以还原；能不能删由后端逐条校验。</p>') +
        '<div class="sheet-actions">' +
          '<button type="button" class="btn ghost" data-act="dlg-cancel">取消</button>' +
          '<button type="button" class="btn primary' + (direct ? ' danger' : '') + '" data-act="dlg-confirm"' +
            (state.busy || nothing ? ' disabled' : '') + '>' +
            (state.busy ? '处理中…' : (nothing ? '没有可处理的' : (direct ? '确认直接删除' : '确认清理'))) + '</button>' +
        '</div>' +
      '</div></div>';
  }

  function renderDrawer() {
    var el = $('#drawer-root');
    if (!el) return;
    var it = state.byId[state.detailId];
    if (!it) {
      el.innerHTML = '';
      if (!state.confirmOpen && !state.aboutOpen) document.body.classList.remove('locked');
      return;
    }
    document.body.classList.add('locked');
    var on = !!state.selected[it.id];
    var rows = '';
    rows += kv('路径', '<span class="mono">' + esc(it.path) + '</span>');
    rows += kv('体积', esc(it.size_text) + (it.files ? ' · ' + esc(String(it.files)) + ' 个文件' : ''));
    rows += kv('最后修改', esc(fmtTime(it.mtime)));
    rows += kv('分类', esc(it.category_label));
    rows += kv('安全等级', esc(it.safety || '-') + ' · ' + esc(it.tier_label || '-'));
    rows += kv('删除方式', esc(it.mode_label || it.delete_mode || '-'));
    if (it.note) rows += kv('原始说明', esc(it.note));
    if (it.protect_reason) rows += kv('保护原因', '<span class="danger-text">' + esc(it.protect_reason) + '</span>');
    if (it.parent) rows += kv('上级条目', '<span class="mono">' + esc(it.parent) + '</span>');
    if (it.truncated) rows += kv('注意', '这个目录太大，只统计了一部分。');

    el.innerHTML = '<div class="drawer-overlay" data-act="drawer-close"></div>' +
      '<aside class="drawer" role="dialog" aria-modal="true" aria-labelledby="drawer-title">' +
        '<button type="button" class="drawer-x" data-act="drawer-close" aria-label="关闭">×</button>' +
        '<div class="drawer-head">' +
          '<span class="cat-icon" style="background:' + esc(gradOf(it.category)) + '">' + iconSvg(it.category) + '</span>' +
          '<div><h2 id="drawer-title">' + esc(it.name) + '</h2>' +
          '<p>' + esc(it.category_label) + ' · ' + esc(it.tier_label || '') + '</p></div>' +
        '</div>' +
        '<dl class="kv">' + rows + '</dl>' +
        '<div class="drawer-actions">' +
          '<button type="button" class="btn ghost" data-act="reveal" data-path="' + esc(it.path) + '">在资源管理器里定位</button>' +
          (it.selectable
            ? '<button type="button" class="btn ' + (on ? 'ghost' : 'primary') + '" data-act="drawer-toggle" data-id="' + esc(it.id) + '">' +
              (on ? '取消勾选' : '勾选这项') + '</button>'
            : '<span class="tag tag-protect">这项不能勾</span>') +
        '</div>' +
      '</aside>';
  }

  function kv(k, v) {
    return '<div class="kv-row"><dt>' + esc(k) + '</dt><dd>' + v + '</dd></div>';
  }

  /* ============================ 总渲染 ============================ */

  function renderAll() {
    renderHero();
    renderScanBox();
    renderScanNote();
    renderToolbar();
    renderConfig();
    renderExpert();
    renderList();
    renderResults();
    renderDock();
    renderFoot();
    renderOverlay();
    renderDrawer();
  }

  /* ============================ 交互动作 ============================ */

  function toggleOpen(catId) {
    if (state.openCats[catId]) delete state.openCats[catId];
    else state.openCats[catId] = true;
    refreshCardDetail(catId);
  }

  function toggleChildren(id) {
    if (state.openItems[id]) delete state.openItems[id];
    else state.openItems[id] = true;
    var it = state.byId[id];
    if (it) refreshCardDetail(it.category);
  }

  function setMode(mode) {
    if (state.mode === mode) return;
    state.mode = mode;
    renderToolbar();
    renderExpert();
    renderList();
    if (mode === 'expert') {
      toast('专家模式：露出真实保护规则和原始说明');
      ensureRules();
    }
  }

  /* dry_run 和 execute 必须吃同一份参数，否则预览和执行会得出两个结论。 */
  function dryRunPayload(ids) {
    return {
      ids: ids,
      direct: !!state.settings.direct,
      keep_minutes: readKeepMinutes()
    };
  }

  function runDryRun(payload) {
    if (state.source === 'mock') return Promise.resolve(mockDryRun(payload));
    return callApi('dry_run', payload).then(function (res) {
      if (!res || res.ok === false) {
        var err = new Error(codeText(res, '预览失败'));
        err.result = res || null;
        throw err;
      }
      return res;
    });
  }

  /* 点「清理所选」：先用同一份参数跑 dry_run，确认层的条数/体积读后端
     planned_count / planned_bytes，前端不自己数。 */
  function openConfirm() {
    if (!selectedCount() || state.busy || state.confirmBusy) return;
    var ids = selectedItems().map(function (i) { return i.id; });
    if (!ids.length) return;
    var payload = dryRunPayload(ids);
    state.confirmBusy = true;
    renderDock();
    runDryRun(payload).then(function (res) {
      state.confirmBusy = false;
      state.confirmPayload = payload;
      state.dryRun = res;
      state.confirmOpen = true;
      renderOverlay();
      renderDock();
      var btn = $('.sheet-actions .ghost');
      if (btn) btn.focus();
    }).catch(function (err) {
      state.confirmBusy = false;
      state.confirmOpen = false;
      renderDock();
      var res = err && err.result ? err.result : null;
      showErrorBar('预览失败（' + esc((res && res.code) || 'INTERNAL') + '）：' + codeText(res, '预览失败'));
      toast('预览失败：' + codeText(res, '预览失败'));
    });
  }

  function closeOverlays() {
    state.confirmOpen = false;
    state.aboutOpen = false;
    state.detailId = '';
    renderOverlay();
    renderDrawer();
  }

  function readKeepMinutes() {
    var input = $('#keep-minutes');
    var v = input ? Number(input.value) : state.settings.keepMinutes;
    if (!isFinite(v)) v = state.settings.keepMinutes;
    v = Math.max(0, Math.min(1440, Math.round(v)));
    state.settings.keepMinutes = v;
    if (input) input.value = String(v);
    return v;
  }

  function toggleDirect() {
    state.settings.direct = !state.settings.direct;
    renderConfig();
    renderDock();
    toast(state.settings.direct ? '直接删除已打开：只对 A 级生效，删了不可还原' : '直接删除已关闭：一律进回收站');
  }

  /* 用户点「确认清理」后才会走到这里（契约 §0.1）。
     参数用 openConfirm 里那份快照，dry_run 和 execute 一个字都不差。 */
  function confirmClean() {
    if (state.busy) return;
    var payload = state.confirmPayload;
    var ids = (payload && payload.ids) ? payload.ids : [];
    if (!ids.length) { closeOverlays(); return; }
    state.confirmOpen = false;
    state.busy = true;
    state.dryRun = null;
    renderOverlay();
    renderDock();
    renderToolbar();

    if (state.source === 'mock') {
      setTimeout(function () { mockExecute(payload); }, 420);
      return;
    }

    callApi('execute', payload).then(function (res) {
      state.busy = false;
      if (!res || res.ok === false) {
        showErrorBar('清理失败（' + esc(res && res.code ? res.code : 'INTERNAL') + '）：' + codeText(res, '清理失败'));
        toast('清理失败：' + codeText(res, '清理失败'));
        renderDock();
        renderToolbar();
        return;
      }
      state.lastResult = { kind: 'execute', data: res };
      state.stale = true;
      state.selected = {};
      /* 列表不重算数字：只给真删掉的条目打个「已清理」标记，summary 仍是后端那次扫描的原值。 */
      (res.actions || []).forEach(function (a) {
        if (a.status !== 'deleted') return;
        var row = $('#cards .item[data-id="' + cssEscape(a.item_id) + '"]');
        if (row) row.classList.add('is-gone');
      });
      renderResults();
      renderDock();
      renderToolbar();
      renderHero();
      paintSelection();
      toast('已清理 ' + (res.deleted_count || 0) + ' 项 · 释放 ' + (res.freed_text || '0 B'));
      console.log('[JunkCleaner] execute', res);
    }).catch(function (err) {
      state.busy = false;
      var msg = (err && err.message) || String(err);
      showErrorBar('清理失败：' + msg);
      toast('清理失败：' + msg);
      renderDock();
      renderToolbar();
    });
  }

  /* 离线预览的假预演：和 mockExecute 共用 offline.plan，结论保持一致（假数据，不动文件）。 */
  function mockDryRun(payload) {
    var plan = (state.mockRaw && state.mockRaw.offline && state.mockRaw.offline.plan) || {};
    var refusedMap = plan.refused || {};
    var actions = payload.ids.map(function (id) {
      var it = state.byId[id];
      if (!it) return null;
      var r = refusedMap[id];
      return {
        item_id: id, path: it.path, status: r ? 'refused' : 'planned',
        code: r ? r.code : '', size: it.size, size_text: it.size_text,
        error: r ? r.error : (payload.direct ? '会直接删除' : '会移入回收站'),
        category: it.category, safety: it.safety,
        mode: payload.direct ? 'direct' : 'recycle'
      };
    }).filter(Boolean);
    var planned = actions.filter(function (a) { return a.status === 'planned'; });
    var plannedBytes = planned.reduce(function (s, a) { return s + a.size; }, 0);
    return {
      ok: true, dry_run: true, actions: actions,
      planned_count: planned.length,
      planned_bytes: plannedBytes,
      planned_text: fmtBytes(plannedBytes),
      failed_count: 0,
      refused_count: actions.length - planned.length,
      skipped_count: 0,
      deleted_count: 0, freed_bytes: 0, freed_text: '0 B',
      total_actions: actions.length, duration_sec: 0.1
    };
  }

  /* 离线预览的假执行：只按 dev/mock.json 里的离线计划改 state，一个文件都不碰。 */
  function mockExecute(payload) {
    var raw = state.mockRaw || {};
    var plan = (raw.offline && raw.offline.plan) || { refused: {}, failed: {}, skipped: {} };
    var actions = [];
    var gone = [];
    payload.ids.forEach(function (id) {
      var it = state.byId[id];
      if (!it) return;
      var base = {
        item_id: id, path: it.path, size: it.size, size_text: it.size_text,
        category: it.category, safety: it.safety, mode: payload.direct ? 'direct' : 'recycle'
      };
      var r = plan.refused && plan.refused[id];
      var f = plan.failed && plan.failed[id];
      var s = plan.skipped && plan.skipped[id];
      if (r) actions.push(assign(base, { status: 'refused', code: r.code, error: r.error }));
      else if (f) actions.push(assign(base, { status: 'failed', code: f.code, error: f.error }));
      else if (s) actions.push(assign(base, { status: 'skipped', code: s.code, error: s.error }));
      else { actions.push(assign(base, { status: 'deleted', code: '', error: '已移入回收站' })); gone.push(id); }
    });
    var deleted = actions.filter(function (a) { return a.status === 'deleted'; });
    var freed = deleted.reduce(function (s, a) { return s + a.size; }, 0);
    var res = {
      ok: true, dry_run: false, actions: actions,
      deleted_count: deleted.length, freed_bytes: freed, freed_text: fmtBytes(freed),
      failed_count: actions.filter(function (a) { return a.status === 'failed'; }).length,
      refused_count: actions.filter(function (a) { return a.status === 'refused'; }).length,
      skipped_count: actions.filter(function (a) { return a.status === 'skipped'; }).length,
      planned_count: 0, total_actions: actions.length, duration_sec: 0.4
    };
    state.busy = false;
    state.lastResult = { kind: 'execute', data: res };
    if (gone.length) {
      state.items = state.items.filter(function (i) { return gone.indexOf(i.id) < 0; });
      state.byId = {};
      state.byPath = {};
      state.items.forEach(function (it) {
        state.byId[it.id] = it;
        if (it.path) state.byPath[normPath(it.path)] = it;
      });
      state.selected = {};
      var meta = raw.summary ? raw.summary.categories : [];
      state.summary = mockComputeSummary(state.items, meta);
      state.cats = state.summary.categories || [];
      state.phase = state.items.length ? 'ready' : 'empty';
      renderAll();
      markCardsRendered();
    }
    renderResults();
    renderDock();
    renderToolbar();
    toast('离线预览：清掉了 ' + deleted.length + ' 项（假的，文件没动）');
  }

  function assign(target, extra) {
    Object.keys(extra).forEach(function (k) { target[k] = extra[k]; });
    return target;
  }

  function preview() {
    var picked = selectedItems();
    if (!picked.length || state.confirmBusy) return;
    /* 和 execute 同一份 payload：direct + keep_minutes 都带上，不然预览结论会跟执行对不上。 */
    var payload = dryRunPayload(picked.map(function (i) { return i.id; }));
    runDryRun(payload).then(function (res) {
      state.lastResult = { kind: 'dry_run', data: res };
      renderResults();
      toast('预演完成：' + (Number(res.planned_count) || 0) + ' 项，没动任何文件');
      console.log('[JunkCleaner] dry_run', payload, res);
    }).catch(function (err) {
      var res = err && err.result ? err.result : null;
      showErrorBar('预览失败（' + esc((res && res.code) || 'INTERNAL') + '）：' + codeText(res, '预览失败'));
      toast('预览失败：' + codeText(res, '预览失败'));
    });
  }

  function reveal(path) {
    if (!path) return;
    if (state.source === 'mock') { toast('离线预览：reveal 要真后端才有反应'); return; }
    callApi('reveal', { path: path }).then(function (res) {
      if (res && res.ok === false) {
        showErrorBar('定位失败（' + esc(res.code || 'INTERNAL') + '）：' + codeText(res, '定位失败'));
        toast('定位失败：' + codeText(res, '定位失败'));
        return;
      }
      toast('已在资源管理器里定位');
    }).catch(function (err) {
      showErrorBar('定位失败：' + ((err && err.message) || String(err)));
    });
  }

  function buildExportPayload() {
    var sel = selectedItems();
    return {
      exported_at: new Date().toISOString(),
      source: state.source,
      summary: state.summary,
      selection: { count: sel.length, size: sel.reduce(function (s, i) { return s + i.size; }, 0), items: sel },
      settings: { keep_minutes: state.settings.keepMinutes, direct: state.settings.direct },
      errors: state.errors,
      notes: state.notes,
      items: state.items
    };
  }

  function exportFileName() {
    var d = new Date();
    var p2 = function (n) { return n < 10 ? '0' + n : String(n); };
    return 'junkcleaner-清单-' + d.getFullYear() + p2(d.getMonth() + 1) + p2(d.getDate()) + '-' +
      p2(d.getHours()) + p2(d.getMinutes()) + p2(d.getSeconds()) + '.json';
  }

  /* 导出：有桥接就交给后端写盘（WebView2 会静默拦掉 <a download>，不报错），
     只有没桥接的离线预览才退回浏览器下载。只有后端回 ok:true 才算成功。 */
  function exportList() {
    var payload = buildExportPayload();
    if (!hasApi() || state.source === 'mock') { exportViaBrowser(payload); return; }

    if (typeof api()['export'] !== 'function') {
      var why = '后端没有 export 方法（版本不匹配）';
      showErrorBar('导出失败（EXPORT_MISSING）：' + why + '，没有写任何文件');
      toast('导出失败：' + why);
      return;
    }

    callApi('export', { payload: payload }).then(function (res) {
      if (!res || res.ok !== true) {
        var code = (res && res.code) || 'NO_OK';
        var why = (res && res.code && CODE_TEXT[res.code])
          ? CODE_TEXT[res.code]
          : ((res && res.error) ? String(res.error) : (CODE_TEXT[code] || '导出失败'));
        showErrorBar('导出失败（' + code + '）：' + why);
        toast('导出失败：' + why);
        return;
      }
      var path = String(res.path || '');
      toast(path ? ('已导出到 ' + path) : '已导出，但后端没回路径');
      console.log('[JunkCleaner] export', res);
    }).catch(function (err) {
      var msg = (err && err.message) || String(err);
      showErrorBar('导出失败：' + msg);
      toast('导出失败：' + msg);
    });
  }

  function exportViaBrowser(payload) {
    var text = JSON.stringify(payload, null, 2);
    var name = exportFileName();
    try {
      var blob = new Blob([text], { type: 'application/json' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = name;
      document.body.appendChild(a);
      a.click();
      setTimeout(function () { URL.revokeObjectURL(url); a.parentNode.removeChild(a); }, 0);
      toast('离线预览，导出走浏览器下载：' + name);
      return;
    } catch (err) {
      logErr('export: ' + ((err && err.message) || String(err)));
    }
    /* 连 Blob 都建不出来时，给出可复制的文本兜底 */
    var el = $('#overlay-root');
    document.body.classList.add('locked');
    el.innerHTML = '<div class="overlay" data-act="overlay">' +
      '<div class="sheet sheet-wide" role="dialog" aria-modal="true" aria-labelledby="export-title">' +
        '<h2 id="export-title">导出清单</h2>' +
        '<p class="sheet-sub">下载被拦了，复制下面这段 JSON 自己存。</p>' +
        '<textarea class="export-box" readonly>' + esc(text) + '</textarea>' +
        '<div class="sheet-actions"><button type="button" class="btn primary" data-act="about-close">关闭</button></div>' +
      '</div></div>';
  }

  function loadVersion() {
    if (state.source === 'mock') {
      var snap = state.mockRaw && state.mockRaw.offline && state.mockRaw.offline.version;
      state.version = snap || null;
      state.versionSource = snap ? 'mock' : '';
      state.versionError = snap ? null : { code: 'MOCK_MISSING', error: 'mock 里没有版本快照' };
      renderFoot();
      return;
    }
    if (!hasApi()) {
      state.versionError = { code: 'NO_BRIDGE', error: '没有后端可读版本' };
      renderFoot();
      return;
    }
    callApi('version', {}).then(function (res) {
      if (res && res.ok === false) state.versionError = { code: res.code || 'INTERNAL', error: res.error || '' };
      else state.version = res || {};
      renderFoot();
    }).catch(function (err) {
      state.versionError = { code: 'INTERNAL', error: (err && err.message) || String(err) };
      renderFoot();
    });
  }

  function renderFoot() {
    var el = $('#foot-ver');
    if (!el) return;
    if (state.version) {
      var v = state.version;
      var bits = ['JunkCleaner ' + (v.app || '?')];
      if (v.core) bits.push('core ' + v.core);
      if (v.webview) bits.push('pywebview ' + v.webview);
      if (v.ui) bits.push(v.ui);
      el.textContent = (state.versionSource === 'mock' ? '离线快照 · ' : '') + bits.join(' · ');
      return;
    }
    if (state.versionError) {
      el.textContent = '版本读取失败（' + state.versionError.code + '）' +
        (state.versionError.error ? ' · ' + state.versionError.error : '');
      return;
    }
    el.textContent = '正在读取版本…';
  }

  /* ============================ 事件 ============================ */

  function onAction(act, el) {
    switch (act) {
      case 'mode': setMode(el.getAttribute('data-mode')); break;
      case 'safe-all': selectSafeAll(); break;
      case 'clear-selection': clearSelection(); break;
      case 'toggle-open': toggleOpen(el.getAttribute('data-cat')); break;
      case 'toggle-cat': toggleCat(el.getAttribute('data-cat')); break;
      case 'toggle-item': toggleItem(el.getAttribute('data-id')); break;
      case 'toggle-children': toggleChildren(el.getAttribute('data-id')); break;
      case 'open-detail': openDetail(el.getAttribute('data-id')); break;
      case 'drawer-close': state.detailId = ''; renderDrawer(); break;
      case 'drawer-toggle': toggleItem(el.getAttribute('data-id')); break;
      case 'reveal': reveal(el.getAttribute('data-path')); break;
      case 'more': state.limit[el.getAttribute('data-cat')] = 999; refreshCardDetail(el.getAttribute('data-cat')); break;
      case 'preview': preview(); break;
      case 'clean': openConfirm(); break;
      case 'dlg-cancel': state.confirmOpen = false; renderOverlay(); break;
      case 'dlg-confirm': confirmClean(); break;
      case 'rescan': if (state.phase !== 'scanning') startScan(); break;
      case 'cancel-scan': cancelScan(); break;
      case 'toggle-direct': toggleDirect(); break;
      case 'rules-retry': state.rules = null; state.rulesError = null; state.rulesLimit = 8; ensureRules(); break;
      case 'rules-more': state.rulesLimit = 999; renderExpert(); break;
      case 'export': exportList(); break;
      case 'about': state.aboutOpen = true; renderOverlay(); break;
      case 'about-close': state.aboutOpen = false; renderOverlay(); break;
      case 'result-close': state.lastResult = null; renderResults(); break;
      case 'filter-clear': setFilter(''); break;
      default: break;
    }
  }

  function openDetail(id) {
    var it = state.byId[id];
    if (!it) return;
    state.detailId = id;
    renderDrawer();
  }

  function setFilter(v) {
    state.filter = String(v || '').trim();
    var input = $('#filter');
    if (input && input.value !== v) input.value = v;
    renderList();
    renderToolbar();
  }

  function wire() {
    document.addEventListener('click', function (ev) {
      var el = ev.target.closest('[data-act]');
      if (!el) return;
      if (el.classList.contains('overlay')) {
        if (ev.target === el) {
          if (state.confirmOpen) state.confirmOpen = false;
          if (state.aboutOpen) state.aboutOpen = false;
          renderOverlay();
        }
        return;
      }
      if (el.getAttribute('aria-disabled') === 'true') return;
      if (el.disabled) return;
      onAction(el.getAttribute('data-act'), el);
    });

    document.addEventListener('keydown', function (ev) {
      if (ev.key === 'Escape') {
        if (state.confirmOpen || state.aboutOpen) { state.confirmOpen = false; state.aboutOpen = false; renderOverlay(); return; }
        if (state.detailId) { state.detailId = ''; renderDrawer(); return; }
      }
      var el = ev.target.closest ? ev.target.closest('[role="button"][data-act]') : null;
      if (el && (ev.key === 'Enter' || ev.key === ' ')) {
        ev.preventDefault();
        if (el.disabled || el.getAttribute('aria-disabled') === 'true') return;
        onAction(el.getAttribute('data-act'), el);
      }
    });

    var filter = $('#filter');
    if (filter) {
      filter.addEventListener('input', debounce(function () { setFilter(filter.value); }, 140));
    }

    var keep = $('#keep-minutes');
    if (keep) {
      keep.addEventListener('change', function () { readKeepMinutes(); renderConfig(); renderDock(); });
      keep.addEventListener('blur', function () { readKeepMinutes(); renderConfig(); });
    }
  }

  /* ============================ 启动 ============================ */

  function boot() {
    wire();
    renderAll();
    document.body.dataset.js = 'ok';
    loadVersion();
    if (hasApi()) { onBridgeReady(); return; }
    /* pywebview 的 pywebviewready 可能晚于 DOMContentLoaded：事件 + 轮询双保险。 */
    var polls = 0;
    var timer = setInterval(function () {
      polls += 1;
      if (hasApi()) { clearInterval(timer); onBridgeReady(); return; }
      if (polls >= 30) {
        clearInterval(timer);
        if (state.source === 'none') startOfflinePreview();
      }
    }, 100);
    window.addEventListener('pywebviewready', function () {
      if (hasApi() && state.source !== 'live') { clearInterval(timer); onBridgeReady(); }
    });
  }

  function onBridgeReady() {
    if (state.source === 'live') return;
    state.source = 'live';
    var banner = $('#offline-banner');
    if (banner) banner.hidden = true;
    document.body.dataset.mock = '0';
    loadVersion();
    startScan();
  }

  /* 截图/自检用：?demo=scan|expand|detail|expert|confirm|direct|result|filter|empty|cancel */
  function runDemo() {
    var q = new URLSearchParams(location.search).get('demo');
    if (!q || state.source !== 'mock') return;
    if (q === 'scan') {
      state.mockDone = 0;
      state.phase = 'scanning';
      state.progress = { done: 5, total: 12, label: '着色器缓存', state: 'running' };
      renderAll();
      return;
    }
    if (q === 'expand') { if (state.cats[0]) toggleOpen(state.cats[0].id); return; }
    if (q === 'detail') {
      state.detailId = state.items[0] ? state.items[0].id : '';
      renderDrawer();
      return;
    }
    if (q === 'expert') { setMode('expert'); return; }
    if (q === 'filter') { setFilter('Cache'); return; }
    if (q === 'about') { state.aboutOpen = true; renderOverlay(); return; }
    if (q === 'children') {
      var parent = state.items.filter(function (i) { return i.category === 'temp' && i.kind === 'dir' && i.path === 'D:\\Temp'; })[0];
      toggleOpen('temp');
      if (parent) toggleChildren(parent.id);
      return;
    }
    if (q === 'protected') {
      var prot = state.items.filter(function (i) { return i.protected; })[0];
      if (prot) { state.detailId = prot.id; renderDrawer(); }
      return;
    }
    if (q === 'empty') {
      state.items = [];
      state.summary = mockComputeSummary([], state.cats);
      state.cats = [];
      state.phase = 'empty';
      renderAll();
      return;
    }
    if (q === 'confirm' || q === 'direct') {
      if (q === 'direct') { state.settings.direct = true; renderConfig(); }
      var n = 0;
      state.items.forEach(function (it) {
        if (n < 6 && it.selectable && (q === 'direct' ? it.safety === 'A' : true)) { state.selected[it.id] = true; n += 1; }
      });
      paintSelection();
      openConfirm();
      return;
    }
    if (q === 'result') {
      var plan = (state.mockRaw && state.mockRaw.offline && state.mockRaw.offline.plan) || {};
      var want = []
        .concat(idsOf(plan.refused))       /* 2 条 refused */
        .concat(idsOf(plan.failed))        /* 1 条 failed */
        .concat(idsOf(plan.skipped))       /* 1 条 skipped */
        .concat(state.items.filter(function (i) { return i.selectable; }).slice(0, 4).map(function (i) { return i.id; }));
      state.selected = {};
      want.forEach(function (id) { state.selected[id] = true; });
      paintSelection();
      mockExecute({ ids: want, direct: false, keep_minutes: 15 });
      return;
    }
    if (q === 'cancel') {
      state.mockDone = 4;
      mockFinish(true);
      return;
    }
    if (q === 'preview') {
      var four = state.items.filter(function (i) { return i.selectable; }).slice(0, 4);
      state.selected = {};
      four.forEach(function (i) { state.selected[i.id] = true; });
      paintSelection();
      preview();
      return;
    }
    if (q === 'confirm-refused') {
      var plan0 = (state.mockRaw && state.mockRaw.offline && state.mockRaw.offline.plan) || {};
      var refIds = Object.keys(plan0.refused || {}).slice(0, 2);
      var extra = state.items.filter(function (i) { return i.selectable; }).slice(0, 2).map(function (i) { return i.id; });
      state.selected = {};
      refIds.concat(extra).forEach(function (id) { state.selected[id] = true; });
      paintSelection();
      openConfirm();
      return;
    }
    if (q === 'export') { exportList(); return; }
    if (q === 'selftest') { runSelfTest(); return; }
  }

  /* 自检（只给 ?demo=selftest 用）：勾选不重建 #cards、动画只在首帧、esc 真的挡 HTML、错误按 code 分支。 */
  function runSelfTest() {
    var out = {};
    var cards = $('#cards');
    var cat = state.cats[0];
    if (!cat) { out.error = '没有分类'; dumpSelfTest(out); return; }
    state.openCats[cat.id] = true;
    refreshCardDetail(cat.id);
    var card = cards.querySelector('.card[data-cat="' + cssEscape(cat.id) + '"]');
    var pickable = state.items.filter(function (i) { return i.category === cat.id && i.selectable; })[0];
    if (!card || !pickable) { out.error = '没找到可勾选的卡片'; dumpSelfTest(out); return; }

    card.setAttribute('data-selftest-probe', 'kept');
    var countBefore = cards.children.length;
    var animBefore = getComputedStyle(card).animationName;

    toggleItem(pickable.id);                     // 与鼠标点圆点同一条代码路径
    out.sameCardNode = cards.querySelector('.card[data-cat="' + cssEscape(cat.id) + '"]') === card;
    out.probeKept = card.getAttribute('data-selftest-probe') === 'kept';
    out.cardCountUnchanged = cards.children.length === countBefore;
    out.tickOn = !!card.querySelector('.item[data-id="' + cssEscape(pickable.id) + '"] .tick.on');
    out.dockN = ($('#dock-n') || {}).textContent;
    out.animationBefore = animBefore;
    out.animationAfter = getComputedStyle(card).animationName;
    out.motionNoPref = matchMedia('(prefers-reduced-motion: no-preference)').matches;
    out.motionReduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
    out.cardsGatedRule = styleHasRule('.cards:not([data-ready])');
    toggleItem(pickable.id);
    out.tickReset = !card.querySelector('.item[data-id="' + cssEscape(pickable.id) + '"] .tick.on');
    out.dockAfterReset = ($('#dock-n') || {}).textContent;

    setFilter('Cache');
    out.filterCards = cards.children.length;
    out.filterSub = ($('#list-sub') || {}).textContent;
    setFilter('');

    state.items.push(normalizeItem({
      id: 'xss:1', category: cat.id, category_label: '<img src=x onerror=alert(1)>',
      name: '<img src=x onerror=alert(1)>', path: '<b>p</b>', size: 1, tier: 'safe',
      tier_label: '<script>x</script>', selectable: true, safety: 'A'
    }));
    renderList();
    out.xssImgInjected = !!cards.querySelector('img');
    out.xssScriptInjected = !!cards.querySelector('script');
    state.items = state.items.filter(function (i) { return i.id !== 'xss:1'; });
    renderList();

    out.codeTextProtected = codeText({ code: 'PROTECTED' }, '');
    out.codeTextUnknown = codeText({ code: 'WHAT', error: '自带的兜底' }, '');
    out.viewport = window.innerWidth + 'x' + window.innerHeight;
    out.scrollWidth = document.documentElement.scrollWidth;
    out.noHorizontalOverflow = document.documentElement.scrollWidth <= window.innerWidth + 1;

    var exp = buildExportPayload();
    out.exportItems = exp.items.length;
    out.exportSelection = exp.selection.count;
    out.exportHasSummary = !!exp.summary && !!exp.summary.total_size_text;

    /* 入场动画的锁是在首帧后 420ms 才打上的，这里等它落地再读一次。 */
    setTimeout(function () {
      out.cardsReady = cards.getAttribute('data-ready');
      out.animationAfterReady = getComputedStyle(cards.querySelector('.card') || card).animationName;
      dumpSelfTest(out);
    }, 700);

    /* dry_run 与 execute 的参数一致性：把保留窗口设成 0、直删打开，走一次确认层。
       故意混一条会被拒绝的条目进去，用来说明确认层读的是 planned_count 而不是勾选数。 */
    setTimeout(function () {
      var plan = (state.mockRaw && state.mockRaw.offline && state.mockRaw.offline.plan) || {};
      var refusedIds = Object.keys(plan.refused || {});
      var ids = refusedIds.slice(0, 1).concat(
        state.items.filter(function (i) { return i.selectable; }).slice(0, 2).map(function (i) { return i.id; })
      );
      state.selected = {};
      ids.forEach(function (id) { state.selected[id] = true; });
      out.selectionCount = ids.length;
      state.settings.keepMinutes = 0;
      state.settings.direct = true;
      renderConfig();
      paintSelection();
      openConfirm();
      setTimeout(function () {
        out.dryRunPayload = state.confirmPayload
          ? { direct: state.confirmPayload.direct, keep_minutes: state.confirmPayload.keep_minutes, ids: state.confirmPayload.ids.length }
          : null;
        out.dryRunNumbers = state.dryRun
          ? {
              planned_count: state.dryRun.planned_count,
              planned_bytes: state.dryRun.planned_bytes,
              planned_text: state.dryRun.planned_text,
              refused_count: state.dryRun.refused_count
            }
          : null;
        out.dryRunActionMode = state.dryRun && state.dryRun.actions && state.dryRun.actions[0]
          ? state.dryRun.actions[0].mode : '';
        var title = document.querySelector('#dlg-title');
        out.sheetTitle = title ? title.textContent : '';
        out.sheetRows = document.querySelectorAll('.sheet-rows .srow').length;
        out.sheetHasRefusedRow = document.querySelector('.sheet-rows').textContent.indexOf('会拒绝') > -1;
        state.confirmOpen = false;
        renderOverlay();
        dumpSelfTest(out);

        /* 导出两条分支：有桥接走后端 export（只有 ok:true 才说成功），没桥接走浏览器下载。 */
        setTimeout(function () {
          var calls = [];
          var savedSource = state.source;
          window.pywebview = {
            api: {
              'export': function (p) {
                calls.push(p);
                return { ok: true, path: 'C:\\Users\\tester\\Downloads\\junkcleaner-20261205-201530.json', bytes: 2048 };
              }
            }
          };
          state.source = 'live';
          exportList();
          setTimeout(function () {
            out.bridgeExportCalls = calls.length;
            out.bridgeExportPayloadHasItems = !!(calls[0] && calls[0].payload && calls[0].payload.items && calls[0].payload.items.length);
            out.bridgeExportOkToast = $('#toast').textContent;

            window.pywebview.api['export'] = function () { return { ok: false, code: 'IO', error: '磁盘满了' }; };
            exportList();
            setTimeout(function () {
              out.bridgeExportFailToast = $('#toast').textContent;

              window.pywebview.api['export'] = function () { return { bytes: 4096 }; };
              exportList();
              setTimeout(function () {
                out.bridgeExportNoOkToast = $('#toast').textContent;

                /* 离线分支：把 <a>.click 换成探针，验证真的走了浏览器下载、提示词也没说假话。 */
                var realClick = HTMLAnchorElement.prototype.click;
                var clicked = null;
                HTMLAnchorElement.prototype.click = function () { clicked = { download: this.download, href: this.href }; };
                delete window.pywebview;
                state.source = 'mock';
                exportList();
                HTMLAnchorElement.prototype.click = realClick;
                state.source = savedSource;
                out.offlineExportClicked = !!clicked;
                out.offlineExportFileName = clicked ? clicked.download : '';
                out.offlineExportToast = $('#toast').textContent;
                dumpSelfTest(out);
              }, 30);
            }, 30);
          }, 30);
        }, 60);
      }, 150);
    }, 900);
    dumpSelfTest(out);
  }

  function styleHasRule(needle) {
    var found = false;
    for (var i = 0; i < document.styleSheets.length; i++) {
      var rules;
      try { rules = document.styleSheets[i].cssRules; } catch (e) { continue; }
      for (var j = 0; j < rules.length; j++) {
        var r = rules[j];
        if (!r.cssRules) continue;
        for (var k = 0; k < r.cssRules.length; k++) {
          if (String(r.cssRules[k].selectorText || '').indexOf(needle) === 0) found = true;
        }
      }
    }
    return found;
  }

  function dumpSelfTest(out) {
    var pre = document.getElementById('selftest-out');
    if (!pre) {
      pre = document.createElement('pre');
      pre.id = 'selftest-out';
      document.body.appendChild(pre);
    }
    pre.textContent = JSON.stringify(out, null, 1);
    document.body.setAttribute('data-selftest', JSON.stringify(out));
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', boot);
  else boot();
})();
