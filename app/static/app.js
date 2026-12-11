'use strict';

function todayStr() {
  const d = new Date();
  const p = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

function yesterdayStr() {
  const d = new Date();
  d.setDate(d.getDate() - 1);
  const p = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

const pcMql = window.matchMedia('(min-width: 900px)');
const isDesktop = () => pcMql.matches;

const state = {
  pinVerified: false,
  shutdownDone: false,
  session: null,
  network: null,
  showQr: false,
  activeTab: 'entry',       // entry | excel | receipts | ledger
  workerType: 'production', // production | loading
  groups: [],
  pinned: { production: [], loading: [] },

  entry: {
    production: {
      workDate: todayStr(),
      shift: '',
      machineModel: '',
      commonRemark: '',
      workers: new Set(),
      lines: {}, // productName -> { tonnage, remark, remarkOpen }
    },
    loading: {
      workDate: todayStr(),
      loadUnload: '装货',
      commonRemark: '',
      workers: new Set(),
      lines: {}, // productName -> { tonnage, remark, remarkOpen, loadUnload }
    },
  },
  onlyFilled: false,
  mobileWorkerEditorOpen: false,
  workerSearch: '',
  productSearch: '',

  excelParse: null,
  excelAllowSkipErrors: false,

  previewModal: null, // { source, items, selectedIds, counts, refreshing, submitting }
  jobs: [],
  jobsLoaded: false,
  resumeModal: null,  // { jobId, promotedCount, promoted, candidates, selectedIds, submitting }

  ledgerDate: todayStr(),
  ledgerShift: '',
  ledgerProduct: '',
  ledgerData: null,

  editModal: null,   // { batch, form, workerSearch, submitting }
  deleteModal: null, // { batch, submitting }
};

const appEl = document.getElementById('app');
const toastEl = document.getElementById('toast');
let toastTimer = null;

pcMql.addEventListener('change', () => {
  if (state.pinVerified && state.session && state.session.logged_in) {
    renderMain();
  }
});

function esc(v) {
  return String(v == null ? '' : v)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function maskPhone(phone) {
  const s = String(phone || '');
  if (/^\d{11}$/.test(s)) {
    return `${s.slice(0, 3)}****${s.slice(7)}`;
  }
  return s;
}

function roundHalfUpNum(num, decimals) {
  const factor = Math.pow(10, decimals);
  return Math.round((num + Number.EPSILON) * factor) / factor;
}

function roundHalfUp(num, decimals) {
  return roundHalfUpNum(num, decimals).toFixed(decimals);
}

function fmtMoney(v) {
  const n = Number(v);
  if (!Number.isFinite(n)) return '0.00';
  return roundHalfUpNum(n, 2).toLocaleString('zh-CN', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

function fmtTons(v) {
  const n = Number(v);
  return Number.isFinite(n) ? roundHalfUp(n, 4) : '0.0000';
}

function toast(msg, type = '') {
  const textEl = document.getElementById('toast-text');
  if (textEl) {
    textEl.textContent = msg;
  } else {
    toastEl.textContent = msg;
  }
  toastEl.className = 'toast show' + (type ? ' ' + type : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    toastEl.className = 'toast';
  }, 2400);
}

const ICONS = {
  logo: `<svg fill="none" stroke="currentColor" stroke-width="2.2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M9 5H7a2 2 0 00-2 2v12a2 2 0 002 2h10a2 2 0 002-2V7a2 2 0 00-2-2h-2M9 5a2 2 0 002 2h2a2 2 0 002-2M9 5a2 2 0 012-2h2a2 2 0 012 2m-6 9l2 2 4-4" /></svg>`,
  qr: `<svg fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M3 3h6v6H3V3zm12 0h6v6h-6V3zM3 15h6v6H3v-6zm12 0h2v2h-2v-2zm4 0h2v2h-2v-2zm-4 4h2v2h-2v-2zm4 0h2v2h-2v-2zm-2-2h2v2h-2v-2z" /></svg>`,
  search: `<svg fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M21 21l-4.35-4.35M17 11a6 6 0 11-12 0 6 6 0 0112 0z" /></svg>`,
  download: `<svg fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M4 16v2a2 2 0 002 2h12a2 2 0 002-2v-2M7 10l5 5 5-5M12 15V3" /></svg>`,
  upload: `<svg fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12" /></svg>`,
  warn: `<svg fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M12 9v2m0 4h.01M5.07 19h13.86c1.54 0 2.5-1.67 1.73-3L13.73 4c-.77-1.33-2.69-1.33-3.46 0L3.34 16c-.77 1.33.19 3 1.73 3z" /></svg>`,
  check: `<svg fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" d="M5 13l4 4L19 7" /></svg>`,
};

async function api(url, options = {}) {
  const headers = Object.assign({}, options.headers || {});
  if (options.body && typeof options.body === 'string') {
    headers['Content-Type'] = 'application/json';
  }
  const res = await fetch(url, {
    credentials: 'same-origin',
    cache: 'no-store',
    ...options,
    headers,
  });
  let data = null;
  try {
    data = await res.json();
  } catch (e) {}

  if (!res.ok) {
    const detail = data && data.detail;
    if (res.status === 401 && detail && detail.code === 'PIN_REQUIRED') {
      state.pinVerified = false;
      render();
      throw new Error(detail.message || '请输入本地访问口令');
    }
    if (res.status === 401 && detail && detail.code === 'UPSTREAM_AUTH_REQUIRED') {
      if (state.session) state.session.logged_in = false;
      render();
      throw new Error(detail.message || '请先登录工资系统');
    }
    const msg = typeof detail === 'string'
      ? detail
      : (detail && detail.message) || '请求失败';
    throw new Error(msg);
  }
  return data;
}

async function copyText(text, okMsg = '已复制局域网访问地址') {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      const inp = document.createElement('textarea');
      inp.value = text;
      document.body.appendChild(inp);
      inp.select();
      document.execCommand('copy');
      document.body.removeChild(inp);
    }
    toast(okMsg, 'ok');
  } catch (e) {
    toast('复制失败，请手动长按复制', 'err');
  }
}

async function boot() {
  try {
    const p = await api('/api/local/pin/status');
    state.pinVerified = !!p.verified;
    if (state.pinVerified) {
      await loadInitialData();
    }
  } catch (e) {
    toast(e.message, 'err');
  }
  render();
}

async function loadInitialData() {
  const [sess, net] = await Promise.all([
    api('/api/local/session?verify=1'),
    api('/api/local/network-info'),
  ]);
  state.session = sess;
  state.network = net;
  if (sess && sess.allow_types && sess.allow_types.length) {
    if (!sess.allow_types.includes(state.workerType)) {
      state.workerType = sess.allow_types[0];
    }
  }
  if (sess && sess.logged_in) {
    await loadLocalConfigs();
  }
}

async function loadLocalConfigs() {
  const [g, p, j] = await Promise.all([
    api('/api/local/groups'),
    api('/api/local/pinned'),
    api('/api/local/jobs'),
  ]);
  state.groups = g.groups || [];
  state.pinned = p || { production: [], loading: [] };
  state.jobs = j.jobs || [];
  state.jobsLoaded = true;
}

function render() {
  if (state.shutdownDone) {
    renderShutdownView();
    return;
  }
  if (!state.pinVerified) {
    renderPinGate();
    return;
  }
  if (!state.session || !state.session.logged_in) {
    renderLoginGate();
    return;
  }
  renderMain();
}

/* ==================== 认证视图 ==================== */

function renderShutdownView() {
  appEl.innerHTML = `<div class="auth-wrap">
    <div class="auth-head">
      <div class="auth-logo">${ICONS.logo}</div>
      <h1>后台服务已安全关闭</h1>
      <p>计件批量录入助手已退出，内存中的登录凭证已全部清空</p>
    </div>
    <div class="auth-card" style="text-align:center">
      <p style="margin:0 0 10px;font-size:14px;color:var(--ink-primary)">现在可以放心关闭本浏览器标签页。</p>
      <p style="margin:0;font-size:13px;color:var(--ink-secondary)">下次使用时，重新双击桌面或文件夹内的 <strong>计件批量录入助手.exe</strong> 即可。</p>
    </div>
  </div>`;
}

function renderPinGate() {
  appEl.innerHTML = `<div class="auth-wrap">
    <div class="auth-head">
      <div class="auth-logo">${ICONS.logo}</div>
      <h1>计件批量录入助手</h1>
      <p>请输入电脑端「手机扫码」弹窗中显示的 6 位访问口令</p>
    </div>
    <div class="auth-card">
      <form id="pin-form">
        <div class="auth-field">
          <label>访问口令</label>
          <input id="pin-input" class="auth-input" type="password" inputmode="numeric" autocomplete="one-time-code" placeholder="输入 4–6 位数字口令" />
        </div>
        <button class="auth-submit" type="submit">解锁进入</button>
      </form>
    </div>
  </div>`;
  document.getElementById('pin-form').addEventListener('submit', async e => {
    e.preventDefault();
    const pin = document.getElementById('pin-input').value.trim();
    if (!pin) return toast('请输入访问口令', 'err');
    try {
      await api('/api/local/pin/verify', {
        method: 'POST',
        body: JSON.stringify({ pin }),
      });
      state.pinVerified = true;
      await loadInitialData();
      render();
      toast('验证通过', 'ok');
    } catch (err) {
      toast(err.message, 'err');
    }
  });
}

function qrPinChipHTML(net) {
  if (!net || !net.access_pin) return '';
  return `<div class="qr-pin-chip">
    <span class="qr-pin-label">手机访问口令</span>
    <span class="qr-pin-val tnum">${esc(net.access_pin)}</span>
    <button type="button" class="qr-copy-btn" onclick="HelperApp.copyText('${esc(net.access_pin)}', '已复制 6 位访问口令')">复制</button>
  </div>`;
}

function inlineQrCardHTML(net) {
  const mdnsLine = net.show_mdns
    ? `<div class="qr-url-chip"><span>${esc(net.mdns_url)}</span><button type="button" class="qr-copy-btn" onclick="HelperApp.copyText('${esc(net.mdns_url)}')">复制</button></div>`
    : '';
  return `<div class="auth-card" style="margin-top:16px;text-align:center">
    <div class="qr-modal-title">手机扫码直连</div>
    <div class="qr-modal-sub">确保手机与本电脑连接同一 Wi-Fi</div>
    <div class="qr-img-wrap">${net.qr_svg || ''}</div>
    ${qrPinChipHTML(net)}
    <div class="qr-url-chip"><span>${esc(net.lan_url)}</span><button type="button" class="qr-copy-btn" onclick="HelperApp.copyText('${esc(net.lan_url)}')">复制</button></div>
    ${mdnsLine}
    <div style="font-size:12px;color:var(--ink-secondary);margin-top:6px">iPhone 用 Safari 打开后可「添加到主屏幕」</div>
  </div>`;
}

function qrModalHTML() {
  if (!state.showQr || !state.network) return '';
  const net = state.network;
  const mdnsLine = net.show_mdns
    ? `<div class="qr-url-chip"><span>${esc(net.mdns_url)}</span><button type="button" class="qr-copy-btn" onclick="HelperApp.copyText('${esc(net.mdns_url)}')">复制</button></div>`
    : '';
  return `<div id="qr-modal" class="qr-mask" onclick="if(event.target===this) HelperApp.toggleQr()">
    <div class="qr-modal-box">
      <div class="qr-modal-title">手机扫码直连</div>
      <div class="qr-modal-sub">${isDesktop() ? '确保手机与本电脑连接同一 Wi-Fi' : '连接公司同一 Wi-Fi 后用苹果相机扫描'}</div>
      <div class="qr-img-wrap">${net.qr_svg || ''}</div>
      ${qrPinChipHTML(net)}
      <div class="qr-url-chip">
        <span>${esc(net.lan_url)}</span>
        <button type="button" class="qr-copy-btn" onclick="HelperApp.copyText('${esc(net.lan_url)}')">复制</button>
      </div>
      ${mdnsLine}
      <button type="button" class="qr-done-btn" onclick="HelperApp.toggleQr()">${isDesktop() ? '完成' : '知道了'}</button>
    </div>
  </div>`;
}

function renderLoginGate() {
  const net = state.network;
  const isDemo = !!(net && net.demo_mode);
  const demoHint = isDemo
    ? `<div style="margin-bottom:14px;padding:10px 12px;border-radius:10px;background:#ecfdf5;border:1px solid #a7f3d0;color:#065f46;font-size:13px;line-height:1.5;">
        <strong>离线演示模式</strong>：内置模拟班组、产品单价与历史台账，输入任意手机号/密码即可登录体验（推荐 <code>13800138000</code> / <code>demo123</code>）。
      </div>`
    : '';
  appEl.innerHTML = `<div class="auth-wrap">
    <div class="auth-top-bar">
      <button type="button" class="pc-btn-exit" id="shutdown-app-btn-login" onclick="HelperApp.shutdownApp()" title="彻底关闭后台服务">退出助手</button>
    </div>
    <div class="auth-head">
      <div class="auth-logo">${ICONS.logo}</div>
      <h1>登录工资系统</h1>
      <p>电脑或手机任一端登录后，另一端直接共享</p>
    </div>
    <div class="auth-card">
      ${demoHint}
      <form id="login-form">
        <div class="auth-field">
          <label>手机号</label>
          <input id="login-phone" class="auth-input" type="tel" inputmode="numeric" placeholder="${isDemo ? '演示账号：13800138000' : '请输入手机号'}" value="${isDemo ? '13800138000' : ''}" />
        </div>
        <div class="auth-field">
          <label>密码</label>
          <input id="login-password" class="auth-input" type="password" placeholder="${isDemo ? '演示密码：demo123' : '请输入密码'}" value="${isDemo ? 'demo123' : ''}" />
        </div>
        <button id="login-btn" class="auth-submit" type="submit">登录并同步单价</button>
      </form>
    </div>
    ${net ? inlineQrCardHTML(net) : ''}
  </div>`;

  document.getElementById('login-form').addEventListener('submit', async e => {
    e.preventDefault();
    const phone = document.getElementById('login-phone').value.trim();
    const password = document.getElementById('login-password').value;
    if (!phone || !password) return toast('请输入手机号和密码', 'err');
    const btn = document.getElementById('login-btn');
    btn.disabled = true;
    btn.textContent = '登录中…';
    try {
      const sess = await api('/api/local/auth/login', {
        method: 'POST',
        body: JSON.stringify({ phone, password }),
      });
      state.session = sess;
      if (sess.allow_types && sess.allow_types.length) {
        state.workerType = sess.allow_types[0];
      }
      await loadLocalConfigs();
      render();
      toast('已登录并同步最新单价', 'ok');
    } catch (err) {
      toast(err.message, 'err');
      btn.disabled = false;
      btn.textContent = '登录并同步单价';
    }
  });
}

/* ==================== 数据辅助 ==================== */

function currentDraft() {
  return state.entry[state.workerType];
}

function productsFor(wt) {
  return (state.session && state.session.products && state.session.products[wt]) || [];
}

function sortedProductsFor(wt) {
  const allProds = productsFor(wt);
  const pinnedSet = new Set(state.pinned[wt] || []);
  return allProds.slice().sort((a, b) => {
    const ap = pinnedSet.has(a.name) ? 0 : 1;
    const bp = pinnedSet.has(b.name) ? 0 : 1;
    return ap - bp;
  });
}

function getFilteredProducts() {
  const wt = state.workerType;
  const draft = currentDraft();
  const pq = state.productSearch.trim().toLowerCase();
  return sortedProductsFor(wt).filter(p => {
    if (pq && !p.name.toLowerCase().includes(pq)) return false;
    if (state.onlyFilled) {
      const line = draft.lines[p.name];
      if (!line || !(Number(line.tonnage) > 0)) return false;
    }
    return true;
  });
}

function getFilledEntryItems() {
  const wt = state.workerType;
  const draft = state.entry[wt];
  const prods = productsFor(wt);
  const out = [];
  prods.forEach(p => {
    const line = draft.lines[p.name];
    if (!line) return;
    const tons = Number(line.tonnage);
    if (Number.isFinite(tons) && tons > 0) {
      out.push({
        product: p.name,
        unitPrice: Number(p.unit_price),
        tonnage: tons,
        remark: line.remark || '',
        loadUnload: wt === 'loading' ? (line.loadUnload || draft.loadUnload) : '',
      });
    }
  });
  return out;
}

function countUnresolvedJobs() {
  return (state.jobs || []).filter(j =>
    j.status === 'needs_verification' || j.status === 'partial' || j.status === 'pending'
  ).length;
}

/* ==================== 主视图路由（PC >=900px / 手机 <900px） ==================== */

function renderMain() {
  if (isDesktop()) {
    renderDesktopMain();
  } else {
    renderMobileMain();
  }
  bindActiveTabEvents();
  if (state.previewModal) bindPreviewModalEvents();
  if (state.resumeModal) bindResumeModalEvents();
  if (state.editModal) bindEditModalEvents();
}

function bindActiveTabEvents() {
  if (state.activeTab === 'entry') {
    bindEntryEvents();
    updateLiveTotals();
  } else if (state.activeTab === 'excel') {
    bindExcelEvents();
  } else if (state.activeTab === 'receipts') {
    if (!state.jobsLoaded) loadJobs();
  } else if (state.activeTab === 'ledger') {
    bindLedgerEvents();
    if (!state.ledgerData) loadLedger();
  }
}

/* ==================== 桌面端渲染 (>= 900px, 对齐 pc.html) ==================== */

function renderDesktopMain() {
  const sess = state.session;
  const user = sess.user || {};
  const pendingCnt = countUnresolvedJobs();
  const pendingBadge = pendingCnt > 0
    ? `<span class="pc-pending-badge tnum">${pendingCnt}</span>`
    : '';

  const navbar = `<header class="pc-header">
    <div class="pc-header-inner">
      <div class="pc-brand">
        <div class="pc-brand-icon">${ICONS.logo}</div>
        <div>
          <span class="pc-brand-title">计件批量录入助手</span>
          <span class="pc-brand-sub">${state.network && state.network.demo_mode ? '离线演示模式' : '轻量级工作台'}</span>
        </div>
      </div>

      <nav class="pc-nav">
        <button type="button" class="pc-nav-tab ${state.activeTab === 'entry' ? 'active' : ''}" onclick="HelperApp.switchTab('entry')">
          <span>填数录入</span><span class="pc-nav-indicator"></span>
        </button>
        <button type="button" class="pc-nav-tab ${state.activeTab === 'excel' ? 'active' : ''}" onclick="HelperApp.switchTab('excel')">
          <span>Excel 导入</span><span class="pc-nav-indicator"></span>
        </button>
        <button type="button" class="pc-nav-tab ${state.activeTab === 'receipts' ? 'active' : ''}" onclick="HelperApp.switchTab('receipts')">
          <span>提交与续传</span>${pendingBadge}<span class="pc-nav-indicator"></span>
        </button>
        <button type="button" class="pc-nav-tab ${state.activeTab === 'ledger' ? 'active' : ''}" onclick="HelperApp.switchTab('ledger')">
          <span>当日查账</span><span class="pc-nav-indicator"></span>
        </button>
      </nav>

      <div class="pc-header-right">
        <div class="pc-user-chip tnum">
          <span class="pc-user-dot"></span>
          <span>${esc(maskPhone(user.phone || ''))} · ${esc(sess.role_label || '')}</span>
        </div>
        <button type="button" class="pc-btn-outline" onclick="HelperApp.toggleQr()">
          ${ICONS.qr}<span>手机扫码</span>
        </button>
        <button type="button" class="pc-btn-outline" onclick="HelperApp.refreshOptions()">刷新单价</button>
        <button type="button" class="pc-btn-logout" onclick="HelperApp.logout()">退出登录</button>
        <button type="button" class="pc-btn-exit" id="shutdown-app-btn" onclick="HelperApp.shutdownApp()" title="彻底关闭后台服务">退出助手</button>
      </div>
    </div>
  </header>`;

  let pageBody = '';
  if (state.activeTab === 'entry') pageBody = desktopEntryHTML();
  else if (state.activeTab === 'excel') pageBody = desktopExcelHTML();
  else if (state.activeTab === 'receipts') pageBody = desktopJobsHTML();
  else pageBody = desktopLedgerHTML();

  const modals = qrModalHTML()
    + (state.previewModal ? desktopPreviewModalHTML() : '')
    + (state.resumeModal ? desktopResumeModalHTML() : '')
    + (state.editModal ? editModalHTML(true) : '')
    + (state.deleteModal ? deleteModalHTML() : '');

  appEl.innerHTML = `${navbar}<main class="pc-main">${pageBody}</main>${modals}`;
}

function desktopEntryHTML() {
  const sess = state.session;
  const wt = state.workerType;
  const draft = currentDraft();
  const allow = sess.allow_types || ['production', 'loading'];
  const opts = sess.options || {};
  const prodCount = productsFor('production').length;
  const loadCount = productsFor('loading').length;

  const segHTML = allow.length > 1
    ? `<div class="pc-seg tnum">
        <button type="button" class="${wt === 'production' ? 'active' : ''}" onclick="HelperApp.switchWorkerType('production')">生产工 (${prodCount})</button>
        <button type="button" class="${wt === 'loading' ? 'active' : ''}" onclick="HelperApp.switchWorkerType('loading')">装卸工 (${loadCount})</button>
      </div>`
    : '';

  const shiftOpts = ['<option value="">请选择班次</option>']
    .concat((opts.shifts || []).map(s => `<option value="${esc(s)}"${draft.shift === s ? ' selected' : ''}>${esc(s)}</option>`)).join('');
  const machineOpts = ['<option value="">不限 / 留空</option>']
    .concat((opts.machine_models || []).map(m => `<option value="${esc(m)}"${draft.machineModel === m ? ' selected' : ''}>${esc(m)}</option>`)).join('');

  const typeSpecificFields = wt === 'production'
    ? `<div class="pc-grid-2">
        <div class="pc-field" style="margin-bottom:0">
          <label>班次 *</label>
          <select class="pc-input" id="entry-shift">${shiftOpts}</select>
        </div>
        <div class="pc-field" style="margin-bottom:0">
          <label>机子型号</label>
          <select class="pc-input" id="entry-machine">${machineOpts}</select>
        </div>
      </div>`
    : `<div class="pc-field">
        <label>默认作业</label>
        <div class="pc-op-seg">
          <button type="button" class="${draft.loadUnload === '装货' ? 'active' : ''}" onclick="HelperApp.setDefaultLoadUnload('装货')">装货</button>
          <button type="button" class="${draft.loadUnload === '卸货' ? 'active' : ''}" onclick="HelperApp.setDefaultLoadUnload('卸货')">卸货</button>
        </div>
      </div>`;

  const groupsHTML = state.groups.length
    ? `<div class="pc-groups-bar">${state.groups.map(g => `<span class="pc-group-chip tnum">
        <button type="button" onclick="HelperApp.applyGroup('${esc(g.id)}')">${esc(g.name)} (${(g.worker_names || []).length})</button>
        <button type="button" class="del-x" title="删除班组" onclick="HelperApp.deleteGroup('${esc(g.id)}')">×</button>
      </span>`).join('')}</div>`
    : '';

  const filledCount = getFilledEntryItems().length;

  return `<div class="pc-workbench">
    <aside class="pc-sidebar">
      ${segHTML}

      <div class="pc-card">
        <div class="pc-card-head">
          <h2 class="pc-card-title">公共信息</h2>
          <div style="display:flex;gap:6px">
            <button type="button" class="pc-chip-btn ${draft.workDate === todayStr() ? 'soft-brand' : ''}" onclick="HelperApp.setEntryDate('${todayStr()}')">今天</button>
            <button type="button" class="pc-chip-btn muted ${draft.workDate === yesterdayStr() ? 'soft-brand' : ''}" onclick="HelperApp.setEntryDate('${yesterdayStr()}')">昨天</button>
          </div>
        </div>
        <div class="pc-field">
          <label>工作日期 *</label>
          <input class="pc-input tnum" type="date" id="entry-date" value="${esc(draft.workDate)}" />
        </div>
        ${typeSpecificFields}
        <div class="pc-field" style="margin-top:12px">
          <label>公共备注</label>
          <input class="pc-input" id="entry-common-remark" type="text" value="${esc(draft.commonRemark)}" placeholder="选填，如：早班" />
        </div>
      </div>

      <div class="pc-card">
        <div class="pc-card-head" style="margin-bottom:10px">
          <div style="display:flex;align-items:center;gap:8px">
            <h2 class="pc-card-title">参与工人</h2>
            <span id="worker-count-badge" class="pc-count-pill tnum">已选 ${draft.workers.size} 人</span>
          </div>
          <div style="display:flex;gap:4px">
            <button type="button" class="pc-chip-btn soft-brand" onclick="HelperApp.saveCurrentGroup()">存为班组</button>
            <button type="button" class="pc-chip-btn ghost" onclick="HelperApp.clearWorkers()">清空</button>
          </div>
        </div>
        ${groupsHTML}
        <div class="pc-search-wrap">
          ${ICONS.search}
          <input class="pc-search-input" id="worker-search" type="search" placeholder="搜索工人姓名" value="${esc(state.workerSearch)}" />
        </div>
        <div class="pc-worker-grid" id="worker-chips">${workerChipsHTML('pc-worker-chip', false)}</div>
      </div>
    </aside>

    <section class="pc-table-panel">
      <div class="pc-table-toolbar">
        <div class="pc-toolbar-search">
          ${ICONS.search}
          <input id="product-search" type="search" placeholder="搜索产品名称" value="${esc(state.productSearch)}" />
        </div>
        <div style="display:flex;align-items:center;gap:8px">
          <button type="button" class="pc-filter-btn tnum ${state.onlyFilled ? 'active' : ''}" id="only-filled-btn" onclick="HelperApp.toggleOnlyFilled()">仅看已填 (${filledCount})</button>
          <button type="button" class="pc-clear-btn" onclick="HelperApp.clearLines()">清空数字</button>
        </div>
      </div>

      <div class="pc-table-scroll">
        <table class="pc-ledger">
          <thead>
            <tr>
              <th style="width:48px;text-align:center">置顶</th>
              <th>产品名称</th>
              <th style="width:112px;text-align:right">系统单价</th>
              ${wt === 'loading' ? '<th style="width:96px;text-align:center">作业类型</th>' : ''}
              <th style="width:128px;text-align:right">数量 / 吨</th>
              <th style="width:112px;text-align:right">小计</th>
              <th style="width:200px">单行备注</th>
            </tr>
          </thead>
          <tbody id="ledger-tbody">${desktopTableRowsHTML()}</tbody>
        </table>
      </div>

      <div class="pc-table-footer">
        <div class="pc-sum-stats tnum">
          <span>已填 <strong id="sum-items">0</strong> 项</span>
          <span style="color:var(--hairline)">·</span>
          <span>总吨数 <strong id="sum-tons">0.0000</strong> 吨</span>
          <span style="color:var(--hairline)">·</span>
          <span>总工资 <strong class="pc-sum-wage" id="sum-wage">¥0.00</strong></span>
          <span style="color:var(--hairline)">|</span>
          <span style="color:var(--ink-secondary)" id="sum-avg">请先在左侧选择参与工人</span>
        </div>
        <button type="button" class="pc-cta-btn tnum" id="preview-btn" onclick="HelperApp.previewWebEntry()">预览查重 (0条)</button>
      </div>
    </section>
  </div>`;
}

function desktopTableRowsHTML() {
  const wt = state.workerType;
  const draft = currentDraft();
  const pinnedSet = new Set(state.pinned[wt] || []);
  const list = getFilteredProducts();
  if (!list.length) {
    return `<tr><td colspan="${wt === 'loading' ? 7 : 6}" class="empty-box">暂无匹配产品</td></tr>`;
  }
  return list.map(p => {
    const isPinned = pinnedSet.has(p.name);
    const line = draft.lines[p.name] || { tonnage: '', remark: '', loadUnload: '' };
    const tons = Number(line.tonnage);
    const isFilled = Number.isFinite(tons) && tons > 0;
    const sub = isFilled ? `¥${fmtMoney(roundHalfUpNum(tons * Number(p.unit_price), 2))}` : '--';
    const effectiveLu = wt === 'loading' ? (line.loadUnload || draft.loadUnload) : '';
    const opCell = wt === 'loading'
      ? `<td style="text-align:center"><button type="button" class="pc-op-pill ${effectiveLu === '卸货' ? 'unload' : ''}" data-op-prod="${esc(p.name)}">${esc(effectiveLu)}</button></td>`
      : '';
    return `<tr class="${isFilled ? 'filled' : ''}" data-row-prod="${esc(p.name)}">
      <td style="text-align:center"><button type="button" class="pc-star ${isPinned ? 'pinned' : ''}" data-star-prod="${esc(p.name)}" title="置顶">${isPinned ? '★' : '☆'}</button></td>
      <td style="font-weight:500">${esc(p.name)}</td>
      <td class="tnum" style="text-align:right;color:var(--ink-secondary)">¥${fmtMoney(p.unit_price)}</td>
      ${opCell}
      <td style="text-align:right">
        <input class="pc-qty-input tnum ton-input ${isFilled ? 'filled' : ''}" type="number" step="any" min="0" inputmode="decimal" data-prod="${esc(p.name)}" data-price="${p.unit_price}" placeholder="0" value="${esc(line.tonnage || '')}" />
      </td>
      <td class="pc-sub-cell tnum sub-cell ${isFilled ? 'filled' : ''}">${sub}</td>
      <td>
        <input class="pc-remark-input remark-input" type="text" data-prod="${esc(p.name)}" placeholder="选填" value="${esc(line.remark || '')}" />
      </td>
    </tr>`;
  }).join('');
}

function desktopExcelHTML() {
  const parsed = state.excelParse;
  let tableSection = '';
  if (parsed) {
    const canDirectly = parsed.error_count === 0 && parsed.valid_count > 0;
    const canWithSkip = parsed.error_count > 0 && parsed.valid_count > 0 && state.excelAllowSkipErrors;
    const allowPreview = canDirectly || canWithSkip;

    const skipControl = parsed.error_count > 0 && parsed.valid_count > 0
      ? `<label style="display:inline-flex;align-items:center;gap:8px;font-size:13px;cursor:pointer;user-select:none">
          <input id="excel-skip-err" class="chk" type="checkbox" ${state.excelAllowSkipErrors ? 'checked' : ''} />
          <span>仅保留有效行</span>
        </label>`
      : '';

    const rowsHTML = parsed.rows.map(r => {
      const isErr = !r.valid;
      const dateStr = isErr ? (r.raw.work_date || '-') : r.preview.work_date;
      const metaStr = isErr
        ? (r.worker_type === 'production'
          ? `${r.raw.shift || ''}${r.raw.machine_model ? ' · ' + r.raw.machine_model : ''}`
          : (r.raw.load_unload || '-'))
        : (r.worker_type === 'production'
          ? `${r.preview.shift}${r.preview.machine_model ? ' · ' + r.preview.machine_model : ''}`
          : r.preview.load_unload);
      const workStr = isErr ? (r.raw.worker_names || '-') : r.preview.worker_names.join('、');
      const prodStr = isErr ? (r.raw.product || '-') : r.preview.product;
      const qtyStr = isErr ? (r.raw.tonnage || '-') : fmtTons(r.preview.tonnage);
      const wageStr = isErr ? '--' : `¥${fmtMoney(r.preview.total_wage)}`;
      const statusCell = isErr
        ? `<div style="color:var(--red);font-size:12px">${(r.errors || []).map(e => `<div>· ${esc(e)}</div>`).join('')}</div>`
        : `<span class="pill-badge new">通过</span>${(r.warnings && r.warnings.length) ? ` <span style="color:var(--amber);font-size:12px;margin-left:6px">${esc(r.warnings.join('；'))}</span>` : ''}`;

      return `<tr class="${isErr ? 'err-row' : ''}">
        <td style="color:${isErr ? '#B91C1C' : 'var(--ink-secondary)'};font-weight:${isErr ? '500' : '400'}">${esc(r.sheet)} #${r.row_num}</td>
        <td>${esc(dateStr)}</td>
        <td>${esc(metaStr)}</td>
        <td style="color:${isErr ? '#B91C1C' : 'inherit'}">${esc(workStr)}</td>
        <td style="font-weight:500;color:${isErr ? '#B91C1C' : 'inherit'}">${esc(prodStr)}</td>
        <td class="tnum" style="text-align:right">${esc(qtyStr)}</td>
        <td class="pc-sub-cell tnum ${isErr ? '' : 'filled'}">${wageStr}</td>
        <td>${statusCell}</td>
      </tr>`;
    }).join('');

    tableSection = `<div class="pc-table-panel">
      <div class="pc-table-toolbar">
        <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
          <h3 style="margin:0;font-size:14px;font-weight:600">校验结果</h3>
          <span class="pill-badge new tnum">通过 ${parsed.valid_count} 条</span>
          ${parsed.error_count > 0 ? `<span class="pill-badge dup tnum">错误 ${parsed.error_count} 条</span>` : ''}
          <span class="tnum" style="font-size:12px;color:var(--ink-secondary)">有效合计 ${esc(parsed.valid_summary.total_tonnage)} 吨 / ¥${fmtMoney(parsed.valid_summary.total_wage)}</span>
        </div>
        <div style="display:flex;align-items:center;gap:16px">
          ${skipControl}
          <button type="button" class="pc-cta-btn tnum" style="height:36px;padding:0 16px;font-size:13px;border-radius:8px" id="excel-preview-btn" ${allowPreview ? '' : 'disabled'} onclick="HelperApp.previewExcel()">预览查重 (${parsed.valid_count}条)</button>
        </div>
      </div>
      <div class="pc-table-scroll">
        <table class="pc-ledger">
          <thead>
            <tr>
              <th>工作表/行</th>
              <th>日期</th>
              <th>班次 / 作业</th>
              <th>工人名单</th>
              <th>产品名称</th>
              <th style="text-align:right">数量</th>
              <th style="text-align:right">总工资</th>
              <th>校验状态</th>
            </tr>
          </thead>
          <tbody class="tnum">${rowsHTML || '<tr><td colspan="8" class="empty-box">无数据行</td></tr>'}</tbody>
        </table>
      </div>
    </div>`;
  }

  return `<div class="pc-stack">
    <div class="pc-card" style="padding:20px">
      <div style="display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:16px;margin-bottom:16px">
        <div>
          <h2 style="margin:0;font-size:16px;font-weight:600">Excel 批量导入</h2>
          <p style="margin:4px 0 0;font-size:13px;color:var(--ink-secondary)">下载最新动态模板填写后拖入下方，支持「生产工录入」「装卸工录入」双表校验</p>
        </div>
        <button type="button" class="pc-btn-soft-brand" onclick="HelperApp.downloadTemplate()">
          ${ICONS.download}<span>下载最新模板 (.xlsx)</span>
        </button>
      </div>
      <div id="excel-drop" class="pc-drop-zone">
        <div class="pc-drop-icon">${ICONS.upload}</div>
        <div style="font-size:14px;font-weight:500;color:var(--ink-primary)">将 .xlsx 文件拖拽至此，或点击选择文件</div>
        <div style="font-size:12px;color:var(--ink-secondary);margin-top:4px">多人姓名可用顿号或逗号分隔</div>
        <input id="excel-file" type="file" accept=".xlsx" style="display:none" />
      </div>
    </div>
    ${tableSection}
  </div>`;
}

function desktopJobsHTML() {
  const headerBar = `<div style="display:flex;align-items:center;justify-content:space-between">
    <div>
      <h2 style="margin:0;font-size:16px;font-weight:600">提交记录与断点续传</h2>
      <p style="margin:4px 0 0;font-size:13px;color:var(--ink-secondary)">异常中断或待核实任务支持先查原站再补发，已成功记录永不重复提交</p>
    </div>
    <button type="button" class="pc-btn-outline" style="height:36px" onclick="HelperApp.reloadJobs()">刷新列表</button>
  </div>`;

  if (!state.jobsLoaded) {
    return `<div class="pc-stack">${headerBar}<div class="pc-card"><div class="empty-box">正在加载提交记录…</div></div></div>`;
  }
  if (!state.jobs.length) {
    return `<div class="pc-stack">${headerBar}<div class="pc-card"><div class="empty-box">暂无提交记录</div></div></div>`;
  }

  const cards = state.jobs.map(job => {
    const items = job.items || [];
    const cnt = { success: 0, unknown: 0, failed: 0, pending: 0, skipped: 0 };
    items.forEach(it => { if (cnt[it.status] !== undefined) cnt[it.status] += 1; });
    const unresolved = (cnt.unknown + cnt.failed + cnt.pending) > 0;
    const jobBadge = {
      completed: '<span class="pill-badge new">已完成</span>',
      needs_verification: '<span class="pill-badge warn-soft">待核实</span>',
      partial: '<span class="pill-badge dup">部分成功</span>',
      pending: '<span class="pill-badge muted">待提交</span>',
      running: '<span class="pill-badge warn-soft">进行中</span>',
    }[job.status] || '<span class="pill-badge muted">待处理</span>';

    const actionEl = unresolved
      ? `<button type="button" class="pc-cta-btn" style="height:36px;padding:0 16px;font-size:13px;border-radius:10px" onclick="HelperApp.startCheckResume('${esc(job.job_id)}')">先查后补续传</button>`
      : '<span style="font-size:12px;color:var(--ink-secondary)">已核销，禁止重提</span>';

    const recBanner = renderReconAlertHTML(job.reconciliation);
    const rows = items.map(it => {
      const p = it.preview;
      const st = itemStatusMeta(it.status);
      return `<tr class="${it.status === 'unknown' ? 'err-row' : ''}" style="${it.status === 'unknown' ? 'background:rgba(255,251,235,0.55)' : ''}">
        <td style="color:var(--ink-muted)">#${it.index}</td>
        <td>${esc(p.work_date)}</td>
        <td style="font-weight:500">${esc(p.product)}</td>
        <td class="tnum" style="text-align:right">${fmtTons(p.tonnage)}</td>
        <td class="pc-sub-cell tnum ${it.status === 'success' ? 'filled' : ''}" style="color:${it.status === 'success' ? 'var(--brand)' : 'var(--ink-primary)'}">¥${fmtMoney(p.total_wage)}</td>
        <td style="font-family:ui-monospace,monospace;font-size:12px;color:var(--ink-secondary)">${it.batch_id ? '#' + esc(it.batch_id.slice(0, 8)) : '--'}</td>
        <td><span class="pill-badge ${st.cls}">${st.text}</span>${it.error ? ` <span style="color:var(--red);font-size:12px;margin-left:6px">${esc(it.error)}</span>` : ''}</td>
      </tr>`;
    }).join('');

    return `<div class="pc-table-panel">
      <div style="padding:16px 20px;border-bottom:1px solid var(--hairline);display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px">
        <div style="display:flex;flex-wrap:wrap;align-items:center;gap:10px">
          <span class="tnum" style="font-size:15px;font-weight:600">任务 #${esc(job.job_id.slice(0, 8))}</span>
          ${jobBadge}
          <span class="tnum" style="font-size:13px;color:var(--ink-secondary)">${esc(job.created_at)} · 来源：${job.source === 'excel' ? 'Excel 导入' : '网页填数'}</span>
        </div>
        <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap">
          <span class="tnum" style="font-size:13px;color:var(--ink-secondary)">成功 ${cnt.success} · 待核实 ${cnt.unknown} · 失败 ${cnt.failed} · 跳过 ${cnt.skipped}</span>
          ${actionEl}
        </div>
      </div>
      ${recBanner ? `<div style="padding:14px 20px 0">${recBanner}</div>` : ''}
      <div class="pc-table-scroll" style="margin-top:12px">
        <table class="pc-ledger">
          <thead>
            <tr>
              <th style="width:64px">序号</th>
              <th style="width:112px">日期</th>
              <th>产品名称</th>
              <th style="width:112px;text-align:right">数量</th>
              <th style="width:112px;text-align:right">总工资</th>
              <th style="width:120px">原站单号</th>
              <th style="width:220px">状态与说明</th>
            </tr>
          </thead>
          <tbody class="tnum">${rows}</tbody>
        </table>
      </div>
    </div>`;
  }).join('');

  return `<div class="pc-stack">${headerBar}${cards}</div>`;
}

function desktopLedgerHTML() {
  const opts = (state.session && state.session.options) || {};
  const prods = (state.session && state.session.products) || {};
  const allProdNames = Array.from(new Set((prods.production || []).concat(prods.loading || []).map(p => p.name)));
  const shiftOpts = ['<option value="">全部班次</option>']
    .concat((opts.shifts || []).map(s => `<option value="${esc(s)}"${state.ledgerShift === s ? ' selected' : ''}>${esc(s)}</option>`)).join('');
  const prodOpts = ['<option value="">全部产品</option>']
    .concat(allProdNames.map(p => `<option value="${esc(p)}"${state.ledgerProduct === p ? ' selected' : ''}>${esc(p)}</option>`)).join('');

  let dataPart = '<div class="pc-card"><div class="empty-box">点击「查询」加载当日账目</div></div>';
  if (state.ledgerData) {
    const { batches = [], summary = {} } = state.ledgerData;
    const sumRows = (summary.products || []).map(p => `<div class="pc-div-item tnum">
      <div style="min-width:0">
        <div style="font-size:14px;font-weight:500">${esc(p.product)}</div>
        <div style="font-size:12px;color:var(--ink-secondary);margin-top:2px">${esc(p.type_label)} · ${fmtTons(p.tonnage)} 吨</div>
      </div>
      <div style="font-size:14px;font-weight:600;flex-shrink:0">¥${fmtMoney(p.wage)}</div>
    </div>`).join('');

    const batchRows = batches.map(b => {
      const pname = b.production_product || b.loading_product || '';
      const info = b.worker_type === 'production'
        ? `${b.shift || ''}${b.machine_model ? ' · ' + b.machine_model : ''}`
        : `${b.load_unload || ''}`;
      const perWage = b.worker_count > 0 ? roundHalfUpNum(Number(b.total_wage) / b.worker_count, 2) : 0;
      const actCell = b.batch_id
        ? `<div class="pc-act-wrap">
            <button type="button" class="pc-act-btn edit" onclick="HelperApp.openEditRecord('${esc(b.batch_id)}')">编辑</button>
            <button type="button" class="pc-act-btn del" onclick="HelperApp.openDeleteRecord('${esc(b.batch_id)}')">删除</button>
          </div>`
        : '<span style="color:var(--ink-muted)">--</span>';
      return `<tr>
        <td style="color:var(--ink-secondary);white-space:nowrap">${esc(b.work_date)}</td>
        <td style="font-weight:500">${esc(pname)}</td>
        <td style="color:var(--ink-secondary)">${esc(info)}</td>
        <td style="color:var(--ink-secondary)">${esc((b.worker_names || []).join('、'))}</td>
        <td class="tnum" style="text-align:right">${b.worker_count}</td>
        <td class="tnum" style="text-align:right">${fmtTons(b.total_tonnage)}</td>
        <td class="tnum" style="text-align:right;font-weight:600;color:var(--brand)">¥${fmtMoney(b.total_wage)}</td>
        <td class="tnum" style="text-align:right;color:var(--ink-secondary)">¥${fmtMoney(perWage)}</td>
        <td style="text-align:right;white-space:nowrap">${actCell}</td>
      </tr>`;
    }).join('');

    dataPart = `<div class="pc-kpi-row tnum">
      <div class="pc-kpi-card">
        <div class="pc-kpi-label">当日总工资</div>
        <div class="pc-kpi-num brand">¥${fmtMoney(summary.total_wage)}</div>
        <div class="pc-kpi-sub">统计日期：${esc(state.ledgerDate)}</div>
      </div>
      <div class="pc-kpi-card">
        <div class="pc-kpi-label">当日总吨数</div>
        <div class="pc-kpi-num">${fmtTons(summary.total_tonnage)} <span class="pc-kpi-unit">吨</span></div>
        <div class="pc-kpi-sub">含全部生产工与装卸工</div>
      </div>
      <div class="pc-kpi-card">
        <div class="pc-kpi-label">有效记录</div>
        <div class="pc-kpi-num">${batches.length} <span class="pc-kpi-unit">笔</span></div>
        <div class="pc-kpi-sub">已与原系统实时同步</div>
      </div>
    </div>

    <div class="pc-ledger-grid">
      <div class="pc-table-panel">
        <div style="padding:14px 20px;border-bottom:1px solid var(--hairline)">
          <h3 style="margin:0;font-size:14px;font-weight:600">产品合计</h3>
        </div>
        <div>${sumRows || '<div class="empty-box">当日暂无汇总</div>'}</div>
      </div>

      <div class="pc-table-panel">
        <div style="padding:14px 20px;border-bottom:1px solid var(--hairline);display:flex;align-items:center;justify-content:space-between">
          <h3 style="margin:0;font-size:14px;font-weight:600">批次明细</h3>
          <span class="tnum" style="font-size:12px;color:var(--ink-secondary)">${esc(state.ledgerDate)} · 共 ${batches.length} 笔</span>
        </div>
        <div class="pc-table-scroll">
          <table class="pc-ledger compact">
            <thead>
              <tr>
                <th>日期</th>
                <th>产品名称</th>
                <th>班次 / 机台</th>
                <th>工人</th>
                <th style="text-align:right">人数</th>
                <th style="text-align:right">吨数</th>
                <th style="text-align:right">总工资</th>
                <th style="text-align:right">人均</th>
                <th style="text-align:right">操作</th>
              </tr>
            </thead>
            <tbody class="tnum">${batchRows || '<tr><td colspan="9" class="empty-box">当日暂无记录</td></tr>'}</tbody>
          </table>
        </div>
      </div>
    </div>`;
  }

  return `<div class="pc-stack">
    <div class="pc-card" style="padding:14px 20px;display:flex;flex-wrap:wrap;align-items:center;justify-content:space-between;gap:12px">
      <div style="display:flex;flex-wrap:wrap;align-items:center;gap:10px">
        <input class="pc-input tnum" id="ledger-date" type="date" value="${esc(state.ledgerDate)}" style="width:154px" />
        <button type="button" class="pc-btn-outline ${state.ledgerDate === todayStr() ? 'active' : ''}" style="height:36px;${state.ledgerDate === todayStr() ? 'background:var(--brand-light);border-color:transparent;color:var(--brand);font-weight:600' : ''}" onclick="HelperApp.setLedgerDate('${todayStr()}')">今天</button>
        <button type="button" class="pc-btn-outline ${state.ledgerDate === yesterdayStr() ? 'active' : ''}" style="height:36px;${state.ledgerDate === yesterdayStr() ? 'background:var(--brand-light);border-color:transparent;color:var(--brand);font-weight:600' : ''}" onclick="HelperApp.setLedgerDate('${yesterdayStr()}')">昨天</button>
        <select class="pc-input" id="ledger-shift" style="width:136px">${shiftOpts}</select>
        <select class="pc-input" id="ledger-prod" style="width:176px">${prodOpts}</select>
      </div>
      <button type="button" class="pc-cta-btn" style="height:36px;padding:0 18px;font-size:13px;border-radius:8px" onclick="HelperApp.queryLedger()">查询</button>
    </div>
    ${dataPart}
  </div>`;
}

/* ==================== 手机端渲染 (< 900px, 对齐 code_artifact.html) ==================== */

function renderMobileMain() {
  const sess = state.session;
  const user = sess.user || {};
  const pendingCnt = countUnresolvedJobs();
  const jobLabel = pendingCnt > 0 ? `续传(${pendingCnt})` : '提交续传';

  const header = `<header class="m-header">
    <div class="m-header-top">
      <div class="m-brand-wrap">
        <h1 class="m-brand-title">计件助手</h1>
        <p class="m-brand-sub">${esc(maskPhone(user.phone || ''))} · ${esc(sess.role_label || '')}</p>
      </div>
      <div class="m-top-actions">
        <button type="button" class="m-head-btn" onclick="HelperApp.toggleQr()">
          ${ICONS.qr}<span>扫码</span>
        </button>
        <button type="button" class="m-head-btn ghost" onclick="HelperApp.refreshOptions()">刷新</button>
        <button type="button" class="m-head-btn ghost" onclick="HelperApp.logout()">登出</button>
        <button type="button" class="m-head-btn danger" id="shutdown-app-btn-mobile" onclick="HelperApp.shutdownApp()" title="彻底关闭后台服务">退出助手</button>
      </div>
    </div>
    <nav class="m-nav">
      <button type="button" class="m-nav-btn ${state.activeTab === 'entry' ? 'active' : ''}" onclick="HelperApp.switchTab('entry')">填数录入</button>
      <button type="button" class="m-nav-btn ${state.activeTab === 'excel' ? 'active' : ''}" onclick="HelperApp.switchTab('excel')">Excel导入</button>
      <button type="button" class="m-nav-btn ${state.activeTab === 'receipts' ? 'active' : ''}" onclick="HelperApp.switchTab('receipts')">${jobLabel}</button>
      <button type="button" class="m-nav-btn ${state.activeTab === 'ledger' ? 'active' : ''}" onclick="HelperApp.switchTab('ledger')">当日查账</button>
    </nav>
  </header>`;

  let pageBody = '';
  let bottomBar = '';
  if (state.activeTab === 'entry') {
    pageBody = mobileEntryHTML();
    bottomBar = `<footer class="m-bottom-bar">
      <div class="m-bottom-stats">
        <div class="m-bottom-line1 tnum">
          已填 <span id="sum-items" style="font-weight:600">0</span> 项 · <span id="sum-tons">0.0000</span> 吨 · <span id="sum-wage" style="color:var(--brand);font-weight:700">¥0.00</span>
        </div>
        <div class="m-bottom-line2 tnum" id="sum-avg">请先选择参与工人</div>
      </div>
      <button type="button" class="m-preview-cta tnum" id="preview-btn" onclick="HelperApp.previewWebEntry()">预览 (0)</button>
    </footer>`;
  } else if (state.activeTab === 'excel') {
    pageBody = mobileExcelHTML();
  } else if (state.activeTab === 'receipts') {
    pageBody = mobileJobsHTML();
  } else {
    pageBody = mobileLedgerHTML();
  }

  const modals = qrModalHTML()
    + (state.previewModal ? mobilePreviewModalHTML() : '')
    + (state.resumeModal ? mobileResumeModalHTML() : '')
    + (state.editModal ? editModalHTML(false) : '')
    + (state.deleteModal ? deleteModalHTML() : '');

  appEl.innerHTML = `<div class="m-shell ${state.activeTab === 'entry' ? 'has-bottom-bar' : ''}">
    ${header}
    <main class="m-page">${pageBody}</main>
    ${bottomBar}${modals}
  </div>`;
}

function mobileEntryHTML() {
  const sess = state.session;
  const wt = state.workerType;
  const draft = currentDraft();
  const allow = sess.allow_types || ['production', 'loading'];
  const opts = sess.options || {};

  const segHTML = allow.length > 1
    ? `<div class="m-seg">
        <button type="button" class="${wt === 'production' ? 'active' : ''}" onclick="HelperApp.switchWorkerType('production')">生产工</button>
        <button type="button" class="${wt === 'loading' ? 'active' : ''}" onclick="HelperApp.switchWorkerType('loading')">装卸工</button>
      </div>`
    : '';

  const shiftOpts = ['<option value="">请选择班次</option>']
    .concat((opts.shifts || []).map(s => `<option value="${esc(s)}"${draft.shift === s ? ' selected' : ''}>${esc(s)}</option>`)).join('');
  const machineOpts = ['<option value="">不选机台</option>']
    .concat((opts.machine_models || []).map(m => `<option value="${esc(m)}"${draft.machineModel === m ? ' selected' : ''}>${esc(m)}</option>`)).join('');

  const typeSpecificRow = wt === 'production'
    ? `<div class="m-card-row m-prod-split">
        <div class="m-prod-split-col">
          <span class="m-row-label">班次</span>
          <select class="m-inline-select" id="entry-shift">${shiftOpts}</select>
        </div>
        <div class="m-prod-split-col">
          <span class="m-row-label">机台</span>
          <select class="m-inline-select" id="entry-machine">${machineOpts}</select>
        </div>
      </div>`
    : `<div class="m-card-row m-op-row">
        <span class="m-row-label">默认作业</span>
        <div class="m-op-pill-seg">
          <button type="button" class="${draft.loadUnload === '装货' ? 'active' : ''}" onclick="HelperApp.setDefaultLoadUnload('装货')">装货</button>
          <button type="button" class="${draft.loadUnload === '卸货' ? 'active' : ''}" onclick="HelperApp.setDefaultLoadUnload('卸货')">卸货</button>
        </div>
      </div>`;

  const selectedNames = Array.from(draft.workers);
  const groupPills = state.groups.length
    ? `<div class="m-groups-bar">${state.groups.map(g => `<span class="m-group-pill tnum">
        <button type="button" onclick="HelperApp.applyGroup('${esc(g.id)}')">${esc(g.name)} (${(g.worker_names || []).length})</button>
        <button type="button" class="del-x" onclick="HelperApp.deleteGroup('${esc(g.id)}')">×</button>
      </span>`).join('')}</div>`
    : '';

  const filledCount = getFilledEntryItems().length;

  return `${segHTML}
    <div class="m-group-card">
      <div class="m-card-row m-date-row">
        <span class="m-row-label">日期</span>
        <div class="m-date-right">
          <input class="m-date-input tnum" id="entry-date" type="date" value="${esc(draft.workDate)}" />
          <button type="button" class="m-quick-pill ink ${draft.workDate === todayStr() ? 'active' : ''}" onclick="HelperApp.setEntryDate('${todayStr()}')">今天</button>
          <button type="button" class="m-quick-pill ${draft.workDate === yesterdayStr() ? 'active' : ''}" onclick="HelperApp.setEntryDate('${yesterdayStr()}')">昨天</button>
        </div>
      </div>

      ${typeSpecificRow}

      <div class="m-card-row m-workers-row">
        <div class="m-workers-head">
          <div style="display:flex;align-items:center;gap:6px">
            <span class="m-row-label">工人</span>
            <span id="worker-count-badge" class="m-count-badge tnum">已选 ${draft.workers.size} 人</span>
          </div>
          <button type="button" id="m-toggle-workers-btn" class="m-text-brand-btn" onclick="HelperApp.toggleMobileWorkerEditor()">${state.mobileWorkerEditorOpen ? '收起名单' : '调整名单'}</button>
        </div>
        <p id="selected-workers-text" class="m-workers-selected">${selectedNames.length ? esc(selectedNames.join('、')) : '未选择工人'}</p>
        ${groupPills}
        <div id="worker-editor" class="m-worker-editor ${state.mobileWorkerEditorOpen ? '' : 'hidden'}">
          <div class="m-editor-tools">
            <input class="m-worker-search" id="worker-search" type="search" placeholder="搜索工人姓名" value="${esc(state.workerSearch)}" />
            <button type="button" class="m-quick-pill active" style="height:38px" onclick="HelperApp.saveCurrentGroup()">存为班组</button>
            <button type="button" class="m-quick-pill" style="height:38px" onclick="HelperApp.clearWorkers()">清空</button>
          </div>
          <div class="m-editor-chip-list" id="worker-chips">${workerChipsHTML('m-worker-chip', true)}</div>
        </div>
      </div>

      <div class="m-card-row m-borderless-remark-row">
        <input class="m-borderless-input" id="entry-common-remark" type="text" placeholder="公共备注（选填）" value="${esc(draft.commonRemark)}" />
      </div>
    </div>

    <div class="m-search-row">
      <div class="m-search-box">
        ${ICONS.search}
        <input class="m-search-input" id="product-search" type="search" placeholder="搜索产品" value="${esc(state.productSearch)}" />
      </div>
      <button type="button" id="only-filled-btn" class="m-only-btn tnum ${state.onlyFilled ? 'active' : ''}" onclick="HelperApp.toggleOnlyFilled()">仅看已填 (${filledCount})</button>
      <button type="button" class="m-only-btn" onclick="HelperApp.clearLines()">清空</button>
    </div>

    <div id="product-list" class="m-group-card">${mobileProductRowsHTML()}</div>`;
}

function mobileProductRowsHTML() {
  const wt = state.workerType;
  const draft = currentDraft();
  const pinnedSet = new Set(state.pinned[wt] || []);
  const list = getFilteredProducts();
  if (!list.length) {
    return '<div class="empty-box">暂无匹配产品</div>';
  }
  return list.map(p => {
    const isPinned = pinnedSet.has(p.name);
    const line = draft.lines[p.name] || { tonnage: '', remark: '', remarkOpen: false, loadUnload: '' };
    const tons = Number(line.tonnage);
    const isFilled = Number.isFinite(tons) && tons > 0;
    const sub = isFilled ? fmtMoney(roundHalfUpNum(tons * Number(p.unit_price), 2)) : '';
    const hasRemark = !!(line.remark && line.remark.trim());
    const remarkOpen = !!line.remarkOpen;
    const effectiveLu = wt === 'loading' ? (line.loadUnload || draft.loadUnload) : '';
    const loadBadge = wt === 'loading'
      ? `<button type="button" class="m-load-badge ${effectiveLu === '卸货' ? 'unload' : ''}" data-op-prod="${esc(p.name)}">${effectiveLu === '卸货' ? '卸' : '装'}</button>`
      : '';

    return `<div class="m-prod-row ${isFilled ? 'filled' : ''}" data-row-prod="${esc(p.name)}">
      <div class="m-prod-main">
        <div class="m-prod-left">
          <div class="m-prod-title-line">
            <button type="button" class="m-star-btn ${isPinned ? 'pinned' : ''}" data-star-prod="${esc(p.name)}" aria-label="置顶">${isPinned ? '★' : '☆'}</button>
            ${loadBadge}
            <span class="m-prod-name">${esc(p.name)}</span>
          </div>
          <div class="m-prod-meta-line">
            <span class="m-prod-price tnum">¥${fmtMoney(p.unit_price)}</span>
            <span class="m-prod-sub tnum sub-amt" style="${isFilled ? '' : 'display:none'}">${isFilled ? `小计 ¥${sub}` : ''}</span>
            <button type="button" class="m-remark-inline-btn ${hasRemark ? 'has-remark' : ''}" data-toggle-remark="${esc(p.name)}">${hasRemark ? '已填备注' : '+备注'}</button>
          </div>
        </div>
        <input class="m-qty-input tnum ton-input ${isFilled ? 'filled' : ''}" type="number" step="any" min="0" inputmode="decimal" data-prod="${esc(p.name)}" data-price="${p.unit_price}" placeholder="吨数" value="${esc(line.tonnage || '')}" />
      </div>
      <div class="m-remark-drawer ${remarkOpen ? 'open' : ''}" data-remark-box="${esc(p.name)}">
        <input class="m-remark-input remark-input" type="text" data-prod="${esc(p.name)}" placeholder="单行备注" value="${esc(line.remark || '')}" />
      </div>
    </div>`;
  }).join('');
}

function mobileExcelHTML() {
  const parsed = state.excelParse;
  let resultHTML = '';
  if (parsed) {
    const canDirectly = parsed.error_count === 0 && parsed.valid_count > 0;
    const canWithSkip = parsed.error_count > 0 && parsed.valid_count > 0 && state.excelAllowSkipErrors;
    const allowPreview = canDirectly || canWithSkip;

    const skipCheck = parsed.error_count > 0 && parsed.valid_count > 0
      ? `<label style="display:flex;align-items:center;gap:8px;padding:10px 12px;background:var(--amber-soft);border:1px solid var(--amber-border);border-radius:10px;font-size:13px;color:var(--amber);margin-bottom:10px">
          <input id="excel-skip-err" class="chk" type="checkbox" ${state.excelAllowSkipErrors ? 'checked' : ''} />
          <span>仅保留 ${parsed.valid_count} 条有效行</span>
        </label>`
      : '';

    const cards = parsed.rows.map(r => {
      const isErr = !r.valid;
      return `<div class="m-pv-card ${isErr ? 'dup' : ''}">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
          <strong style="font-size:14px">${isErr ? `${esc(r.sheet)} 第 ${r.row_num} 行` : esc(r.preview.product)}</strong>
          <span class="pill-badge ${isErr ? 'dup' : 'new'}">${isErr ? '错误' : '通过'}</span>
        </div>
        ${isErr
          ? `<div style="font-size:12px;color:var(--red);margin-top:4px">${esc((r.errors || []).join('；'))}</div>`
          : `<div class="tnum" style="font-size:12px;color:var(--ink-secondary);margin-top:4px">${esc(r.preview.work_date)} · ${r.preview.worker_count}人 · ${fmtTons(r.preview.tonnage)}吨 · <strong style="color:var(--brand)">¥${fmtMoney(r.preview.total_wage)}</strong></div>`}
      </div>`;
    }).join('');

    resultHTML = `<div class="m-kpi-card">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:10px">
        <span style="font-size:14px;font-weight:600">通过 ${parsed.valid_count} · 错误 ${parsed.error_count}</span>
        <span class="tnum" style="font-size:13px;font-weight:600;color:var(--brand)">¥${fmtMoney(parsed.valid_summary.total_wage)}</span>
      </div>
      ${skipCheck}
      <button type="button" class="m-btn-confirm" style="width:100%" id="excel-preview-btn" ${allowPreview ? '' : 'disabled'} onclick="HelperApp.previewExcel()">
        ${allowPreview ? `预览查重 (${parsed.valid_count}条)` : '请先修正或勾选跳过'}
      </button>
    </div>${cards}`;
  }

  return `<div class="m-kpi-card" style="display:flex;flex-direction:column;gap:12px">
    <div style="display:flex;align-items:center;justify-content:space-between">
      <span style="font-size:15px;font-weight:600;color:var(--ink-primary)">标准录入模板</span>
      <button type="button" class="pc-btn-soft-brand" style="height:40px;padding:0 16px;font-size:14px" onclick="HelperApp.downloadTemplate()">下载模板</button>
    </div>
    <div id="excel-drop" class="m-drop-box">
      <div style="font-size:15px;font-weight:500;color:var(--ink-primary)">点击上传 .xlsx 表格</div>
      <div style="font-size:12px;color:var(--ink-secondary);margin-top:4px">支持生产工与装卸工多表自动校验</div>
      <input id="excel-file" type="file" accept=".xlsx" style="display:none" />
    </div>
  </div>${resultHTML}`;
}

function mobileJobsHTML() {
  if (!state.jobsLoaded) return '<div class="m-kpi-card"><div class="empty-box">正在加载…</div></div>';
  if (!state.jobs.length) {
    return `<div class="m-kpi-card">
      <div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px">
        <strong style="font-size:15px">提交与续传</strong>
        <button type="button" class="m-quick-pill" style="height:32px" onclick="HelperApp.reloadJobs()">刷新</button>
      </div>
      <div class="empty-box">暂无提交记录</div>
    </div>`;
  }

  const cards = state.jobs.map(job => {
    const items = job.items || [];
    const cnt = { success: 0, unknown: 0, failed: 0, pending: 0, skipped: 0 };
    items.forEach(it => { if (cnt[it.status] !== undefined) cnt[it.status] += 1; });
    const unresolved = (cnt.unknown + cnt.failed + cnt.pending) > 0;
    const jobBadge = {
      completed: `<span class="pill-badge new">全部成功 · ${cnt.success}/${items.length}</span>`,
      needs_verification: `<span class="pill-badge warn">待核实 ${cnt.unknown} 条</span>`,
      partial: '<span class="pill-badge dup">部分成功</span>',
      pending: '<span class="pill-badge muted">待提交</span>',
      running: '<span class="pill-badge warn">进行中</span>',
    }[job.status] || '<span class="pill-badge muted">待处理</span>';

    const recBanner = renderReconAlertHTML(job.reconciliation);
    const itemsList = items.map(it => {
      const p = it.preview;
      const st = itemStatusMeta(it.status);
      return `<div style="padding:10px 0;border-top:1px solid var(--hairline);font-size:13px">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
          <strong style="font-size:14px">#${it.index} ${esc(p.product)}</strong>
          <span class="pill-badge ${st.cls}">${st.text}</span>
        </div>
        <div class="tnum" style="font-size:12px;color:var(--ink-secondary);margin-top:3px">${esc(p.work_date)} · ${fmtTons(p.tonnage)} 吨 · ¥${fmtMoney(p.total_wage)}${it.batch_id ? ' · #' + esc(it.batch_id.slice(0, 8)) : ''}</div>
        ${it.error ? `<div style="font-size:12px;color:var(--red);margin-top:3px">${esc(it.error)}</div>` : ''}
      </div>`;
    }).join('');

    return `<div class="m-kpi-card">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
        <span class="tnum" style="font-size:14px;font-weight:600">${esc(job.created_at)}</span>
        ${jobBadge}
      </div>
      <div class="tnum" style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:6px;margin-bottom:8px">
        <span style="font-size:12px;color:var(--ink-secondary)">成功 ${cnt.success} · 待核实 ${cnt.unknown} · 失败 ${cnt.failed} · 跳过 ${cnt.skipped}</span>
        ${unresolved ? `<button type="button" style="height:32px;padding:0 12px;border:none;border-radius:8px;background:var(--brand);color:#fff;font-size:12px;font-weight:600;flex-shrink:0" onclick="HelperApp.startCheckResume('${esc(job.job_id)}')">核实续传</button>` : ''}
      </div>
      ${recBanner ? `<div style="margin-bottom:8px">${recBanner}</div>` : ''}
      ${itemsList}
    </div>`;
  }).join('');

  return `<div style="display:flex;justify-content:space-between;align-items:center;padding:0 4px">
    <span class="m-sec-title" style="margin:0;padding:0">提交记录</span>
    <button type="button" class="m-text-brand-btn" onclick="HelperApp.reloadJobs()">刷新列表</button>
  </div>${cards}`;
}

function mobileLedgerHTML() {
  const opts = (state.session && state.session.options) || {};
  const shiftOpts = ['<option value="">全部班次</option>']
    .concat((opts.shifts || []).map(s => `<option value="${esc(s)}"${state.ledgerShift === s ? ' selected' : ''}>${esc(s)}</option>`)).join('');

  let dataPart = '<div class="m-kpi-card"><div class="empty-box">点击查询加载当日记录</div></div>';
  if (state.ledgerData) {
    const { batches = [], summary = {} } = state.ledgerData;
    const prodRows = (summary.products || []).map(p => `<div class="m-card-row" style="padding:12px 14px;display:flex;align-items:center;justify-content:space-between;gap:10px">
      <div style="min-width:0">
        <div style="font-size:15px;font-weight:600;color:var(--ink-primary)">${esc(p.product)}</div>
        <div class="tnum" style="font-size:12px;color:var(--ink-secondary);margin-top:2px">${esc(p.type_label)} · ${fmtTons(p.tonnage)} 吨</div>
      </div>
      <div class="tnum" style="font-size:15px;font-weight:600;flex-shrink:0">¥${fmtMoney(p.wage)}</div>
    </div>`).join('');

    const batchRows = batches.map(b => {
      const pname = b.production_product || b.loading_product || '';
      const info = b.worker_type === 'production'
        ? `${b.shift || ''}${b.machine_model ? ' · ' + b.machine_model : ''}`
        : `${b.load_unload || ''}`;
      const perWage = b.worker_count > 0 ? roundHalfUpNum(Number(b.total_wage) / b.worker_count, 2) : 0;
      const typeLabel = b.worker_type === 'production' ? '生产工' : '装卸工';
      const actionBar = b.batch_id
        ? `<div class="m-act-bar">
            <span class="m-act-remark">${b.remark ? '备注：' + esc(b.remark) : ''}</span>
            <div class="m-act-btns">
              <button type="button" class="m-act-btn edit" onclick="HelperApp.openEditRecord('${esc(b.batch_id)}')">编辑</button>
              <button type="button" class="m-act-btn del" onclick="HelperApp.openDeleteRecord('${esc(b.batch_id)}')">删除</button>
            </div>
          </div>`
        : '';
      return `<div class="m-card-row" style="padding:14px">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
          <div style="display:flex;align-items:center;gap:6px;min-width:0">
            <span style="font-size:11px;font-weight:600;padding:2px 6px;border-radius:4px;background:var(--brand-light);color:var(--brand);flex-shrink:0">${typeLabel}</span>
            <span style="font-size:15px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(pname)}</span>
          </div>
          <span class="tnum" style="font-size:15px;font-weight:600;color:var(--brand);flex-shrink:0">¥${fmtMoney(b.total_wage)}</span>
        </div>
        <div class="tnum" style="font-size:13px;color:var(--ink-secondary);margin-top:6px">${esc(b.work_date)}${info ? ' · ' + esc(info) : ''}</div>
        <div class="tnum" style="display:flex;align-items:center;justify-content:space-between;font-size:12px;color:var(--ink-muted);margin-top:6px;padding-top:6px;border-top:1px solid rgba(229,231,235,0.7)">
          <span>${fmtTons(b.total_tonnage)} 吨 × ¥${fmtMoney(b.unit_price)}</span>
          <span>${b.worker_count}人 · 人均 ¥${fmtMoney(perWage)}</span>
        </div>
        ${actionBar}
      </div>`;
    }).join('');

    dataPart = `<div class="m-kpi-card">
      <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:10px">
        <span style="font-size:13px;font-weight:500;color:var(--ink-secondary)">${esc(state.ledgerDate)} 当日汇总</span>
        <span class="tnum" style="font-size:12px;color:var(--ink-muted)">共 ${batches.length} 笔</span>
      </div>
      <div class="m-kpi-grid tnum">
        <div>
          <div style="font-size:12px;color:var(--ink-secondary)">总吨数</div>
          <div class="m-kpi-num">${fmtTons(summary.total_tonnage)} <span style="font-size:13px;font-weight:400;color:var(--ink-secondary)">吨</span></div>
        </div>
        <div style="border-left:1px solid var(--hairline);padding-left:12px">
          <div style="font-size:12px;color:var(--ink-secondary)">总工资</div>
          <div class="m-kpi-num brand">¥${fmtMoney(summary.total_wage)}</div>
        </div>
      </div>
    </div>

    <div>
      <h2 class="m-sec-title">产品合计</h2>
      <div class="m-group-card">${prodRows || '<div class="empty-box" style="padding:18px">当日暂无汇总</div>'}</div>
    </div>

    <div>
      <h2 class="m-sec-title">批次明细</h2>
      <div class="m-group-card">${batchRows || '<div class="empty-box" style="padding:18px">当日暂无记录</div>'}</div>
    </div>`;
  }

  return `<div class="m-kpi-card" style="padding:10px 14px">
    <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
      <input class="m-ledger-date-input tnum" id="ledger-date" type="date" value="${esc(state.ledgerDate)}" />
      <button type="button" class="m-quick-pill ${state.ledgerDate === todayStr() ? 'active' : ''}" style="height:40px;padding:0 12px" onclick="HelperApp.setLedgerDate('${todayStr()}')">今天</button>
      <button type="button" class="m-quick-pill ${state.ledgerDate === yesterdayStr() ? 'active' : ''}" style="height:40px;padding:0 12px" onclick="HelperApp.setLedgerDate('${yesterdayStr()}')">昨天</button>
    </div>
    <div style="display:flex;align-items:center;gap:8px;margin-top:8px">
      <select class="m-ledger-select" id="ledger-shift">${shiftOpts}</select>
      <button type="button" class="m-ledger-query-btn" onclick="HelperApp.queryLedger()">查询</button>
    </div>
  </div>${dataPart}`;
}

/* ==================== 共用块（工人标签、查重弹窗、续传弹窗、核账条） ==================== */

function workerChipsHTML(clsName, withCheckmark) {
  const draft = currentDraft();
  const workers = (state.session.options && state.session.options.worker_names) || [];
  const wq = state.workerSearch.trim().toLowerCase();
  const filtered = wq ? workers.filter(w => w.toLowerCase().includes(wq)) : workers;
  if (!filtered.length) return '<div class="empty-box" style="padding:10px;width:100%">无匹配工人</div>';
  return filtered.map(w => {
    const active = draft.workers.has(w);
    return `<button type="button" class="${clsName} ${active ? 'active' : ''}" data-worker="${esc(w)}">${withCheckmark && active ? '✓ ' : ''}${esc(w)}</button>`;
  }).join('');
}

function itemStatusMeta(status) {
  return {
    success: { cls: 'new', text: '已核销成功' },
    unknown: { cls: 'warn', text: '待核实' },
    failed: { cls: 'dup', text: '失败' },
    pending: { cls: 'muted', text: '待提交' },
    submitting: { cls: 'warn', text: '提交中' },
    skipped: { cls: 'muted', text: '已跳过' },
  }[status] || { cls: 'muted', text: status };
}

function renderReconAlertHTML(rec) {
  if (!rec) return '';
  if (rec.error) {
    return `<div class="recon-banner red">${ICONS.warn}<div><strong>核账异常</strong><div>${esc(rec.error)}</div></div></div>`;
  }
  if (!rec.dates || !rec.dates.length) return '';
  const lines = rec.dates.map(d => {
    const unk = d.unknown_count ? `（含 ${d.unknown_count} 条待核实）` : '';
    const unv = (d.unverified_products && d.unverified_products.length) ? `（未核到：${esc(d.unverified_products.join('、'))}）` : '';
    return `${esc(d.work_date)}：基线 ${d.baseline_count} 笔 (${fmtTons(d.baseline_tonnage)} 吨 / ¥${fmtMoney(d.baseline_wage)}) → 实存 ${d.after_count} 笔 (${fmtTons(d.after_tonnage)} 吨 / ¥${fmtMoney(d.after_wage)}) ｜ 实增 +${d.delta_count} 笔 (+${fmtTons(d.delta_tonnage)} 吨 / +¥${fmtMoney(d.delta_wage)}) vs 本次成功 ${d.expected_count} 笔${unk}${unv}`;
  }).join('<br>');
  return `<div class="recon-banner ${rec.all_matched ? 'green' : 'red'} tnum">
    ${rec.all_matched ? ICONS.check : ICONS.warn}
    <div>
      <div style="font-weight:600">${rec.all_matched ? '核账一致，账目已对齐' : '核账存在差异，请立即核查'}</div>
      <div style="margin-top:2px">${lines}</div>
    </div>
  </div>`;
}

function previewStats() {
  const pm = state.previewModal;
  let selCount = 0;
  let selTons = 0;
  let selWage = 0;
  pm.items.forEach(it => {
    if (pm.selectedIds.has(it.index)) {
      selCount += 1;
      selTons += Number(it.preview.tonnage) || 0;
      selWage += Number(it.preview.total_wage) || 0;
    }
  });
  return { selCount, selTons, selWage };
}

function desktopPreviewModalHTML() {
  const pm = state.previewModal;
  const { selCount, selTons, selWage } = previewStats();
  const c = pm.counts || {};
  const prodCnt = pm.items.filter(it => it.preview.worker_type === 'production').length;
  const loadCnt = pm.items.filter(it => it.preview.worker_type === 'loading').length;

  const cards = pm.items.map(it => {
    const p = it.preview;
    const checked = pm.selectedIds.has(it.index);
    const metaMap = {
      new: { cls: 'new', text: '正常新增', cardCls: '' },
      exact_duplicate: { cls: 'dup', text: '完全重复', cardCls: 'dup' },
      suspected_duplicate: { cls: 'warn', text: '疑似重复', cardCls: 'warn' },
      intra_duplicate: { cls: 'warn', text: '批内重复', cardCls: 'warn' },
    };
    const m = metaMap[it.dedup_status] || metaMap.new;
    const typeTag = p.worker_type === 'production' ? '生产工' : '装卸工';
    const modeInfo = p.worker_type === 'production'
      ? `${p.shift}${p.machine_model ? ' · ' + p.machine_model : ' · 未填机台'}`
      : p.load_unload;

    const conflicts = (it.conflicts || []).map(cf => {
      const diffs = (cf.diff_fields && cf.diff_fields.length) ? ` · 差异：${esc(cf.diff_fields.join('、'))}` : '';
      return `<div class="pc-conflict-box tnum">原站已存在记录（#${esc((cf.batch_id || '').slice(0, 8))}）：${fmtTons(cf.total_tonnage)} 吨 · ¥${fmtMoney(cf.total_wage)}${diffs}</div>`;
    }).join('');

    return `<div class="pc-dedup-card ${m.cardCls}">
      <div style="display:flex;align-items:flex-start;gap:12px">
        <input type="checkbox" class="chk pv-chk" style="margin-top:4px" data-pv-idx="${it.index}" ${checked ? 'checked' : ''} ${pm.submitting ? 'disabled' : ''} />
        <div style="flex:1;min-width:0">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
            <div style="display:flex;align-items:center;gap:8px;min-width:0">
              <span style="font-size:11px;font-weight:600;padding:2px 8px;border-radius:6px;background:var(--brand-light);color:var(--brand);flex-shrink:0">${typeTag}</span>
              <span style="font-size:14px;font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(p.product)}</span>
            </div>
            <span class="pill-badge ${m.cls}">${m.text}</span>
          </div>
          <div class="tnum" style="font-size:12px;color:var(--ink-secondary);margin-top:6px">
            ${esc(p.work_date)} · ${esc(modeInfo)} · ${p.worker_count}人（${esc((p.worker_names || []).join('、'))}）
          </div>
          ${p.remark ? `<div style="font-size:12px;color:var(--ink-primary);margin-top:4px">合并备注：${esc(p.remark)}</div>` : ''}
          ${it.empty_machine_warning ? '<div style="font-size:12px;color:var(--amber);margin-top:4px">未选择机子型号，请确认是否漏选</div>' : ''}
          ${it.dedup_status !== 'new' ? `<div style="font-size:12px;color:${it.dedup_status === 'exact_duplicate' ? 'var(--red)' : 'var(--amber)'};margin-top:4px">${esc(it.reason)}</div>${conflicts}` : ''}
          <div class="pc-dedup-math tnum">
            <span style="color:var(--ink-secondary)">${fmtTons(p.tonnage)} × ¥${fmtMoney(p.unit_price)}</span>
            <div style="display:flex;align-items:center;gap:16px">
              <span>总工资 <strong style="color:var(--brand)">¥${fmtMoney(p.total_wage)}</strong></span>
              <span style="color:var(--ink-secondary)">人均 <strong style="color:var(--ink-primary)">¥${fmtMoney(p.per_worker_wage)}</strong></span>
            </div>
          </div>
        </div>
      </div>
    </div>`;
  }).join('');

  return `<div class="pc-mask" onclick="if(event.target===this) HelperApp.closePreview()">
    <div class="pc-modal">
      <div class="pc-modal-head">
        <h3 class="pc-modal-title">确认提交清单</h3>
        <div style="display:flex;align-items:center;gap:8px">
          <button type="button" class="pc-btn-soft-brand" style="height:32px;padding:0 12px;border-radius:8px;font-size:13px" onclick="HelperApp.refreshDedup()" ${pm.refreshing || pm.submitting ? 'disabled' : ''}>${pm.refreshing ? '刷新中…' : '刷新查重'}</button>
          <button type="button" class="pc-btn-logout" onclick="HelperApp.closePreview()" ${pm.submitting ? 'disabled' : ''}>关闭</button>
        </div>
      </div>

      <div class="pc-modal-body">
        <div class="pc-dedup-banner tnum">
          生产工 ${prodCnt} 条 · 装卸工 ${loadCnt} 条 ｜ 正常新增 ${c.new || 0} · 完全重复 ${c.exact_duplicate || 0} · 疑似重复 ${c.suspected_duplicate || 0} · 批内重复 ${c.intra_duplicate || 0}
        </div>
        ${cards}
      </div>

      <div class="pc-modal-foot">
        <div>
          <div class="tnum" style="font-size:14px;font-weight:600;color:var(--ink-primary)">本次提交：${selCount} 条 · ${fmtTons(selTons)} 吨 · <span style="color:var(--brand)">¥${fmtMoney(selWage)}</span></div>
          <div style="font-size:12px;color:var(--ink-secondary);margin-top:2px">按条依次提交，不支持整单回滚</div>
        </div>
        <div style="display:flex;align-items:center;gap:10px">
          <button type="button" class="pc-btn-outline" style="height:40px;padding:0 20px;border-radius:12px;font-size:14px" onclick="HelperApp.closePreview()" ${pm.submitting ? 'disabled' : ''}>返回修改</button>
          <button type="button" class="pc-cta-btn tnum" id="confirm-submit-btn" onclick="HelperApp.confirmSubmit()" ${selCount === 0 || pm.submitting || pm.refreshing ? 'disabled' : ''}>${pm.submitting ? '提交中…' : `确认提交 (${selCount}条)`}</button>
        </div>
      </div>
    </div>
  </div>`;
}

function mobilePreviewModalHTML() {
  const pm = state.previewModal;
  const { selCount, selTons, selWage } = previewStats();
  const c = pm.counts || {};

  const cards = pm.items.map(it => {
    const p = it.preview;
    const checked = pm.selectedIds.has(it.index);
    const metaMap = {
      new: { cls: 'new', text: '正常新增', cardCls: '' },
      exact_duplicate: { cls: 'dup', text: '完全重复', cardCls: 'dup' },
      suspected_duplicate: { cls: 'warn', text: '疑似重复', cardCls: 'warn' },
      intra_duplicate: { cls: 'warn', text: '批内重复', cardCls: 'warn' },
    };
    const m = metaMap[it.dedup_status] || metaMap.new;
    const metaLine = p.worker_type === 'production'
      ? `${p.work_date} · ${p.shift}${p.machine_model ? ' · ' + p.machine_model : ' · 未填机台'} · ${p.worker_count}人`
      : `${p.work_date} · ${p.load_unload} · ${p.worker_count}人`;

    const conflicts = (it.conflicts || []).map(cf => {
      const diffs = (cf.diff_fields && cf.diff_fields.length) ? ` · 差异：${esc(cf.diff_fields.join('、'))}` : '';
      return `<div class="tnum" style="font-size:12px;color:var(--ink-secondary);margin-top:4px;background:rgba(255,255,255,0.75);padding:6px 8px;border-radius:8px">原站 #${esc((cf.batch_id || '').slice(0, 8))}：${fmtTons(cf.total_tonnage)}吨 · ¥${fmtMoney(cf.total_wage)}${diffs}</div>`;
    }).join('');

    return `<div class="m-pv-card ${m.cardCls}">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
        <label style="display:flex;align-items:center;gap:8px;font-size:15px;font-weight:600;cursor:pointer;min-width:0;flex:1">
          <input type="checkbox" class="chk pv-chk" data-pv-idx="${it.index}" ${checked ? 'checked' : ''} ${pm.submitting ? 'disabled' : ''} />
          <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(p.product)}</span>
        </label>
        <span class="pill-badge ${m.cls}">${m.text}</span>
      </div>
      <div class="tnum" style="font-size:12px;color:var(--ink-secondary);margin-top:4px">${esc(metaLine)}</div>
      ${p.remark ? `<div style="font-size:12px;color:var(--ink-primary);margin-top:4px">备注：${esc(p.remark)}</div>` : ''}
      ${it.empty_machine_warning ? '<div style="font-size:12px;color:var(--amber);margin-top:4px">未选择机子型号，请确认是否漏选</div>' : ''}
      ${it.dedup_status !== 'new' ? `<div style="font-size:12px;color:${it.dedup_status === 'exact_duplicate' ? 'var(--red)' : 'var(--amber)'};margin-top:4px">${esc(it.reason)}</div>${conflicts}` : ''}
      <div class="tnum" style="display:flex;align-items:center;justify-content:space-between;margin-top:10px;padding-top:10px;border-top:1px solid var(--hairline);font-size:13px">
        <span style="color:var(--ink-secondary)">${fmtTons(p.tonnage)} × ¥${fmtMoney(p.unit_price)}</span>
        <span style="font-weight:600;color:var(--brand)">¥${fmtMoney(p.total_wage)} <span style="color:var(--ink-secondary);font-weight:400">(人均 ¥${fmtMoney(p.per_worker_wage)})</span></span>
      </div>
    </div>`;
  }).join('');

  return `<div class="m-mask" onclick="if(event.target===this) HelperApp.closePreview()">
    <div class="m-sheet">
      <div class="m-sheet-head">
        <h3>提交预览 (${pm.items.length}条)</h3>
        <div style="display:flex;align-items:center;gap:6px">
          <button type="button" class="m-quick-pill active" style="height:32px" onclick="HelperApp.refreshDedup()" ${pm.refreshing || pm.submitting ? 'disabled' : ''}>${pm.refreshing ? '刷新中' : '刷新查重'}</button>
          <button type="button" class="m-head-btn ghost" style="height:32px" onclick="HelperApp.closePreview()" ${pm.submitting ? 'disabled' : ''}>关闭</button>
        </div>
      </div>

      <div class="m-sheet-body">
        <div class="m-pv-card" style="display:flex;align-items:center;justify-content:space-between;gap:10px">
          <div>
            <div style="font-size:12px;color:var(--ink-secondary)">已选提交 (${selCount}/${pm.items.length} 条)</div>
            <div class="tnum" style="font-size:16px;font-weight:700;margin-top:2px">${fmtTons(selTons)} 吨 · <span style="color:var(--brand)">¥${fmtMoney(selWage)}</span></div>
          </div>
          <div class="tnum" style="text-align:right;font-size:12px;color:var(--ink-secondary)">
            <div>新增 ${c.new || 0} · 重复 ${(c.exact_duplicate || 0) + (c.suspected_duplicate || 0) + (c.intra_duplicate || 0)}</div>
            <div style="margin-top:2px">逐条提交</div>
          </div>
        </div>
        ${cards}
      </div>

      <div class="m-sheet-foot">
        <div class="m-sheet-btns">
          <button type="button" class="m-btn-cancel" onclick="HelperApp.closePreview()" ${pm.submitting ? 'disabled' : ''}>返回修改</button>
          <button type="button" class="m-btn-confirm tnum" id="confirm-submit-btn" onclick="HelperApp.confirmSubmit()" ${selCount === 0 || pm.submitting || pm.refreshing ? 'disabled' : ''}>${pm.submitting ? '提交中…' : `确认提交 (${selCount}条)`}</button>
        </div>
      </div>
    </div>
  </div>`;
}

function resumeItemsHTML(isMobile) {
  const rm = state.resumeModal;
  const promo = rm.promotedCount > 0
    ? `<div class="recon-banner green">${ICONS.check}<div>核对原站后已自动确认 ${rm.promotedCount} 条成功入库，不会重复提交。</div></div>`
    : '';
  const cardCls = isMobile ? 'm-pv-card' : 'pc-dedup-card';
  const rows = rm.candidates.map(c => {
    const p = c.preview;
    const checked = rm.selectedIds.has(c.item_id);
    return `<div class="${cardCls}">
      <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
        <label style="display:flex;align-items:center;gap:8px;font-weight:600;cursor:pointer;min-width:0;flex:1">
          <input type="checkbox" class="chk rm-chk" data-rm-id="${esc(c.item_id)}" ${checked ? 'checked' : ''} ${rm.submitting ? 'disabled' : ''} />
          <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">#${c.index} ${esc(p.product)}</span>
        </label>
        <span class="pill-badge ${c.previous_status === 'unknown' ? 'warn' : 'dup'}">${c.previous_status === 'unknown' ? '原待核实' : '原失败'}</span>
      </div>
      <div class="tnum" style="font-size:12px;color:var(--ink-secondary);margin-top:6px">${esc(p.work_date)} · ${fmtTons(p.tonnage)} 吨 · ¥${fmtMoney(p.total_wage)} · 已核对原站确认未入库</div>
    </div>`;
  }).join('');
  return promo + (rows || '<div class="empty-box">没有需要续传的条目</div>');
}

function desktopResumeModalHTML() {
  const rm = state.resumeModal;
  return `<div class="pc-mask" onclick="if(event.target===this) HelperApp.closeResume()">
    <div class="pc-modal">
      <div class="pc-modal-head">
        <h3 class="pc-modal-title">先查后补 · 确认续传</h3>
        <button type="button" class="pc-btn-logout" onclick="HelperApp.closeResume()" ${rm.submitting ? 'disabled' : ''}>关闭</button>
      </div>
      <div class="pc-modal-body">${resumeItemsHTML(false)}</div>
      <div class="pc-modal-foot">
        <span style="font-size:13px;color:var(--ink-secondary)">已成功记录绝不重复提交</span>
        <div style="display:flex;gap:10px">
          <button type="button" class="pc-btn-outline" style="height:40px;padding:0 20px;border-radius:12px;font-size:14px" onclick="HelperApp.closeResume()" ${rm.submitting ? 'disabled' : ''}>取消</button>
          <button type="button" class="pc-cta-btn tnum" onclick="HelperApp.confirmResume()" ${rm.selectedIds.size === 0 || rm.submitting ? 'disabled' : ''}>${rm.submitting ? '续传中…' : `确认续传 (${rm.selectedIds.size}条)`}</button>
        </div>
      </div>
    </div>
  </div>`;
}

function mobileResumeModalHTML() {
  const rm = state.resumeModal;
  return `<div class="m-mask" onclick="if(event.target===this) HelperApp.closeResume()">
    <div class="m-sheet">
      <div class="m-sheet-head">
        <h3>先查后补 · 确认续传</h3>
        <button type="button" class="m-head-btn ghost" style="height:32px" onclick="HelperApp.closeResume()" ${rm.submitting ? 'disabled' : ''}>关闭</button>
      </div>
      <div class="m-sheet-body">${resumeItemsHTML(true)}</div>
      <div class="m-sheet-foot">
        <div class="m-sheet-btns">
          <button type="button" class="m-btn-cancel" onclick="HelperApp.closeResume()" ${rm.submitting ? 'disabled' : ''}>取消</button>
          <button type="button" class="m-btn-confirm tnum" onclick="HelperApp.confirmResume()" ${rm.selectedIds.size === 0 || rm.submitting ? 'disabled' : ''}>${rm.submitting ? '续传中…' : `确认续传 (${rm.selectedIds.size}条)`}</button>
        </div>
      </div>
    </div>
  </div>`;
}

/* ==================== 当日查账：编辑与删除弹窗 ==================== */

function mergeUniqueStrings(listA, listB) {
  const seen = new Set();
  const out = [];
  (listA || []).concat(listB || []).forEach(v => {
    const s = String(v || '').trim();
    if (s && !seen.has(s)) {
      seen.add(s);
      out.push(s);
    }
  });
  return out;
}

function optionsWithLegacy(list, currentVal, emptyLabel) {
  const arr = (list || []).map(v => String(v || '').trim()).filter(Boolean);
  const cur = String(currentVal || '').trim();
  const parts = [];
  if (emptyLabel != null) {
    parts.push(`<option value=""${cur === '' ? ' selected' : ''}>${esc(emptyLabel)}</option>`);
  }
  if (cur && !arr.includes(cur)) {
    parts.push(`<option value="${esc(cur)}" selected>${esc(cur)}（原记录历史值）</option>`);
  }
  arr.forEach(item => {
    parts.push(`<option value="${esc(item)}"${item === cur ? ' selected' : ''}>${esc(item)}</option>`);
  });
  return parts.join('');
}

function resolveEditUnitPrice(em) {
  const f = em.form;
  const prodName = f.workerType === 'production' ? f.productionProduct : f.loadingProduct;
  const list = productsFor(f.workerType);
  const hit = list.find(p => p.name === prodName);
  if (hit) return Number(hit.unit_price) || 0;
  return Number(em.batch.unit_price) || 0;
}

function editWorkerChipsHTML(em, isDesktopMode) {
  const opts = (state.session && state.session.options) || {};
  const allWorkers = mergeUniqueStrings(opts.worker_names, em.batch.worker_names);
  const q = (em.workerSearch || '').trim().toLowerCase();
  const filtered = q ? allWorkers.filter(w => w.toLowerCase().includes(q)) : allWorkers;
  if (!filtered.length) return '<div class="empty-box" style="padding:10px;width:100%">无匹配工人</div>';
  const cls = isDesktopMode ? 'pc-worker-chip' : 'm-worker-chip';
  return filtered.map(w => {
    const active = em.form.workers.has(w);
    return `<button type="button" class="${cls} ${active ? 'active' : ''}" data-edit-worker="${esc(w)}">${!isDesktopMode && active ? '✓ ' : ''}${esc(w)}</button>`;
  }).join('');
}

function editModalBodyHTML(isDesktopMode) {
  const em = state.editModal;
  const f = em.form;
  const opts = (state.session && state.session.options) || {};
  const isProd = f.workerType === 'production';
  const prodList = productsFor(f.workerType).map(p => p.name);
  const curProd = isProd ? f.productionProduct : f.loadingProduct;
  const prodOptsHTML = optionsWithLegacy(prodList, curProd, null);

  const unitPrice = resolveEditUnitPrice(em);
  const tons = Number(f.tonnage);
  const validTons = Number.isFinite(tons) && tons > 0 ? tons : 0;
  const totalWage = roundHalfUpNum(validTons * unitPrice, 2);
  const wCount = f.workers.size;
  const perText = wCount > 0 ? `人均 ${fmtTons(validTons / wCount)} 吨 / ¥${fmtMoney(totalWage / wCount)}` : '请选择工人';

  const typeSpecificHTML = isProd
    ? `<div class="edit-grid-2">
        <div class="edit-field">
          <label>班次 *</label>
          <select class="edit-input" id="edit-shift" ${em.submitting ? 'disabled' : ''}>${optionsWithLegacy(opts.shifts, f.shift, null)}</select>
        </div>
        <div class="edit-field">
          <label>机子型号</label>
          <select class="edit-input" id="edit-machine" ${em.submitting ? 'disabled' : ''}>${optionsWithLegacy(opts.machine_models, f.machineModel, '不限 / 留空')}</select>
        </div>
      </div>`
    : `<div class="edit-field">
        <label>装货 / 卸货 *</label>
        <div class="${isDesktopMode ? 'pc-op-seg' : 'm-op-pill-seg'}" id="edit-op-seg">
          <button type="button" class="${f.loadUnload === '装货' ? 'active' : ''}" onclick="HelperApp.setEditLoadUnload('装货')" ${em.submitting ? 'disabled' : ''}>装货</button>
          <button type="button" class="${f.loadUnload === '卸货' ? 'active' : ''}" onclick="HelperApp.setEditLoadUnload('卸货')" ${em.submitting ? 'disabled' : ''}>卸货</button>
        </div>
      </div>`;

  return `<div class="edit-card">
      <div class="edit-grid-2">
        <div class="edit-field">
          <label>工别</label>
          <input class="edit-input" type="text" value="${isProd ? '生产工' : '装卸工'}" readonly style="color:var(--ink-secondary)" />
        </div>
        <div class="edit-field">
          <label>工作日期 *</label>
          <input class="edit-input tnum" id="edit-date" type="date" value="${esc(f.workDate)}" ${em.submitting ? 'disabled' : ''} />
        </div>
      </div>
      ${typeSpecificHTML}
      <div class="edit-grid-2">
        <div class="edit-field">
          <label>产品名称 *</label>
          <select class="edit-input" id="edit-product" ${em.submitting ? 'disabled' : ''}>${prodOptsHTML}</select>
        </div>
        <div class="edit-field">
          <label>数量 / 吨数 *</label>
          <input class="edit-input tnum" id="edit-tonnage" type="number" step="any" min="0" inputmode="decimal" value="${esc(f.tonnage)}" ${em.submitting ? 'disabled' : ''} />
        </div>
      </div>
      <div class="edit-preview-strip tnum" id="edit-preview-strip">
        <span>单价 ¥${fmtMoney(unitPrice)} · 合计 <strong style="color:var(--brand)">¥${fmtMoney(totalWage)}</strong></span>
        <span style="color:var(--ink-secondary)">${wCount} 人 · ${perText}</span>
      </div>
      <div class="edit-field">
        <label>单行备注</label>
        <input class="edit-input" id="edit-remark" type="text" value="${esc(f.remark)}" placeholder="选填" ${em.submitting ? 'disabled' : ''} />
      </div>
    </div>

    <div class="edit-card">
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
        <span style="font-size:13px;font-weight:600">参与工人</span>
        <span id="edit-worker-count" class="pc-count-pill tnum">已选 ${wCount} 人</span>
      </div>
      <input class="edit-input" id="edit-worker-search" type="search" placeholder="搜索工人姓名" value="${esc(em.workerSearch)}" ${em.submitting ? 'disabled' : ''} />
      <div class="edit-worker-grid" id="edit-worker-chips">${editWorkerChipsHTML(em, isDesktopMode)}</div>
    </div>`;
}

function editModalHTML(isDesktopMode) {
  const em = state.editModal;
  if (isDesktopMode) {
    return `<div class="pc-mask" onclick="if(event.target===this) HelperApp.closeEditRecord()">
      <div class="pc-modal" style="max-width:620px">
        <div class="pc-modal-head">
          <h3 class="pc-modal-title">编辑记录</h3>
          <button type="button" class="pc-btn-logout" onclick="HelperApp.closeEditRecord()" ${em.submitting ? 'disabled' : ''}>关闭</button>
        </div>
        <div class="pc-modal-body">${editModalBodyHTML(true)}</div>
        <div class="pc-modal-foot">
          <span style="font-size:12px;color:var(--ink-secondary)">保留原记录历史选项与工人</span>
          <div style="display:flex;gap:10px">
            <button type="button" class="pc-btn-outline" style="height:40px;padding:0 20px;border-radius:12px;font-size:14px" onclick="HelperApp.closeEditRecord()" ${em.submitting ? 'disabled' : ''}>取消</button>
            <button type="button" class="pc-cta-btn" id="confirm-edit-btn" onclick="HelperApp.confirmEditRecord()" ${em.submitting ? 'disabled' : ''}>${em.submitting ? '保存中…' : '保存修改'}</button>
          </div>
        </div>
      </div>
    </div>`;
  }
  return `<div class="m-mask" onclick="if(event.target===this) HelperApp.closeEditRecord()">
    <div class="m-sheet">
      <div class="m-sheet-head">
        <h3>编辑记录</h3>
        <button type="button" class="m-head-btn ghost" style="height:32px" onclick="HelperApp.closeEditRecord()" ${em.submitting ? 'disabled' : ''}>关闭</button>
      </div>
      <div class="m-sheet-body">${editModalBodyHTML(false)}</div>
      <div class="m-sheet-foot">
        <div class="m-sheet-btns">
          <button type="button" class="m-btn-cancel" onclick="HelperApp.closeEditRecord()" ${em.submitting ? 'disabled' : ''}>取消</button>
          <button type="button" class="m-btn-confirm" id="confirm-edit-btn" onclick="HelperApp.confirmEditRecord()" ${em.submitting ? 'disabled' : ''}>${em.submitting ? '保存中…' : '保存修改'}</button>
        </div>
      </div>
    </div>
  </div>`;
}

function deleteModalHTML() {
  const dm = state.deleteModal;
  const b = dm.batch;
  const pname = b.production_product || b.loading_product || '';
  const typeLabel = b.worker_type === 'production' ? '生产工' : '装卸工';
  return `<div id="delete-modal" class="qr-mask" onclick="if(event.target===this) HelperApp.closeDeleteRecord()">
    <div class="del-modal-box">
      <div class="del-head">
        <div class="del-icon-circle">${ICONS.warn}</div>
        <div>
          <h3 class="del-title">确认删除这条记录？</h3>
          <p class="del-sub">删除后将从原工资系统移除，不可恢复</p>
        </div>
      </div>
      <div class="del-summary-box tnum">
        <div class="del-summary-row"><span>日期</span><strong>${esc(b.work_date)}</strong></div>
        <div class="del-summary-row"><span>产品</span><strong>${esc(typeLabel)} · ${esc(pname)}</strong></div>
        <div class="del-summary-row"><span>数量</span><strong>${fmtTons(b.total_tonnage)} 吨</strong></div>
        <div class="del-summary-row"><span>总工资</span><strong style="color:var(--red)">¥${fmtMoney(b.total_wage)}</strong></div>
      </div>
      <div class="del-btn-row">
        <button type="button" class="m-btn-cancel" style="height:42px" onclick="HelperApp.closeDeleteRecord()" ${dm.submitting ? 'disabled' : ''}>取消</button>
        <button type="button" class="btn-danger-solid" id="confirm-delete-btn" onclick="HelperApp.confirmDeleteRecord()" ${dm.submitting ? 'disabled' : ''}>${dm.submitting ? '删除中…' : '确认删除'}</button>
      </div>
    </div>
  </div>`;
}

/* ==================== 事件绑定与实时同步 ==================== */

function updateLiveTotals() {
  const draft = currentDraft();
  const filled = getFilledEntryItems();
  const wCount = draft.workers.size;
  let totalTons = 0;
  let totalWage = 0;
  filled.forEach(item => {
    totalTons += item.tonnage;
    totalWage += roundHalfUpNum(item.tonnage * item.unitPrice, 2);
  });

  const onlyBtn = document.getElementById('only-filled-btn');
  if (onlyBtn) {
    onlyBtn.textContent = `仅看已填 (${filled.length})`;
    onlyBtn.classList.toggle('active', state.onlyFilled);
  }

  const itemsEl = document.getElementById('sum-items');
  const tonsEl = document.getElementById('sum-tons');
  const wageEl = document.getElementById('sum-wage');
  const avgEl = document.getElementById('sum-avg');
  const pvBtn = document.getElementById('preview-btn');

  if (itemsEl) itemsEl.textContent = String(filled.length);
  if (tonsEl) tonsEl.textContent = fmtTons(totalTons);
  if (wageEl) wageEl.textContent = `¥${fmtMoney(totalWage)}`;
  if (avgEl) {
    avgEl.textContent = wCount > 0
      ? `${wCount}人平分 · 人均 ${fmtTons(totalTons / wCount)} 吨 / ¥${fmtMoney(totalWage / wCount)}`
      : (isDesktop() ? '请先在左侧选择参与工人' : '请先选择参与工人');
  }
  if (pvBtn) {
    pvBtn.textContent = isDesktop() ? `预览查重 (${filled.length}条)` : `预览 (${filled.length})`;
    pvBtn.disabled = filled.length === 0 || wCount === 0;
  }
}

function bindEntryEvents() {
  const draft = currentDraft();
  const dEl = document.getElementById('entry-date');
  if (dEl) dEl.addEventListener('change', e => { draft.workDate = e.target.value || todayStr(); });

  const crEl = document.getElementById('entry-common-remark');
  if (crEl) crEl.addEventListener('input', e => { draft.commonRemark = e.target.value; });

  const shEl = document.getElementById('entry-shift');
  if (shEl) shEl.addEventListener('change', e => { draft.shift = e.target.value; });

  const mcEl = document.getElementById('entry-machine');
  if (mcEl) mcEl.addEventListener('change', e => { draft.machineModel = e.target.value; });

  const ws = document.getElementById('worker-search');
  if (ws) {
    ws.addEventListener('input', e => {
      state.workerSearch = e.target.value;
      const box = document.getElementById('worker-chips');
      if (box) {
        box.innerHTML = workerChipsHTML(isDesktop() ? 'pc-worker-chip' : 'm-worker-chip', !isDesktop());
        bindWorkerChipClicks();
      }
    });
  }
  bindWorkerChipClicks();

  const ps = document.getElementById('product-search');
  if (ps) {
    ps.addEventListener('input', e => {
      state.productSearch = e.target.value;
      refreshProductRowsInPlace();
    });
  }

  bindProductRowEvents();
}

function refreshProductRowsInPlace() {
  if (isDesktop()) {
    const tbody = document.getElementById('ledger-tbody');
    if (tbody) tbody.innerHTML = desktopTableRowsHTML();
  } else {
    const listBox = document.getElementById('product-list');
    if (listBox) listBox.innerHTML = mobileProductRowsHTML();
  }
  bindProductRowEvents();
  updateLiveTotals();
}

function bindProductRowEvents() {
  const draft = currentDraft();
  document.querySelectorAll('.ton-input').forEach(inp => {
    inp.addEventListener('wheel', e => e.target.blur(), { passive: true });
    inp.addEventListener('input', e => {
      const pname = e.target.dataset.prod;
      const price = Number(e.target.dataset.price) || 0;
      if (!draft.lines[pname]) draft.lines[pname] = { tonnage: '', remark: '', remarkOpen: false, loadUnload: '' };
      draft.lines[pname].tonnage = e.target.value;

      const tons = Number(e.target.value);
      const valid = Number.isFinite(tons) && tons > 0;
      const rowEl = e.target.closest('[data-row-prod]');
      if (rowEl) rowEl.classList.toggle('filled', valid);
      e.target.classList.toggle('filled', valid);

      if (isDesktop()) {
        const subCell = rowEl && rowEl.querySelector('.sub-cell');
        if (subCell) {
          subCell.textContent = valid ? `¥${fmtMoney(roundHalfUpNum(tons * price, 2))}` : '--';
          subCell.classList.toggle('filled', valid);
        }
      } else {
        const subEl = rowEl && rowEl.querySelector('.sub-amt');
        if (subEl) {
          subEl.style.display = valid ? '' : 'none';
          subEl.textContent = valid ? `小计 ¥${fmtMoney(roundHalfUpNum(tons * price, 2))}` : '';
        }
      }
      updateLiveTotals();
    });
  });

  document.querySelectorAll('[data-toggle-remark]').forEach(btn => {
    btn.addEventListener('click', () => {
      const pname = btn.dataset.toggleRemark;
      if (!draft.lines[pname]) draft.lines[pname] = { tonnage: '', remark: '', remarkOpen: false, loadUnload: '' };
      draft.lines[pname].remarkOpen = !draft.lines[pname].remarkOpen;
      const rowEl = btn.closest('[data-row-prod]');
      const drawer = rowEl && rowEl.querySelector('.m-remark-drawer');
      if (drawer) drawer.classList.toggle('open', draft.lines[pname].remarkOpen);
      if (draft.lines[pname].remarkOpen && drawer) {
        const box = drawer.querySelector('.remark-input');
        if (box) box.focus();
      }
    });
  });

  document.querySelectorAll('.remark-input').forEach(inp => {
    inp.addEventListener('input', e => {
      const pname = e.target.dataset.prod;
      if (!draft.lines[pname]) draft.lines[pname] = { tonnage: '', remark: '', remarkOpen: true, loadUnload: '' };
      draft.lines[pname].remark = e.target.value;
      const hasRemark = !!e.target.value.trim();
      const rowEl = e.target.closest('[data-row-prod]');
      const btn = rowEl && rowEl.querySelector('[data-toggle-remark]');
      if (btn) {
        btn.classList.toggle('has-remark', hasRemark);
        btn.textContent = hasRemark ? '已填备注' : '+备注';
      }
    });
  });

  document.querySelectorAll('[data-op-prod]').forEach(btn => {
    btn.addEventListener('click', () => {
      const pname = btn.dataset.opProd;
      if (!draft.lines[pname]) draft.lines[pname] = { tonnage: '', remark: '', remarkOpen: false, loadUnload: '' };
      const cur = draft.lines[pname].loadUnload || state.entry.loading.loadUnload;
      const nxt = cur === '装货' ? '卸货' : '装货';
      draft.lines[pname].loadUnload = nxt;
      refreshProductRowsInPlace();
    });
  });

  document.querySelectorAll('[data-star-prod]').forEach(btn => {
    btn.addEventListener('click', () => togglePin(btn.dataset.starProd));
  });
}

function bindWorkerChipClicks() {
  const draft = currentDraft();
  document.querySelectorAll('#worker-chips [data-worker]').forEach(ch => {
    ch.addEventListener('click', () => {
      const name = ch.dataset.worker;
      if (draft.workers.has(name)) draft.workers.delete(name);
      else draft.workers.add(name);
      const isSelected = draft.workers.has(name);
      ch.classList.toggle('active', isSelected);
      if (!isDesktop()) {
        ch.textContent = (isSelected ? '✓ ' : '') + name;
      }
      const badgeEl = document.getElementById('worker-count-badge');
      if (badgeEl) badgeEl.textContent = `已选 ${draft.workers.size} 人`;
      const textEl = document.getElementById('selected-workers-text');
      if (textEl) {
        const names = Array.from(draft.workers);
        textEl.textContent = names.length ? names.join('、') : '未选择工人';
      }
      updateLiveTotals();
    });
  });
}

function bindExcelEvents() {
  const drop = document.getElementById('excel-drop');
  const fileInput = document.getElementById('excel-file');
  if (drop && fileInput) {
    drop.addEventListener('click', e => {
      if (e.target !== fileInput) fileInput.click();
    });
    drop.addEventListener('dragover', e => { e.preventDefault(); drop.classList.add('dragover'); });
    drop.addEventListener('dragleave', () => drop.classList.remove('dragover'));
    drop.addEventListener('drop', e => {
      e.preventDefault();
      drop.classList.remove('dragover');
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]) {
        uploadExcelFile(e.dataTransfer.files[0]);
      }
    });
    fileInput.addEventListener('change', e => {
      if (e.target.files && e.target.files[0]) uploadExcelFile(e.target.files[0]);
    });
  }
  const skipEl = document.getElementById('excel-skip-err');
  if (skipEl) {
    skipEl.addEventListener('change', e => {
      state.excelAllowSkipErrors = e.target.checked;
      renderMain();
    });
  }
}

