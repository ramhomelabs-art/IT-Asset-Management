// ── Core State, Auth, Theme, Navigation, Alerts & Shared Helpers ─────────────
let state = { user: null, brand: {}, assetIdConfig: {}, siteMappings: {}, assets: [], storage: [], handovers: [], lists: {}, apex: {}, historyLogs: [], approvals: [], rbac: { roles: [], pages: [] }, alerts: [] };

let _toastTimer = null;
const TOAST_ICONS = {
  success: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><polyline points="20 6 9 17 4 12"/></svg>',
  error: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg>',
  warn: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>',
  info: '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>',
};

const toast = (msg, tone = 'success') => {
  const el = document.getElementById('toast');
  if (!el) return;
  if (_toastTimer) clearTimeout(_toastTimer);
  el.className = `toast show t-${tone}`;
  el.innerHTML = `${TOAST_ICONS[tone] || TOAST_ICONS.info}<span>${String(msg || '').replace(/</g, '&lt;')}</span>`;
  _toastTimer = setTimeout(() => {
    el.classList.remove('show');
    el.style.display = '';
  }, 3200);
};

function clearInlineErr(elId) {
  const el = document.getElementById(elId);
  if (el) { el.textContent = ''; el.classList.add('hidden'); }
}

function showInlineErr(elId, msg, shakeTargetSelector = null) {
  const el = document.getElementById(elId);
  if (el) {
    el.textContent = msg || 'An error occurred';
    el.classList.remove('hidden');
  }
  if (shakeTargetSelector) {
    const box = document.querySelector(shakeTargetSelector);
    if (box) {
      box.classList.remove('shake');
      void box.offsetWidth;
      box.classList.add('shake');
    }
  }
}

const UI_DLG_ICONS = {
  info: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="10"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>',
  success: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>',
  warn: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>',
  danger: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg>',
  error: '<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><circle cx="12" cy="12" r="10"/><line x1="15" y1="9" x2="9" y2="15"/><line x1="9" y1="9" x2="15" y2="15"/></svg>',
};

function openUiDialog({ mode = 'alert', title = 'Notice', message = '', tone = 'info', okText = 'OK', cancelText = 'Cancel', placeholder = '', defaultValue = '', inputType = 'text' } = {}) {
  const triggerBtn = _pendingClickBtn;
  const backdrop = document.getElementById('ui-dialog-backdrop');
  if (!backdrop) return Promise.resolve(mode === 'confirm' ? false : null);

  const icoEl = document.getElementById('ui-dlg-ico');
  const titleEl = document.getElementById('ui-dlg-title');
  const msgEl = document.getElementById('ui-dlg-msg');
  const inpWrap = document.getElementById('ui-dlg-input-wrap');
  const inp = document.getElementById('ui-dlg-input');
  const okBtn = document.getElementById('ui-dlg-ok');
  const cancelBtn = document.getElementById('ui-dlg-cancel');

  icoEl.className = `ui-dlg-ico tone-${tone}`;
  icoEl.innerHTML = UI_DLG_ICONS[tone] || UI_DLG_ICONS.info;
  titleEl.textContent = title;
  msgEl.textContent = message;

  okBtn.className = `btn ${tone === 'danger' ? 'btn-danger' : 'btn-primary'}`;
  okBtn.textContent = okText;
  cancelBtn.textContent = cancelText;
  cancelBtn.classList.toggle('hidden', mode === 'alert');

  if (mode === 'prompt') {
    inpWrap.classList.remove('hidden');
    inp.type = inputType;
    inp.placeholder = placeholder;
    inp.value = defaultValue;
  } else {
    inpWrap.classList.add('hidden');
    inp.value = '';
  }

  backdrop.classList.add('open');

  return new Promise((resolve) => {
    const cleanup = (result, restoreBtn = false) => {
      backdrop.classList.remove('open');
      okBtn.onclick = null;
      cancelBtn.onclick = null;
      inp.onkeydown = null;
      document.removeEventListener('keydown', onKey);
      if (restoreBtn && triggerBtn) {
        _pendingClickBtn = triggerBtn;
        setTimeout(() => { if (_pendingClickBtn === triggerBtn) _pendingClickBtn = null; }, 0);
      }
      resolve(result);
    };
    const confirmAction = () => {
      if (mode === 'prompt') cleanup(inp.value, true);
      else if (mode === 'confirm') cleanup(true, true);
      else cleanup(undefined, false);
    };
    const cancelAction = () => {
      cleanup(mode === 'prompt' ? null : false, false);
    };
    const onKey = (e) => {
      if (e.key === 'Escape') { e.preventDefault(); cancelAction(); }
      else if (e.key === 'Enter' && mode !== 'prompt') { e.preventDefault(); confirmAction(); }
    };
    okBtn.onclick = confirmAction;
    cancelBtn.onclick = cancelAction;
    inp.onkeydown = (e) => { if (e.key === 'Enter') { e.preventDefault(); confirmAction(); } };
    document.addEventListener('keydown', onKey);
    setTimeout(() => { (mode === 'prompt' ? inp : okBtn).focus(); }, 30);
  });
}

const uiAlert = (message, opts = {}) => {
  const isErr = opts.tone === 'error' || opts.tone === 'danger';
  return openUiDialog({
    mode: 'alert',
    title: opts.title || (isErr ? 'Action Failed' : 'Notice'),
    message,
    tone: opts.tone || 'error',
    okText: opts.okText || 'OK',
  });
};

const uiConfirm = (message, opts = {}) => openUiDialog({
  mode: 'confirm',
  title: opts.title || 'Confirm Action',
  message,
  tone: opts.tone || 'danger',
  okText: opts.okText || 'Confirm',
  cancelText: opts.cancelText || 'Cancel',
});

const uiPrompt = (message, opts = {}) => openUiDialog({
  mode: 'prompt',
  title: opts.title || 'Enter Details',
  message,
  tone: opts.tone || 'info',
  okText: opts.okText || 'Submit',
  cancelText: opts.cancelText || 'Cancel',
  placeholder: opts.placeholder || '',
  defaultValue: opts.defaultValue || '',
  inputType: opts.inputType || 'text',
});

let _pendingClickBtn = null;

