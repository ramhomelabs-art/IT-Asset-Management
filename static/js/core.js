// ── Core State, Auth, Theme, Navigation, Alerts & Shared Helpers ─────────────
let state = { user: null, brand: {}, assets: [], storage: [], handovers: [], lists: {}, apex: {}, historyLogs: [], approvals: [], rbac: { roles: [], pages: [] }, alerts: [] };

const toast = (msg) => {
  const el = document.getElementById('toast');
  el.textContent = msg; el.style.display = 'block';
  setTimeout(() => el.style.display = 'none', 3000);
};

const api = async (url, opts = {}) => {
  const res = await fetch(url, { headers: { 'Content-Type': 'application/json' }, ...opts });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || 'Request failed');
  return data;
};

const openModal = (id) => document.getElementById(id).classList.add('open');
const closeModal = (id) => document.getElementById(id).classList.remove('open');
const hasPerm = (page, act) => page === 'my-assets' ? Boolean(state.user) : (state.user?.is_admin || Boolean(state.user?.permissions?.[page]?.[act]));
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
  } catch (e) { alert(e.message); }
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
  if (!me.authenticated) {
    state.user = null;
    document.getElementById('login-screen').classList.remove('hidden');
    document.getElementById('app-shell').classList.add('hidden');
    return;
  }
  state.user = me;
  document.getElementById('login-screen').classList.add('hidden');
  document.getElementById('app-shell').classList.remove('hidden');
  document.getElementById('current-user-label').textContent = me.staff_name;
  document.getElementById('current-role-badge').textContent = me.role;

  const navPages = ['dashboard','assets','storage','standby','movement','scrap','audit','handover','maintenance','my-assets','approvals','history','settings','rbac'];
  navPages.forEach(p => {
    const el = document.getElementById(`nav-${p}`);
    if (el) el.classList.toggle('hidden', !hasPerm(p, 'read'));
  });
  document.getElementById('assets-write-actions').classList.toggle('hidden', !hasPerm('assets', 'write'));
  document.getElementById('storage-write-btn').classList.toggle('hidden', !hasPerm('storage', 'write'));
  document.getElementById('standby-write-btn').classList.toggle('hidden', !hasPerm('standby', 'write'));
  document.getElementById('handover-write-btn').classList.toggle('hidden', !hasPerm('handover', 'write'));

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
  const candidate = [hashTab, savedTab, 'dashboard', ...navPages].find(p => p && hasPerm(p === 'server-manager' ? 'settings' : p, 'read'));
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

async function submitLogin() {
  try {
    await api('/api/auth/login', {
      method: 'POST',
      body: JSON.stringify({
        username: document.getElementById('login-username').value,
        password: document.getElementById('login-password').value,
      })
    });
    await checkAuth();
  } catch (e) { alert(e.message); }
}

async function logout() { localStorage.removeItem('activeTab'); history.replaceState(null, '', '/'); await api('/api/auth/logout', { method: 'POST' }); await checkAuth(); }

async function submitChangePassword() {
  try {
    await api('/api/auth/change-password', {
      method: 'POST',
      body: JSON.stringify({
        old_password: document.getElementById('pw-current').value,
        new_password: document.getElementById('pw-new').value,
      })
    });
    closeModal('pw-modal'); toast('Password updated');
  } catch (e) { alert(e.message); }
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
  const permPage = tab === 'server-manager' ? 'settings' : tab;
  if (!hasPerm(permPage, 'read')) { alert('Access denied by your role permissions.'); return; }
  window.location.hash = tab;
  localStorage.setItem('activeTab', tab);
  document.querySelectorAll('.nav-item').forEach(n => n.classList.remove('active'));
  const navEl = el || document.getElementById(`nav-${tab === 'server-manager' ? 'settings' : tab}`);
  if (navEl) navEl.classList.add('active');
  document.querySelectorAll('section[id^="tab-"]').forEach(s => s.classList.add('hidden'));
  document.getElementById(`tab-${tab}`).classList.remove('hidden');
  const titles = {
    dashboard: 'Dashboard', assets: 'IT Assets Register', storage: 'Accessories',
    standby: 'Standby', movement: 'Asset Location Movement', scrap: 'Scrap Register', audit: 'IT Asset & Accessory Audit', handover: 'Shift Handover',
    maintenance: 'Preventive Maintenance & Service Log', 'my-assets': 'My Assigned Assets',
    approvals: 'Change Approvals', history: 'Logs', settings: 'Settings', 'server-manager': 'Server Manager', rbac: 'Users'
  };
  document.getElementById('page-title').textContent = titles[tab] || tab;
  if (tab === 'dashboard' && typeof loadDashboard === 'function') loadDashboard();
  if (tab === 'audit' && typeof loadAudit === 'function') loadAudit();
  if (tab === 'movement' && typeof loadMovements === 'function') loadMovements();
  if (tab === 'maintenance' && typeof loadMaintenance === 'function') loadMaintenance();
  if (tab === 'my-assets' && typeof loadMyAssets === 'function') loadMyAssets();
  if (tab === 'approvals' && typeof loadApprovals === 'function') loadApprovals();
  if (tab === 'history' && typeof loadHistory === 'function') loadHistory();
  if (tab === 'settings') {
    if (typeof renderListsSettings === 'function') renderListsSettings();
  }
  if (tab === 'server-manager') {
    if (typeof loadServerInfo === 'function') loadServerInfo();
    if (typeof loadNotificationSettings === 'function') loadNotificationSettings();
    if (typeof loadBackups === 'function') loadBackups();
  }
  if (tab === 'rbac' && typeof loadRbacAndUsers === 'function') loadRbacAndUsers();
}

async function loadLists() {
  state.lists = await api('/api/lists');
  const fillSel = (id, listName, includeBlank = false) => {
    const el = document.getElementById(id); if (!el) return;
    const opts = (state.lists[listName] || []).map(x => `<option value="${x.value}">${x.value}</option>`).join('');
    el.innerHTML = (includeBlank ? `<option value="">All ${listName}</option>` : '') + opts;
  };
  fillSel('a-category', 'Category'); fillSel('a-condition', 'Condition'); fillSel('a-status', 'Status');
  fillSel('a-site', 'Site'); fillSel('a-location', 'Location'); fillSel('a-storage_id', 'Storage ID');
  fillSel('s-storage_id', 'Storage ID'); fillSel('s-site', 'Site'); fillSel('s-location', 'Storage Location');
  fillSel('s-category', 'Category'); fillSel('s-item_description', 'Item Description'); fillSel('s-condition', 'Condition');
  fillSel('h-incoming_person', 'Staff');
  fillSel('sc-reason', 'Scrap Reason'); fillSel('sc-method', 'Disposal Method');
  fillSel('asset-filter-status', 'Status', true);
  fillSel('asset-filter-cat', 'Category', true);
  fillSel('l-site', 'Site');
  fillSel('l-storage_id', 'Storage ID');
  if (typeof renderListsSettings === 'function') renderListsSettings();
  if (typeof loadAuditSettings === 'function') loadAuditSettings();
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