function bindLedgerEvents() {
  const d = document.getElementById('ledger-date');
  const s = document.getElementById('ledger-shift');
  const p = document.getElementById('ledger-prod');
  if (d) d.addEventListener('change', e => { state.ledgerDate = e.target.value || todayStr(); });
  if (s) s.addEventListener('change', e => { state.ledgerShift = e.target.value; });
  if (p) p.addEventListener('change', e => { state.ledgerProduct = e.target.value; });
}

function bindPreviewModalEvents() {
  const pm = state.previewModal;
  if (!pm) return;
  document.querySelectorAll('.pv-chk').forEach(chk => {
    chk.addEventListener('change', e => {
      const idx = Number(e.target.dataset.pvIdx);
      if (e.target.checked) pm.selectedIds.add(idx);
      else pm.selectedIds.delete(idx);
      renderMain();
    });
  });
}

function bindResumeModalEvents() {
  const rm = state.resumeModal;
  if (!rm) return;
  document.querySelectorAll('.rm-chk').forEach(chk => {
    chk.addEventListener('change', e => {
      const id = e.target.dataset.rmId;
      if (e.target.checked) rm.selectedIds.add(id);
      else rm.selectedIds.delete(id);
      renderMain();
    });
  });
}

/* ==================== 业务接口调用（严格沿用既有接口与逻辑） ==================== */