const BUTTON_ACTION_RULES = [
  { match: /\blogout\b/i, verb: 'Signing out...', successVerb: 'Signed out' },
  { match: /\b(delete|remove)\w*|\w*Scrap\w*/i, verb: 'Deleting...', successVerb: 'Deleted' },
  { match: /\brestore\w*/i, verb: 'Restoring...', successVerb: 'Restored' },
  { match: /\bcreateBackup\w*/i, verb: 'Backing up...', successVerb: 'Backed up' },
  { match: /\b(upload|import)\w*|submitBulkImport/i, verb: 'Uploading...', successVerb: 'Uploaded' },
  { match: /\b(audit|markSingle|verify)\w*|submitAuditScan/i, verb: 'Verifying...', successVerb: 'Verified' },
  { match: /\bcomplete\w*/i, verb: 'Completing...', successVerb: 'Completed' },
  { match: /\breturnToStock\b/i, verb: 'Returning...', successVerb: 'Returned' },
  { match: /\b(decideApproval|reviewMovement)\b/i, verb: 'Updating...', successVerb: 'Updated' },
  { match: /\bdispatch\w*/i, verb: 'Sending...', successVerb: 'Sent' },
  { match: /\bresetUserPw\b/i, verb: 'Resetting...', successVerb: 'Reset' },
  { match: /\bcopy\w*/i, verb: 'Copying...', successVerb: 'Copied!' },
  { match: /\b(save|update|submitChangePassword)\w*/i, verb: 'Saving...', successVerb: 'Saved' },
  { match: /\b(create|add|submit|extend)\w*/i, verb: 'Submitting...', successVerb: 'Done' },
  { match: /\b(open|load)\w*/i, verb: 'Loading...', successVerb: null },
];

function getButtonActionMeta(btn) {
  const fnHint = btn?.getAttribute('onclick') || '';
  const found = BUTTON_ACTION_RULES.find(r => r.match.test(fnHint));
  return found || { verb: 'Working...', successVerb: 'Done' };
}

function spawnRipple(btn, evt) {
  if (!btn || btn.disabled) return;
  const rect = btn.getBoundingClientRect();
  if (!rect.width || !rect.height) return;
  const size = Math.max(rect.width, rect.height);
  const ripple = document.createElement('span');
  ripple.className = 'btn-ripple';
  ripple.style.width = ripple.style.height = `${size}px`;
  const hasPointer = evt && typeof evt.clientX === 'number' && (evt.clientX !== 0 || evt.clientY !== 0);
  const x = hasPointer ? (evt.clientX - rect.left - size / 2) : (rect.width / 2 - size / 2);
  const y = hasPointer ? (evt.clientY - rect.top - size / 2) : (rect.height / 2 - size / 2);
  ripple.style.left = `${x}px`;
  ripple.style.top = `${y}px`;
  btn.appendChild(ripple);
  setTimeout(() => ripple.remove(), 550);
}

function restoreButtonState(btn) {
  if (!btn) return;
  if (btn._resetTimer) {
    clearTimeout(btn._resetTimer);
    btn._resetTimer = null;
  }
  btn.classList.remove('is-loading', 'is-success');
  btn.disabled = false;
  btn.style.minWidth = '';
  if (btn.dataset.origHtml !== undefined) {
    btn.innerHTML = btn.dataset.origHtml;
    delete btn.dataset.origHtml;
  }
}

function beginButtonBusy(btn, verb) {
  if (!btn) return;
  if (btn._resetTimer) {
    clearTimeout(btn._resetTimer);
    btn._resetTimer = null;
  }
  if (btn.dataset.origHtml === undefined) {
    btn.dataset.origHtml = btn.innerHTML;
  }
  const rect = btn.getBoundingClientRect();
  if (rect.width > 0) btn.style.minWidth = `${Math.ceil(rect.width)}px`;
  btn.classList.remove('is-success', 'btn-shake');
  btn.classList.add('is-loading');
  btn.disabled = true;
  btn.innerHTML = `<span class="btn-label"><span class="btn-spinner" aria-hidden="true"></span><span>${verb}</span></span>`;
}

function finishButtonSuccess(btn, label) {
  if (!btn || !btn.isConnected) return;
  if (!label) {
    restoreButtonState(btn);
    return;
  }
  if (btn.dataset.origHtml === undefined) {
    btn.dataset.origHtml = btn.innerHTML;
  }
  btn.classList.remove('is-loading', 'btn-shake');
  btn.classList.add('is-success');
  btn.disabled = false;
  btn.innerHTML = `<span class="btn-label"><svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg><span>${label}</span></span>`;
  btn._resetTimer = setTimeout(() => {
    if (btn.isConnected) restoreButtonState(btn);
  }, 750);
}

function shakeButton(btn) {
  if (!btn || !btn.isConnected) return;
  btn.classList.remove('btn-shake');
  void btn.offsetWidth;
  btn.classList.add('btn-shake');
  setTimeout(() => btn.classList.remove('btn-shake'), 450);
}

document.addEventListener('click', (evt) => {
  const el = evt.target.closest('.btn, .collapse-btn, .bell-btn, .telemetry-item, .hero-chip, .srv-nav-item');
  if (!el || el.disabled) return;
  if (el.id !== 'login-submit-btn') {
    spawnRipple(el, evt);
  }
  if (el.classList.contains('btn') && el.id !== 'login-submit-btn') {
    _pendingClickBtn = el;
    setTimeout(() => {
      if (_pendingClickBtn === el) _pendingClickBtn = null;
    }, 0);
  }
}, true);

document.addEventListener('keydown', (evt) => {
  if (evt.key !== 'Enter' && evt.key !== ' ') return;
  const el = evt.target.closest?.('.btn, .collapse-btn, .bell-btn, .telemetry-item, .hero-chip, .srv-nav-item');
  if (!el || el.disabled || el.id === 'login-submit-btn') return;
  spawnRipple(el, null);
  if (el.classList.contains('btn')) {
    _pendingClickBtn = el;
    setTimeout(() => {
      if (_pendingClickBtn === el) _pendingClickBtn = null;
    }, 0);
  }
}, true);

const api = async (url, opts = {}) => {
  const btn = _pendingClickBtn;
  _pendingClickBtn = null;
  const meta = btn ? getButtonActionMeta(btn) : null;
  const startedAt = Date.now();
  if (btn && !btn.classList.contains('is-loading')) {
    beginButtonBusy(btn, meta.verb);
  }

  const isFormData = typeof FormData !== 'undefined' && opts.body instanceof FormData;
  const method = String(opts.method || 'GET').toUpperCase();
  const csrfHdr = (method !== 'GET' && method !== 'HEAD' && state.csrfToken) ? { 'X-CSRF-Token': state.csrfToken } : {};
  const headers = isFormData
    ? { ...csrfHdr, ...(opts.headers || {}) }
    : { 'Content-Type': 'application/json', ...csrfHdr, ...(opts.headers || {}) };

  try {
    const res = await fetch(url, { ...opts, headers });
    const data = await res.json();
    if (btn) {
      const elapsed = Date.now() - startedAt;
      if (elapsed < 180) await new Promise((r) => setTimeout(r, 180 - elapsed));
    }
    if (!res.ok) throw new Error(data.error || 'Request failed');
    if (btn) finishButtonSuccess(btn, meta.successVerb);
    return data;
  } catch (err) {
    if (btn) {
      const elapsed = Date.now() - startedAt;
      if (elapsed < 180) await new Promise((r) => setTimeout(r, 180 - elapsed));
      restoreButtonState(btn);
      shakeButton(btn);
    }
    throw err;
  }
};

const openModal = (id) => document.getElementById(id).classList.add('open');
const closeModal = (id) => document.getElementById(id).classList.remove('open');
const hasEntPerm = (permKey) => {
  const pk = state.user?.perm_keys || [];
  const rk = state.user?.role_keys || [];
  return rk.includes('SYSTEM_ADMIN') || pk.includes(permKey);
};

const hasPerm = (page, act) => {
  if (page === 'my-assets') return Boolean(state.user);
  if (page === 'allocations') return Boolean(state.user) && (hasEntPerm('allocation.read') || hasEntPerm('approval.it.review') || hasEntPerm('ack.own.read'));
  if (page === 'audit-portal') return Boolean(state.user) && (hasEntPerm('audit.read') || hasEntPerm('document.verify'));
  if (page === 'server-config') return Boolean(state.user?.is_admin);
  return state.user?.is_admin || Boolean(state.user?.permissions?.[page]?.[act]);
};
const canEditRow = (createdBy) => state.user?.is_admin || (createdBy || '').toLowerCase() === (state.user?.username || '').toLowerCase();

function toggleSidebar() {
  document.getElementById('sidebar').classList.toggle('collapsed');
  document.getElementById('main-area').classList.toggle('expanded');
}

function statusBadge(s) {
  const map = {
    'In Stock': 'b-green', 'In Use': 'b-blue', 'Faulty': 'b-red', 'Under Repair': 'b-red', 'Lost': 'b-red',
    'Standby': 'b-purple', 'Temporary': 'b-purple', 'Replacement': 'b-purple', 'Scrap': 'b-gray',
    'OK': 'b-green', 'Completed': 'b-green', 'ReturnedToStock': 'b-green', 'Approved': 'b-green',
    'Overdue': 'b-red', 'Rejected': 'b-red', 'LOW': 'b-red',
    'Never': 'b-amber', 'Pending': 'b-amber', 'In Transit': 'b-amber', 'ApprovalRequested': 'b-amber',
    'Admin': 'b-purple', 'Staff': 'b-blue', 'Login': 'b-blue', 'Logout': 'b-gray',
    'StandbyIssue': 'b-purple', 'StandbyExtend': 'b-amber', 'Audit': 'b-blue', 'AuditScan': 'b-green',
    'IT Asset': 'b-blue', 'Accessories': 'b-purple', 'Batch': 'b-amber',
    'In Service': 'b-amber', 'Preventive': 'b-blue', 'Corrective': 'b-amber', 'RMA': 'b-purple',
    'Warranty Claim': 'b-purple', 'Expired': 'b-red', 'Expiring Soon': 'b-amber', 'Valid': 'b-green'
  };
  return `<span class="badge ${map[s] || 'b-gray'}">${s || '—'}</span>`;
}

async function loadBrand() {
  state.brand = await api('/api/settings/brand');
  document.documentElement.style.setProperty('--brand', state.brand.brand_color || '#2563EB');
  ['sb-brand-name', 'login-brand-name'].forEach(id => { const el = document.getElementById(id); if (el) el.textContent = state.brand.brand_name; });
  document.title = state.brand.brand_name;
  const bn = document.getElementById('set-brand-name'), bc = document.getElementById('set-brand-code'), bcol = document.getElementById('set-brand-color');
  if (bn) bn.value = state.brand.brand_name;
  if (bc) bc.value = state.brand.brand_code;
  if (bcol) bcol.value = state.brand.brand_color;
}

async function saveBrandSettings() {
  try {
    await api('/api/settings/brand', {
      method: 'PUT',
      body: JSON.stringify({
        brand_name: document.getElementById('set-brand-name').value,
        brand_code: document.getElementById('set-brand-code').value,
        brand_color: document.getElementById('set-brand-color').value,
      })
    });
    await loadBrand();
    toast('Branding saved');
  } catch (e) { uiAlert(e.message, { title: 'Save Brand Failed', tone: 'error' }); }
}

let liveSyncTimer = null;

function startLiveSync() {
  if (liveSyncTimer) return;
  liveSyncTimer = setInterval(async () => {
    if (!state.user || document.hidden) return;
    if (document.querySelector('.modal-backdrop.open')) return;
    try {
      await loadAlerts();
      const activeSec = document.querySelector('section[id^="tab-"]:not(.hidden)');
      const tab = activeSec ? activeSec.id.replace('tab-', '') : '';
      if (tab === 'dashboard' && typeof loadDashboard === 'function') await loadDashboard();
      else if (tab === 'assets' && typeof loadAssets === 'function') await loadAssets();
      else if (tab === 'storage' && typeof loadStorage === 'function') await loadStorage();
      else if (tab === 'standby' && typeof loadAssets === 'function') await loadAssets();
      else if (tab === 'audit' && typeof loadAudit === 'function') await loadAudit();
      else if (tab === 'movement' && typeof loadMovements === 'function') await loadMovements();
      else if (tab === 'handover' && typeof loadHandovers === 'function') await loadHandovers();
      else if (tab === 'approvals' && typeof loadApprovals === 'function') await loadApprovals();
      else if (tab === 'maintenance' && typeof loadMaintenance === 'function') await loadMaintenance();
      else if (tab === 'my-assets' && typeof loadMyAssets === 'function') await loadMyAssets();
    } catch (_) {}
  }, 8000);
}