async function previewWebEntry() {
  const wt = state.workerType;
  const draft = currentDraft();
  const filled = getFilledEntryItems();
  if (!draft.workers.size) return toast('请先选择参与工人', 'err');
  if (wt === 'production' && !draft.shift) return toast('请选择班次', 'err');
  if (!filled.length) return toast('请至少填写一个产品的吨数', 'err');

  const body = {
    worker_type: wt,
    work_date: draft.workDate,
    worker_names: Array.from(draft.workers),
    shift: wt === 'production' ? draft.shift : '',
    machine_model: wt === 'production' ? draft.machineModel : '',
    load_unload: wt === 'loading' ? draft.loadUnload : '',
    common_remark: draft.commonRemark,
    items: filled.map(x => ({
      product: x.product,
      tonnage: x.tonnage,
      remark: x.remark,
      load_unload: wt === 'loading' ? x.loadUnload : '',
    })),
  };

  const btn = document.getElementById('preview-btn');
  if (btn) { btn.disabled = true; btn.textContent = '查重中…'; }
  try {
    const pvRes = await api('/api/local/entry/preview', {
      method: 'POST',
      body: JSON.stringify(body),
    });
    await openDedupPreview('web', pvRes.items);
  } catch (err) {
    toast(err.message, 'err');
    updateLiveTotals();
  } finally {
    const b = document.getElementById('preview-btn');
    if (b) b.disabled = false;
  }
}