async function init() {
  await loadBrand();
  await checkAuth();
  startLiveSync();
  setInterval(() => { if (state.user) api('/api/auth/heartbeat', { method: 'POST' }).catch(() => {}); }, 30000);
  setInterval(updateTimer, 1000);
}

async function checkAuth() {
  const me = await api('/api/auth/me');
  const ssoBtn = document.getElementById('login-sso-btn');
  if (ssoBtn) ssoBtn.classList.toggle('hidden', !me.oidc_configured);
  const localForm = document.getElementById('login-local-fields');
  if (localForm) localForm.classList.toggle('hidden', me.auth_mode === 'oidc_only');
  if (!me.authenticated) {
    state.user = null;
    state.csrfToken = '';
    resetLoginFormState();
    document.getElementById('login-screen').classList.remove('hidden');
    document.getElementById('app-shell').classList.add('hidden');
    return;
  }
  state.user = me;
  state.csrfToken = me.csrf_token || '';
  document.getElementById('login-screen').classList.add('hidden');
  document.getElementById('app-shell').classList.remove('hidden');
  const roleTitleMap = {
    SYSTEM_ADMIN: 'System Admin',
    IT_ASSET_ADMIN: 'IT Asset Admin',
    IT_ENGINEERING: 'IT Engineering',
    EMPLOYEE: 'Employee',
    MANAGER_APPROVER: 'Manager',
    AUDITOR: 'Auditor',
  };
  const rKeys = me.role_keys || [];
  const primaryRoleText = (rKeys.length ? (roleTitleMap[rKeys[0]] || rKeys[0]) : me.role) || 'User';
  const lblEl = document.getElementById('current-user-label');
  const badgeEl = document.getElementById('current-role-badge');
  lblEl.textContent = me.staff_name;
  badgeEl.textContent = rKeys.length > 1 ? `${primaryRoleText} +${rKeys.length - 1}` : primaryRoleText;
  const pill = lblEl.closest('.user-pill');
  if (pill) {
    const prettyRoles = rKeys.map(k => roleTitleMap[k] || k).join(', ') || me.role;
    pill.title = `${me.staff_name}${me.employee_id ? ` • ${me.employee_id}` : ''}\nRoles: ${prettyRoles}\nAuth: ${me.auth_method || 'Local'}`;
  }

  const navPages = ['dashboard','assets','storage','standby','movement','scrap','audit','handover','maintenance','my-assets','allocations','approvals','audit-portal','history','settings','rbac'];
  navPages.forEach(p => {
    const el = document.getElementById(`nav-${p}`);
    if (el) el.classList.toggle('hidden', !hasPerm(p, 'read'));
  });
  document.getElementById('assets-write-actions').classList.toggle('hidden', !hasPerm('assets', 'write'));
  document.getElementById('storage-write-btn').classList.toggle('hidden', !hasPerm('storage', 'write'));
  document.getElementById('standby-write-btn').classList.toggle('hidden', !hasPerm('standby', 'write'));
  document.getElementById('handover-write-btn').classList.toggle('hidden', !hasPerm('handover', 'write'));
  document.getElementById('btn-server-config')?.classList.toggle('hidden', !me.is_admin);

  const tasks = [loadAlerts()];
  if (hasPerm('dashboard', 'read')) tasks.push(loadDashboard());
  if (hasPerm('assets', 'read')) tasks.push(loadAssets());
  if (hasPerm('storage', 'read')) tasks.push(loadStorage());
  if (hasPerm('handover', 'read')) tasks.push(loadHandovers());
  if (hasPerm('approvals', 'read')) tasks.push(loadApprovals());
  tasks.push(loadLists());
  await Promise.all(tasks);

  const hashTab = (window.location.hash || '').replace('#', '').trim();
  const savedTab = localStorage.getItem('activeTab') || '';
  const candidate = [hashTab, savedTab, 'dashboard', ...navPages].find(p => p && hasPerm(p, 'read'));
  if (candidate) switchTab(candidate);
  const mc = document.getElementById('main-content');
  if (mc) mc.style.opacity = '1';
}

function updateTimer() {
  if (!state.user) return;
  const sec = (state.user.session_seconds || 0) + 1;
  state.user.session_seconds = sec;
  const m = Math.floor(sec / 60), s = sec % 60;
  document.getElementById('session-timer').textContent = `Session: ${m}m ${s}s`;
}

function togglePasswordVisibility(inputId, btn) {
  const input = document.getElementById(inputId);
  if (!input || !btn) return;
  const show = input.type === 'password';
  input.type = show ? 'text' : 'password';
  btn.classList.toggle('is-visible', show);
  btn.setAttribute('aria-pressed', show ? 'true' : 'false');
  btn.setAttribute('aria-label', show ? 'Hide password' : 'Show password');
  btn.title = show ? 'Hide password' : 'Show password';
}

function clearLoginError() {
  const errEl = document.getElementById('login-error');
  if (errEl) {
    errEl.textContent = '';
    errEl.classList.add('hidden');
  }
}

function showLoginError(msg) {
  const errEl = document.getElementById('login-error');
  const card = document.querySelector('.login-card');
  if (errEl) {
    errEl.textContent = msg || 'Sign in failed';
    errEl.classList.remove('hidden');
  }
  if (card) {
    card.classList.remove('shake');
    void card.offsetWidth;
    card.classList.add('shake');
  }
}

function setLoginButtonState(mode) {
  const btn = document.getElementById('login-submit-btn');
  if (!btn) return;
  btn.classList.remove('is-loading', 'is-success');
  if (mode === 'loading') {
    btn.disabled = true;
    btn.classList.add('is-loading');
    btn.innerHTML = '<span class="btn-label"><span class="btn-spinner" aria-hidden="true"></span><span>Signing in...</span></span>';
  } else if (mode === 'success') {
    btn.disabled = true;
    btn.classList.add('is-success');
    btn.innerHTML = '<span class="btn-label"><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg><span>Signed In</span></span>';
  } else {
    btn.disabled = false;
    btn.innerHTML = '<span class="btn-label">Sign In</span>';
  }
}

function resetLoginFormState() {
  setLoginButtonState('idle');
  clearLoginError();
  const pw = document.getElementById('login-password');
  const toggle = pw?.parentElement?.querySelector('.pw-toggle');
  if (pw) pw.type = 'password';
  if (toggle) {
    toggle.classList.remove('is-visible');
    toggle.setAttribute('aria-pressed', 'false');
    toggle.setAttribute('aria-label', 'Show password');
    toggle.title = 'Show password';
  }
}

async function submitLogin(evt) {
  const btn = document.getElementById('login-submit-btn');
  if (btn?.classList.contains('is-loading') || btn?.classList.contains('is-success')) return;

  clearLoginError();
  spawnRipple(btn, evt);
  setLoginButtonState('loading');

  const minFeedbackDelay = new Promise((r) => setTimeout(r, 240));
  try {
    await Promise.all([
      api('/api/auth/login', {
        method: 'POST',
        body: JSON.stringify({
          username: document.getElementById('login-username').value,
          password: document.getElementById('login-password').value,
        })
      }),
      minFeedbackDelay
    ]);
    setLoginButtonState('success');
    await new Promise((r) => setTimeout(r, 220));
    await checkAuth();
    resetLoginFormState();
  } catch (e) {
    await minFeedbackDelay;
    setLoginButtonState('idle');
    showLoginError(e.message);
  }
}

async function logout() { localStorage.removeItem('activeTab'); history.replaceState(null, '', '/'); await api('/api/auth/logout', { method: 'POST' }); await checkAuth(); }

async function submitChangePassword() {
  clearInlineErr('pw-error');
  const current_password = document.getElementById('pw-current')?.value || '';
  const new_password = document.getElementById('pw-new')?.value || '';
  const confirm_password = document.getElementById('pw-confirm')?.value || '';
  if (!current_password) return showInlineErr('pw-error', 'Current password is required', '#pw-modal .modal');
  if (new_password.length < 4) return showInlineErr('pw-error', 'New password must be at least 4 characters', '#pw-modal .modal');
  if (new_password !== confirm_password) return showInlineErr('pw-error', 'New passwords do not match', '#pw-modal .modal');
  try {
    await api('/api/auth/change-password', {
      method: 'POST',
      body: JSON.stringify({ current_password, new_password })
    });
    ['pw-current', 'pw-new', 'pw-confirm'].forEach(id => { const el = document.getElementById(id); if (el) el.value = ''; });
    closeModal('pw-modal'); toast('Password updated');
  } catch (e) { showInlineErr('pw-error', e.message, '#pw-modal .modal'); }
}

async function loadAlerts() {
  const d = await api('/api/alerts');
  state.alerts = d.alerts || [];
  const cnt = document.getElementById('alert-count');
  cnt.textContent = d.count; cnt.classList.toggle('hidden', d.count === 0);
  document.getElementById('alerts-list').innerHTML = state.alerts.length
    ? state.alerts.map((a, idx) => `<div class="alert-item alert-${a.severity} clickable" onclick="openAlertTarget(${idx})"><strong>${a.type}:</strong> ${a.title}<div style="color:var(--muted); margin-top:2px;">${a.detail}</div></div>`).join('')
    : '<div style="font-size:13px; color:var(--muted);">No active notifications</div>';
}

function toggleAlerts() { document.getElementById('alerts-drawer').classList.toggle('open'); }

async function openAlertTarget(idx) {
  const a = (state.alerts || [])[idx];
  if (!a) return;
  const drawer = document.getElementById('alerts-drawer');
  if (drawer) drawer.classList.remove('open');

  const tab = a.target_tab || 'dashboard';
  if (hasPerm(tab, 'read')) {
    switchTab(tab);
  }
  const q = a.target_search || '';
  if (tab === 'assets') {
    const el = document.getElementById('asset-search');
    if (el) { el.value = q; renderAssets(); }
    if (a.record_id && a.record_type === 'asset' && typeof openTimeline === 'function') openTimeline(a.record_id);
  } else if (tab === 'storage') {
    const el = document.getElementById('storage-search');
    if (el) { el.value = q; renderStorage(); }
    if (a.record_id && a.record_type === 'storage' && typeof openAccDetailModal === 'function') openAccDetailModal(a.record_id);
  } else if (tab === 'audit') {
    if (a.record_type === 'audit_acc' && typeof switchAuditMode === 'function') switchAuditMode('accessories');
    else if (typeof switchAuditMode === 'function') switchAuditMode('assets');
    const el = document.getElementById('audit-search');
    if (el) { el.value = q; if (typeof renderAudit === 'function') renderAudit(); }
  } else if (tab === 'standby') {
    if (a.record_id && typeof openTimeline === 'function') openTimeline(a.record_id);
  }
}