async function uploadExcelFile(file) {
  if (!file.name.toLowerCase().endsWith('.xlsx')) return toast('仅支持 .xlsx 文件', 'err');
  const fd = new FormData();
  fd.append('file', file);
  try {
    const res = await api('/api/local/excel/parse', { method: 'POST', body: fd });
    state.excelParse = res;
    state.excelAllowSkipErrors = false;
    renderMain();
    toast(res.error_count > 0 ? `校验完成：${res.error_count} 行有误` : `全部 ${res.valid_count} 行通过`, res.error_count > 0 ? 'err' : 'ok');
  } catch (err) {
    toast(err.message, 'err');
  }
}

async function previewExcel() {
  const parsed = state.excelParse;
  if (!parsed) return;
  const validRows = parsed.rows.filter(r => r.valid);
  if (!validRows.length) return toast('没有有效行', 'err');
  if (parsed.error_count > 0 && !state.excelAllowSkipErrors) return toast('请先处理错误行', 'err');

  const btn = document.getElementById('excel-preview-btn');
  if (btn) { btn.disabled = true; btn.textContent = '查重中…'; }
  try {
    await openDedupPreview('excel', validRows.map(r => ({
      payload: r.payload,
      preview: r.preview,
      warnings: r.warnings || [],
    })));
  } catch (err) {
    toast(err.message, 'err');
    renderMain();
  }
}