function switchTab(tab, el) {
  if (!hasPerm(tab, 'read')) { uiAlert('Access denied by your role permissions.', { title: 'Access Denied', tone: 'warn' }); return; }
  window.location.hash = tab;
  localStorage.setItem('activeTab', tab);
  document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));
  const navEl = el || document.getElementById(`nav-${tab === 'server-config' ? 'settings' : tab}`);
  if (navEl) navEl.classList.add('active');
  document.querySelectorAll('section[id^="tab-"]').forEach(s => s.classList.add('hidden'));
  document.getElementById(`tab-${tab}`).classList.remove('hidden');
  const titles = {
    dashboard: 'Dashboard', assets: 'IT Assets Register', storage: 'Accessories',
    standby: 'Standby', movement: 'Asset Location Movement', scrap: 'Scrap Register', audit: 'IT Asset & Accessory Audit', handover: 'Shift Handover',
    maintenance: 'Preventive Maintenance & Service Log', 'my-assets': 'My Assigned Assets',
    allocations: 'Enterprise Asset Allocations & Sign-Off', 'audit-portal': 'Audit & Compliance Verification',
    approvals: 'Change Approvals', history: 'Logs', settings: 'Settings', 'server-config': 'Server Configuration', rbac: 'Users'
  };
  document.getElementById('page-title').textContent = titles[tab] || tab;
  if (tab === 'dashboard' && typeof loadDashboard === 'function') loadDashboard();
  if (tab === 'allocations' && typeof loadAllocationsTab === 'function') loadAllocationsTab();
  if (tab === 'audit-portal' && typeof loadAuditPortalTab === 'function') loadAuditPortalTab();
  if (tab === 'audit' && typeof loadAudit === 'function') loadAudit();
  if (tab === 'movement' && typeof loadMovements === 'function') loadMovements();
  if (tab === 'maintenance' && typeof loadMaintenance === 'function') loadMaintenance();
  if (tab === 'my-assets' && typeof loadMyAssets === 'function') loadMyAssets();
  if (tab === 'approvals' && typeof loadApprovals === 'function') loadApprovals();
  if (tab === 'history' && typeof loadHistory === 'function') loadHistory();
  if (tab === 'settings') {
    if (typeof renderListsSettings === 'function') renderListsSettings();
    if (typeof renderAssetIdSettings === 'function') renderAssetIdSettings();
    if (typeof renderSiteMappingsSettings === 'function') renderSiteMappingsSettings();
  }
  if (tab === 'server-config') {
    if (typeof loadNotificationSettings === 'function') loadNotificationSettings();
    if (typeof loadBackups === 'function') loadBackups();
    if (typeof loadServerInfo === 'function') loadServerInfo();
  }
  if (tab === 'rbac' && typeof loadRbacAndUsers === 'function') loadRbacAndUsers();
}

function openServerConfigPage(section = 'email') {
  if (!state.user?.is_admin) {
    toast('Admin access required for Server Configuration');
    return;
  }
  switchTab('server-config');
  switchServerConfigSection(section);
}

function switchServerConfigSection(sec, el) {
  if (!state.user?.is_admin) return;
  document.querySelectorAll('.srv-nav-item').forEach(b => b.classList.remove('active'));
  const navBtn = el || document.getElementById(`srv-nav-${sec}`);
  if (navBtn) navBtn.classList.add('active');
  document.querySelectorAll('.srv-panel').forEach(p => p.classList.add('hidden'));
  document.getElementById(`srv-sec-${sec}`)?.classList.remove('hidden');
  if (sec === 'email' && typeof loadNotificationSettings === 'function') loadNotificationSettings();
  if (sec === 'database' && typeof loadBackups === 'function') loadBackups();
  if (sec === 'runtime' && typeof loadServerInfo === 'function') loadServerInfo();
}

function fillSelectValues(elId, values, blankLabel = null) {
  const el = document.getElementById(elId);
  if (!el) return;
  const prev = el.value;
  const uniq = Array.from(new Set((values || []).filter(Boolean)));
  el.innerHTML = (blankLabel !== null ? `<option value="">${blankLabel}</option>` : '') +
    uniq.map(v => `<option value="${v}">${v}</option>`).join('');
  if (prev && uniq.includes(prev)) el.value = prev;
}

function getAllKnownSites() {
  const fromLists = (state.lists['Site'] || []).map(x => x.value);
  const fromMaps = Object.keys(state.siteMappings || {});
  const fromAssets = (state.assets || []).map(a => a.site).filter(Boolean);
  const fromStorage = (state.storage || []).map(s => s.site).filter(Boolean);
  return Array.from(new Set([...fromLists, ...fromMaps, ...fromAssets, ...fromStorage]));
}

function getLocationsForSite(site, isStorage = false) {
  const mapped = (site && state.siteMappings?.[site]?.locations) || [];
  const fromAssets = site ? (state.assets || []).filter(a => (a.site || '') === site && a.location).map(a => a.location) : [];
  const fromStorage = site ? (state.storage || []).filter(s => (s.site || '') === site && s.location).map(s => s.location) : [];
  const merged = Array.from(new Set([...mapped, ...(isStorage ? fromStorage : fromAssets)]));
  if (merged.length) return merged;
  if (site && state.siteMappings?.[site]) return [];
  return (state.lists[isStorage ? 'Storage Location' : 'Location'] || []).map(x => x.value);
}

function getLockersForSite(site) {
  const fromStorage = (state.storage || []).filter(s => !site || (s.site || 'Bidadi - Plant') === site).map(s => s.storage_id).filter(Boolean);
  const fromAssets = (state.assets || []).filter(a => !site || (a.site || 'Bidadi - Plant') === site).map(a => a.storage_id).filter(Boolean);
  if (site) {
    const mapped = state.siteMappings?.[site]?.lockers || [];
    const combined = Array.from(new Set([...mapped, ...fromStorage, ...fromAssets]));
    if (combined.length) return combined;
    if (state.siteMappings?.[site]) return [];
  }
  const allMapped = Object.values(state.siteMappings || {}).flatMap(m => m.lockers || []);
  const fromList = (state.lists['Storage ID'] || []).map(x => x.value);
  return Array.from(new Set([...allMapped, ...fromStorage, ...fromAssets, ...fromList]));
}

const ACC_CATEGORY_DESCRIPTIONS = {
  'Keyboard & Mouse': ['Wireless Mouse', 'Wireless Keyboard', 'Keyboard & Mouse Combo', 'Wired Mouse', 'Wired Keyboard'],
  'Headset': ['Wired Headset', 'Wireless Headset', 'USB-C Headset'],
  'Cable / Adapter': ['HDMI Cable', 'DP Cable', 'USB-C to HDMI Adapter', 'Patch Cord', 'VGA Cable'],
  'Charger / Power Adapter': ['Laptop Charger', 'USB-C 65W Adapter', '90W Power Adapter'],
  'Storage Drive / Pendrive': ['USB Flash Drive', 'External SSD', 'External HDD'],
  'Docking Station': ['USB-C Dock', 'Thunderbolt Dock'],
  'Bag / Sleeve': ['Laptop Backpack', 'Laptop Sleeve'],
  'RAM / SSD / Spare': ['8GB DDR4 RAM', '16GB DDR4 RAM', '512GB NVMe SSD', 'Laptop Battery'],
  'Webcam': ['1080p USB Webcam'],
};