async function openDedupPreview(source, rawItems) {
  const dedup = await api('/api/local/dedup/check', {
    method: 'POST',
    body: JSON.stringify({
      items: rawItems.map(it => ({
        payload: it.payload,
        preview: it.preview,
        warnings: it.warnings || [],
      })),
    }),
  });
  const selectedIds = new Set();
  dedup.items.forEach(it => { if (it.default_checked) selectedIds.add(it.index); });
  state.previewModal = {
    source,
    items: dedup.items,
    counts: dedup.counts,
    selectedIds,
    refreshing: false,
    submitting: false,
  };
  renderMain();
}

async function refreshDedupInModal() {
  const pm = state.previewModal;
  if (!pm || pm.refreshing || pm.submitting) return;
  pm.refreshing = true;
  renderMain();
  try {
    const dedup = await api('/api/local/dedup/check', {
      method: 'POST',
      body: JSON.stringify({
        items: pm.items.map(it => ({
          payload: it.payload,
          preview: it.preview,
          warnings: it.warnings || [],
        })),
      }),
    });
    const nextSelected = new Set();
    dedup.items.forEach(it => { if (it.default_checked) nextSelected.add(it.index); });
    pm.items = dedup.items;
    pm.counts = dedup.counts;
    pm.selectedIds = nextSelected;
    toast('查重已刷新', 'ok');
  } catch (err) {
    toast(err.message, 'err');
  } finally {
    if (state.previewModal) state.previewModal.refreshing = false;
    renderMain();
  }
}

async function confirmSubmit() {
  const pm = state.previewModal;
  if (!pm || pm.submitting || !pm.selectedIds.size) return;
  pm.submitting = true;
  renderMain();
  try {
    const job = await api('/api/local/submit', {
      method: 'POST',
      body: JSON.stringify({
        source: pm.source,
        items: pm.items.map(it => ({
          payload: it.payload,
          preview: it.preview,
          dedup_status: it.dedup_status,
          selected: pm.selectedIds.has(it.index),
        })),
      }),
    });
    if (pm.source === 'web') {
      const succProducts = new Set(
        (job.items || []).filter(x => x.status === 'success').map(x => x.preview.product)
      );
      const wt = state.workerType;
      succProducts.forEach(pName => { delete state.entry[wt].lines[pName]; });
    }
    state.previewModal = null;
    state.ledgerData = null;
    await loadJobs();
    state.activeTab = 'receipts';
    renderMain();
    if (job.status === 'completed' && job.reconciliation && job.reconciliation.all_matched) {
      toast('提交成功且核账一致', 'ok');
    } else if (job.status === 'needs_verification') {
      toast('遇到响应超时，请先查后补核实', 'err');
    } else {
      toast('提交已停止，请查看状态', 'err');
    }
  } catch (err) {
    if (state.previewModal) state.previewModal.submitting = false;
    renderMain();
    toast(err.message, 'err');
  }
}