const ASSET_CATEGORY_DESCRIPTIONS = {
  'Laptop': ['Corporate Laptop', 'Engineering Laptop', 'Executive Ultrabook', 'Standby Laptop'],
  'Desktop': ['Corporate Desktop', 'Engineering Workstation', 'All-in-One Desktop'],
  'Monitor': ['24-inch FHD Monitor', '27-inch QHD Monitor', '32-inch 4K Monitor', 'Ultrawide Monitor'],
  'Server': ['Rack Server', 'Tower Server', 'Virtualization Host'],
  'Network Switch': ['24-Port Managed Switch', '48-Port PoE Switch', 'Core Distribution Switch'],
  'Router / Firewall': ['Next-Gen Firewall', 'Branch VPN Router', 'SD-WAN Gateway'],
  'Printer / Scanner': ['Network Laser Printer', 'Multifunction Printer/Scanner', 'Barcode Label Printer'],
  'UPS': ['Online Rack UPS', 'Desktop Line-Interactive UPS'],
  'Docking Station': ['USB-C Docking Station', 'Thunderbolt Dual-4K Dock'],
  'Thin Client': ['VDI Thin Client Terminal'],
  'Tablet / Mobile': ['Corporate Smartphone', 'Enterprise Tablet', 'iPad Pro'],
  'Other IT Asset': ['Conference AV System', 'Biometric Terminal', 'Standard IT Equipment'],
};

function getDescriptionsForAssetCategory(cat) {
  const fromAssets = (state.assets || []).filter(a => !cat || a.category === cat).map(a => a.item_description).filter(Boolean);
  const mapped = cat ? (ASSET_CATEGORY_DESCRIPTIONS[cat] || []) : Object.values(ASSET_CATEGORY_DESCRIPTIONS).flat();
  const fromLists = (state.lists['Item Description'] || []).map(x => x.value).filter(Boolean);
  return Array.from(new Set([...mapped, ...fromAssets, ...fromLists]));
}

function getDescriptionsForAccessoryCategory(cat) {
  const fromStorage = (state.storage || []).filter(s => !cat || s.category === cat).map(s => s.item_description).filter(Boolean);
  const mapped = cat ? (ACC_CATEGORY_DESCRIPTIONS[cat] || []) : Object.values(ACC_CATEGORY_DESCRIPTIONS).flat();
  const fromLists = (state.lists['Item Description'] || []).map(x => x.value).filter(Boolean);
  return Array.from(new Set([...mapped, ...fromStorage, ...fromLists]));
}

function generateNextAssetId({ isAccessory = false, site = '', category = '' } = {}) {
  const cfg = state.assetIdConfig || {};
  const sep = cfg.separator !== undefined ? cfg.separator : '-';
  const digits = Math.max(2, Number(cfg.digits || 3));
  const basePrefix = ((isAccessory ? cfg.accessory_prefix : cfg.prefix) || (isAccessory ? 'ACC' : 'AST')).trim().toUpperCase();
  const sCode = (cfg.site_codes?.[site] || site.replace(/[^A-Za-z0-9]/g, '').slice(0, 3) || 'SITE').toUpperCase();
  const cCode = (cfg.category_codes?.[category] || category.replace(/[^A-Za-z0-9]/g, '').slice(0, 3) || 'GEN').toUpperCase();
  const parts = [basePrefix];
  if (cfg.include_site !== false && site) parts.push(sCode);
  if (cfg.include_category !== false && category) parts.push(cCode);
  const fullPrefix = parts.join(sep);

  const existingIds = [
    ...(state.assets || []).map(a => a.asset_id || ''),
    ...(isAccessory ? (state.storage || []).map(s => s.asset_id || '') : []),
  ];
  const esc = fullPrefix.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const sepEsc = sep.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const rx = new RegExp(`^${esc}${sepEsc}(\\d+)$`, 'i');
  let maxNum = 0;
  existingIds.forEach(id => {
    const m = String(id).trim().match(rx);
    if (m) maxNum = Math.max(maxNum, Number(m[1]));
  });
  return `${fullPrefix}${sep}${String(maxNum + 1).padStart(digits, '0')}`;
}

async function loadLists() {
  const [lists, idCfg, siteMaps] = await Promise.all([
    api('/api/lists'),
    api('/api/settings/asset-id-config').catch(() => ({})),
    api('/api/settings/site-mappings').catch(() => ({})),
  ]);
  state.lists = lists;
  state.assetIdConfig = idCfg || {};
  state.siteMappings = siteMaps || {};
  const fillSel = (id, listName, includeBlank = false, blankLbl = null) => {
    const vals = (state.lists[listName] || []).map(x => x.value);
    fillSelectValues(id, vals, includeBlank ? (blankLbl || `All ${listName}`) : null);
  };
  fillSel('a-category', 'Category'); fillSel('a-condition', 'Condition'); fillSel('a-status', 'Status');
  fillSelectValues('a-site', getAllKnownSites());
  fillSelectValues('a-location', getLocationsForSite(document.getElementById('a-site')?.value || '', false));
  fillSelectValues('a-storage_id', getLockersForSite(document.getElementById('a-site')?.value || ''));

  fillSelectValues('s-site', getAllKnownSites());
  fillSelectValues('s-location', getLocationsForSite(document.getElementById('s-site')?.value || '', true));
  fillSelectValues('s-storage_id', getLockersForSite(document.getElementById('s-site')?.value || ''));
  const accCats = Array.from(new Set([
    ...(state.lists['Accessory Category'] || []).map(x => x.value),
    ...(state.storage || []).map(s => s.category).filter(Boolean),
  ]));
  fillSelectValues('s-category', accCats.length ? accCats : (state.lists['Category'] || []).map(x => x.value));
  const sDescList = document.getElementById('s-item_desc_list');
  if (sDescList) {
    sDescList.innerHTML = getDescriptionsForAccessoryCategory(document.getElementById('s-category')?.value || '')
      .map(v => `<option value="${v}">`).join('');
  }
  fillSel('s-condition', 'Condition');

  fillSel('h-incoming_person', 'Staff');
  fillSel('sc-reason', 'Scrap Reason'); fillSel('sc-method', 'Disposal Method');
  fillSel('asset-filter-status', 'Status', true, 'All Statuses');
  fillSel('asset-filter-cat', 'Category', true, 'All IT Categories');
  fillSelectValues('asset-filter-site', getAllKnownSites(), 'All Sites');
  fillSelectValues('asset-filter-locker', getLockersForSite(document.getElementById('asset-filter-site')?.value || ''), 'All Lockers');

  fillSelectValues('storage-filter-site', getAllKnownSites(), 'All Sites');
  fillSelectValues('storage-filter-locker', getLockersForSite(document.getElementById('storage-filter-site')?.value || ''), 'All Lockers');
  fillSelectValues('storage-filter-cat', accCats, 'All Accessory Categories');

  fillSel('l-site', 'Site');
  fillSel('l-status', 'Assign Type');
  if (typeof renderListsSettings === 'function') renderListsSettings();
  if (typeof loadAuditSettings === 'function') loadAuditSettings();
  if (typeof renderAssetIdSettings === 'function') renderAssetIdSettings();
  if (typeof renderSiteMappingsSettings === 'function') renderSiteMappingsSettings();
}