async function loadJobs() {
  try {
    const res = await api('/api/local/jobs');
    state.jobs = res.jobs || [];
    state.jobsLoaded = true;
    renderMain();
  } catch (err) {
    toast(err.message, 'err');
  }
}

async function startCheckResume(jobId) {
  try {
    const res = await api(`/api/local/jobs/${encodeURIComponent(jobId)}/check-resume`, { method: 'POST' });
    await loadJobs();
    if (res.promoted_count > 0 && (!res.candidates || res.candidates.length === 0)) {
      toast(`已核对原站：${res.promoted_count} 条已入库，自动核销成功`, 'ok');
      return;
    }
    const selectedIds = new Set((res.candidates || []).map(c => c.item_id));
    state.resumeModal = {
      jobId,
      promotedCount: res.promoted_count || 0,
      promoted: res.promoted || [],
      candidates: res.candidates || [],
      selectedIds,
      submitting: false,
    };
    renderMain();
  } catch (err) {
    toast(err.message, 'err');
  }
}

async function confirmResume() {
  const rm = state.resumeModal;
  if (!rm || rm.submitting || !rm.selectedIds.size) return;
  rm.submitting = true;
  renderMain();
  try {
    const job = await api(`/api/local/jobs/${encodeURIComponent(rm.jobId)}/resume`, {
      method: 'POST',
      body: JSON.stringify({ item_ids: Array.from(rm.selectedIds) }),
    });
    state.resumeModal = null;
    state.ledgerData = null;
    await loadJobs();
    toast(job.status === 'completed' && job.reconciliation && job.reconciliation.all_matched ? '续传完成且核账一致' : '续传已结束', job.status === 'completed' ? 'ok' : 'err');
  } catch (err) {
    if (state.resumeModal) state.resumeModal.submitting = false;
    renderMain();
    toast(err.message, 'err');
  }
}