const sortState = { assets: { field: null, dir: 1 }, storage: { field: null, dir: 1 } };
const assetsNav = { site: null, locker: null, showAll: false };
const storageNav = { site: null, locker: null, showAll: false };

function applySort(rows, key) {
  const st = sortState[key];
  if (!st || !st.field) return rows;
  return [...rows].sort((a, b) => {
    const va = a[st.field] ?? '', vb = b[st.field] ?? '';
    const na = Number(va), nb = Number(vb);
    if (!Number.isNaN(na) && !Number.isNaN(nb) && va !== '' && vb !== '') return (na - nb) * st.dir;
    return String(va).localeCompare(String(vb), undefined, { numeric: true, sensitivity: 'base' }) * st.dir;
  });
}

function toggleSortHeader(key, field, thEl) {
  const st = sortState[key];
  if (st.field === field) st.dir *= -1;
  else { st.field = field; st.dir = 1; }
  const table = thEl?.closest('table');
  if (table) {
    table.querySelectorAll('th.sortable').forEach(th => th.classList.remove('sort-asc', 'sort-desc'));
    if (thEl) thEl.classList.add(st.dir === 1 ? 'sort-asc' : 'sort-desc');
  }
}

function sortAssets(field, thEl) { toggleSortHeader('assets', field, thEl); if (typeof renderAssets === 'function') renderAssets(); }
function sortStorage(field, thEl) { toggleSortHeader('storage', field, thEl); if (typeof renderStorage === 'function') renderStorage(); }

function renderSiteLockerExplorer(containerId, nav, items, getSite, getLocker, onSelectFn, showAllLabel) {
  const el = document.getElementById(containerId);
  if (!el) return;
  if (nav.showAll) {
    el.innerHTML = `<div class="crumb-bar"><span><strong>Showing:</strong> ${showAllLabel} (${items.length})</span><button class="btn btn-outline btn-sm" onclick="${onSelectFn}(null, null, false)">Back to Sites</button></div>`;
    return;
  }
  if (nav.site === null) {
    const siteCounts = {};
    items.forEach(x => { const s = getSite(x) || 'Bidadi - Plant'; siteCounts[s] = (siteCounts[s] || 0) + 1; });
    const siteCards = Object.entries(siteCounts).sort((a,b) => a[0].localeCompare(b[0])).map(([s, cnt]) =>
      `<div class="site-locker-card" onclick="${onSelectFn}('${s.replace(/'/g, "\\'")}', null, false)"><div class="sl-title">${s}</div><div class="sl-sub">${cnt} item(s) — Click to open lockers</div></div>`
    ).join('');
    el.innerHTML = `
      <div class="crumb-bar"><span><strong>Select a Site</strong> to browse lockers</span><button class="btn btn-outline btn-sm" onclick="${onSelectFn}(null, null, true)">${showAllLabel} (${items.length})</button></div>
      <div class="site-locker-grid">${siteCards || '<div style="color:var(--muted);font-size:13px;">No records found</div>'}</div>`;
    return;
  }
  const siteItems = items.filter(x => (getSite(x) || 'Bidadi - Plant') === nav.site);
  if (nav.locker === null) {
    const lockerCounts = {};
    siteItems.forEach(x => { const l = getLocker(x) || 'No Locker'; lockerCounts[l] = (lockerCounts[l] || 0) + 1; });
    const lockerCards = Object.entries(lockerCounts).sort((a,b) => a[0].localeCompare(b[0])).map(([l, cnt]) =>
      `<div class="site-locker-card" onclick="${onSelectFn}('${nav.site.replace(/'/g, "\\'")}', '${l.replace(/'/g, "\\'")}', false)"><div class="sl-title">${l}</div><div class="sl-sub">${cnt} item(s)</div></div>`
    ).join('');
    el.innerHTML = `
      <div class="crumb-bar"><span><strong>Site:</strong> ${nav.site} &rarr; <strong>Select Locker</strong></span><div style="display:flex;gap:6px;"><button class="btn btn-outline btn-sm" onclick="${onSelectFn}('${nav.site.replace(/'/g, "\\'")}', '__ALL__', false)">Show All in ${nav.site} (${siteItems.length})</button><button class="btn btn-outline btn-sm" onclick="${onSelectFn}(null, null, false)">Back to Sites</button></div></div>
      <div class="site-locker-grid">${lockerCards || '<div style="color:var(--muted);font-size:13px;">No lockers at this site</div>'}</div>`;
    return;
  }
  const lockerLabel = nav.locker === '__ALL__' ? 'All Lockers' : nav.locker;
  el.innerHTML = `<div class="crumb-bar"><span><strong>Site:</strong> ${nav.site} &rarr; <strong>Locker:</strong> ${lockerLabel}</span><div style="display:flex;gap:6px;"><button class="btn btn-outline btn-sm" onclick="${onSelectFn}('${nav.site.replace(/'/g, "\\'")}', null, false)">Back to Lockers</button><button class="btn btn-outline btn-sm" onclick="${onSelectFn}(null, null, false)">All Sites</button></div></div>`;
}

function selectAssetsNav(site, locker, showAll) { assetsNav.site = site; assetsNav.locker = locker; assetsNav.showAll = !!showAll; if (typeof renderAssets === 'function') renderAssets(); }
function selectStorageNav(site, locker, showAll) { storageNav.site = site; storageNav.locker = locker; storageNav.showAll = !!showAll; if (typeof renderStorage === 'function') renderStorage(); }