async function loadLedger() {
  try {
    const qs = new URLSearchParams({ work_date: state.ledgerDate });
    if (state.ledgerShift) qs.set('shift', state.ledgerShift);
    if (state.ledgerProduct) qs.set('product', state.ledgerProduct);
    state.ledgerData = await api('/api/local/records/mine?' + qs.toString());
    renderMain();
  } catch (err) {
    toast(err.message, 'err');
  }
}

function findLedgerBatch(batchId) {
  const batches = (state.ledgerData && state.ledgerData.batches) || [];
  return batches.find(b => b.batch_id === batchId) || null;
}

function openEditRecord(batchId) {
  const b = findLedgerBatch(batchId);
  if (!b) return toast('未找到该记录，请先刷新查账', 'err');
  const wt = b.worker_type === 'loading' ? 'loading' : 'production';
  state.editModal = {
    batch: b,
    workerSearch: '',
    submitting: false,
    form: {
      workerType: wt,
      workDate: b.work_date || state.ledgerDate,
      shift: b.shift || '',
      machineModel: b.machine_model || '',
      productionProduct: b.production_product || '',
      loadUnload: b.load_unload === '卸货' ? '卸货' : '装货',
      loadingProduct: b.loading_product || '',
      tonnage: b.total_tonnage != null ? String(b.total_tonnage) : '',
      remark: b.remark || '',
      workers: new Set(b.worker_names || []),
    },
  };
  renderMain();
}

function openDeleteRecord(batchId) {
  const b = findLedgerBatch(batchId);
  if (!b) return toast('未找到该记录，请先刷新查账', 'err');
  state.deleteModal = { batch: b, submitting: false };
  renderMain();
}

function updateEditPreviewStrip() {
  const em = state.editModal;
  if (!em) return;
  const f = em.form;
  const unitPrice = resolveEditUnitPrice(em);
  const tons = Number(f.tonnage);
  const validTons = Number.isFinite(tons) && tons > 0 ? tons : 0;
  const totalWage = roundHalfUpNum(validTons * unitPrice, 2);
  const wCount = f.workers.size;
  const perText = wCount > 0 ? `人均 ${fmtTons(validTons / wCount)} 吨 / ¥${fmtMoney(totalWage / wCount)}` : '请选择工人';
  const strip = document.getElementById('edit-preview-strip');
  if (strip) {
    strip.innerHTML = `<span>单价 ¥${fmtMoney(unitPrice)} · 合计 <strong style="color:var(--brand)">¥${fmtMoney(totalWage)}</strong></span><span style="color:var(--ink-secondary)">${wCount} 人 · ${perText}</span>`;
  }
  const cntEl = document.getElementById('edit-worker-count');
  if (cntEl) cntEl.textContent = `已选 ${wCount} 人`;
}

function bindEditWorkerChipClicks() {
  const em = state.editModal;
  if (!em) return;
  const desktopMode = isDesktop();
  document.querySelectorAll('#edit-worker-chips [data-edit-worker]').forEach(btn => {
    btn.addEventListener('click', () => {
      if (em.submitting) return;
      const name = btn.dataset.editWorker;
      if (em.form.workers.has(name)) em.form.workers.delete(name);
      else em.form.workers.add(name);
      const active = em.form.workers.has(name);
      btn.classList.toggle('active', active);
      if (!desktopMode) btn.textContent = (active ? '✓ ' : '') + name;
      updateEditPreviewStrip();
    });
  });
}

function bindEditModalEvents() {
  const em = state.editModal;
  if (!em) return;
  const f = em.form;
  const dEl = document.getElementById('edit-date');
  if (dEl) dEl.addEventListener('change', e => { f.workDate = e.target.value; });

  const sEl = document.getElementById('edit-shift');
  if (sEl) sEl.addEventListener('change', e => { f.shift = e.target.value; });

  const mEl = document.getElementById('edit-machine');
  if (mEl) mEl.addEventListener('change', e => { f.machineModel = e.target.value; });

  const pEl = document.getElementById('edit-product');
  if (pEl) {
    pEl.addEventListener('change', e => {
      if (f.workerType === 'production') f.productionProduct = e.target.value;
      else f.loadingProduct = e.target.value;
      updateEditPreviewStrip();
    });
  }

  const tEl = document.getElementById('edit-tonnage');
  if (tEl) {
    tEl.addEventListener('wheel', e => e.target.blur(), { passive: true });
    tEl.addEventListener('input', e => {
      f.tonnage = e.target.value;
      updateEditPreviewStrip();
    });
  }

  const rEl = document.getElementById('edit-remark');
  if (rEl) rEl.addEventListener('input', e => { f.remark = e.target.value; });

  const wsEl = document.getElementById('edit-worker-search');
  if (wsEl) {
    wsEl.addEventListener('input', e => {
      em.workerSearch = e.target.value;
      const box = document.getElementById('edit-worker-chips');
      if (box) {
        box.innerHTML = editWorkerChipsHTML(em, isDesktop());
        bindEditWorkerChipClicks();
      }
    });
  }
  bindEditWorkerChipClicks();
}

async function confirmEditRecord() {
  const em = state.editModal;
  if (!em || em.submitting) return;
  const f = em.form;
  const workers = Array.from(f.workers);
  if (!workers.length) return toast('请至少选择一名工人', 'err');
  const tons = Number(f.tonnage);
  if (!Number.isFinite(tons) || tons <= 0) return toast('请输入大于 0 的吨数', 'err');
  if (!f.workDate) return toast('请选择工作日期', 'err');
  if (f.workerType === 'production' && !f.shift.trim()) return toast('请选择班次', 'err');
  if (f.workerType === 'production' && !f.productionProduct.trim()) return toast('请选择生产产品', 'err');
  if (f.workerType === 'loading' && !f.loadingProduct.trim()) return toast('请选择产品名称', 'err');

  em.submitting = true;
  renderMain();
  try {
    const body = {
      worker_type: f.workerType,
      work_date: f.workDate,
      worker_names: workers,
      tonnage: tons,
      shift: f.workerType === 'production' ? f.shift : '',
      machine_model: f.workerType === 'production' ? f.machineModel : '',
      production_product: f.workerType === 'production' ? f.productionProduct : '',
      load_unload: f.workerType === 'loading' ? f.loadUnload : '',
      loading_product: f.workerType === 'loading' ? f.loadingProduct : '',
      remark: f.remark || '',
    };
    await api(`/api/local/records/${encodeURIComponent(em.batch.batch_id)}/edit`, {
      method: 'POST',
      body: JSON.stringify(body),
    });
    const dateChanged = f.workDate !== state.ledgerDate;
    state.editModal = null;
    await loadLedger();
    toast(dateChanged ? `已保存修改（日期已调整至 ${f.workDate}）` : '已保存修改', 'ok');
  } catch (err) {
    if (state.editModal) state.editModal.submitting = false;
    renderMain();
    toast(err.message, 'err');
  }
}

async function confirmDeleteRecord() {
  const dm = state.deleteModal;
  if (!dm || dm.submitting) return;
  dm.submitting = true;
  renderMain();
  try {
    await api(`/api/local/records/${encodeURIComponent(dm.batch.batch_id)}`, {
      method: 'DELETE',
    });
    state.deleteModal = null;
    await loadLedger();
    toast('已删除记录', 'ok');
  } catch (err) {
    if (state.deleteModal) state.deleteModal.submitting = false;
    renderMain();
    toast(err.message, 'err');
  }
}

async function togglePin(productName) {
  const list = (state.pinned[state.workerType] || []).slice();
  const idx = list.indexOf(productName);
  if (idx >= 0) list.splice(idx, 1);
  else list.unshift(productName);
  try {
    state.pinned = await api('/api/local/pinned', {
      method: 'PUT',
      body: JSON.stringify({ worker_type: state.workerType, products: list }),
    });
    refreshProductRowsInPlace();
  } catch (err) {
    toast(err.message, 'err');
  }
}

async function saveCurrentGroup() {
  const draft = currentDraft();
  if (!draft.workers.size) return toast('请先选择至少一名工人', 'err');
  const name = window.prompt('请输入常用班组名称：');
  if (!name || !name.trim()) return;
  try {
    const res = await api('/api/local/groups', {
      method: 'POST',
      body: JSON.stringify({ name: name.trim(), worker_names: Array.from(draft.workers) }),
    });
    state.groups = res.groups || [];
    renderMain();
    toast('已保存常用班组', 'ok');
  } catch (err) {
    toast(err.message, 'err');
  }
}

function applyGroup(gid) {
  const g = state.groups.find(x => x.id === gid);
  if (!g) return;
  const validSet = new Set((state.session.options && state.session.options.worker_names) || []);
  const matched = (g.worker_names || []).filter(n => validSet.has(n));
  currentDraft().workers = new Set(matched);
  renderMain();
  toast(`已选中 ${matched.length} 人`, 'ok');
}

async function deleteGroup(gid) {
  if (!window.confirm('确定删除这个常用班组吗？')) return;
  try {
    const res = await api(`/api/local/groups/${encodeURIComponent(gid)}`, { method: 'DELETE' });
    state.groups = res.groups || [];
    renderMain();
    toast('已删除班组', 'ok');
  } catch (err) {
    toast(err.message, 'err');
  }
}

window.HelperApp = {
  copyText,
  toggleQr() { state.showQr = !state.showQr; renderMain(); },
  switchTab(tab) { state.activeTab = tab; renderMain(); },
  switchWorkerType(wt) { state.workerType = wt; renderMain(); },
  setEntryDate(d) { currentDraft().workDate = d; renderMain(); },
  setDefaultLoadUnload(val) {
    state.entry.loading.loadUnload = val;
    renderMain();
    toast(`默认作业已切换为：${val}`, 'ok');
  },
  toggleMobileWorkerEditor() {
    state.mobileWorkerEditorOpen = !state.mobileWorkerEditorOpen;
    const editor = document.getElementById('worker-editor');
    const btn = document.getElementById('m-toggle-workers-btn');
    if (editor) editor.classList.toggle('hidden', !state.mobileWorkerEditorOpen);
    if (btn) btn.textContent = state.mobileWorkerEditorOpen ? '收起名单' : '调整名单';
  },
  toggleOnlyFilled() { state.onlyFilled = !state.onlyFilled; refreshProductRowsInPlace(); },
  clearLines() { currentDraft().lines = {}; state.onlyFilled = false; refreshProductRowsInPlace(); },
  clearWorkers() { currentDraft().workers.clear(); renderMain(); },
  saveCurrentGroup,
  applyGroup,
  deleteGroup,
  previewWebEntry,
  downloadTemplate() { window.location.href = '/api/local/excel/template'; },
  previewExcel,
  refreshDedup: refreshDedupInModal,
  closePreview() {
    if (state.previewModal && state.previewModal.submitting) return;
    state.previewModal = null;
    renderMain();
  },
  confirmSubmit,
  reloadJobs: loadJobs,
  startCheckResume,
  closeResume() {
    if (state.resumeModal && state.resumeModal.submitting) return;
    state.resumeModal = null;
    renderMain();
  },
  confirmResume,
  async refreshOptions() {
    try {
      state.session = await api('/api/local/options/refresh', { method: 'POST' });
      renderMain();
      toast('已刷新最新单价', 'ok');
    } catch (err) {
      toast(err.message, 'err');
    }
  },
  async logout() {
    if (!window.confirm('确定退出登录？退出后电脑和手机均需重新登录。')) return;
    try { await api('/api/local/auth/logout', { method: 'POST' }); } catch (e) {}
    if (state.session) state.session.logged_in = false;
    state.entry.production.workers.clear();
    state.entry.loading.workers.clear();
    state.previewModal = null;
    state.resumeModal = null;
    state.editModal = null;
    state.deleteModal = null;
    state.ledgerData = null;
    render();
    toast('已安全退出', 'ok');
  },
  async shutdownApp() {
    if (!window.confirm('确定要彻底关闭「计件批量录入助手」后台服务吗？关闭后登录状态会立即清空，下次使用重新双击桌面图标即可。')) {
      return;
    }
    try {
      await api('/api/shutdown', { method: 'POST' });
      state.shutdownDone = true;
      render();
    } catch (err) {
      if (err && err.name === 'TypeError') {
        state.shutdownDone = true;
        render();
        return;
      }
      toast((err && err.message) || '关闭后台服务失败', 'err');
    }
  },
  setLedgerDate(d) { state.ledgerDate = d; loadLedger(); },
  queryLedger() { loadLedger(); },
  openEditRecord,
  closeEditRecord() {
    if (state.editModal && state.editModal.submitting) return;
    state.editModal = null;
    renderMain();
  },
  setEditLoadUnload(val) {
    if (!state.editModal || state.editModal.submitting) return;
    state.editModal.form.loadUnload = val;
    renderMain();
  },
  confirmEditRecord,
  openDeleteRecord,
  closeDeleteRecord() {
    if (state.deleteModal && state.deleteModal.submitting) return;
    state.deleteModal = null;
    renderMain();
  },
  confirmDeleteRecord,
};

boot();
