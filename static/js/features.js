// ── Maintenance Log, Backup/Restore Manager, Email/Teams Alerts & My Assets ─
async function loadMaintenance() {
  const rows = await api('/api/maintenance');
  state.maintenance = rows;
  const canW = hasPerm('assets', 'write');
  document.getElementById('maint-tbody').innerHTML = rows.map(m => `
    <tr>
      <td><strong>${m.asset_code}</strong></td>
      <td>${statusBadge(m.service_type)}</td>
      <td>${m.vendor || '—'}</td>
      <td>${m.ticket_ref || '—'}</td>
      <td>${m.sent_date || '—'}</td>
      <td>${m.return_date || '—'}</td>
      <td>${m.cost || '—'}</td>
      <td>${statusBadge(m.status)}</td>
      <td>${m.notes || '—'}</td>
      <td><div class="actions-cell">
        ${canW && m.status !== 'Completed' ? `<button class="btn btn-success btn-sm" onclick="completeMaintenance(${m.id})">Complete</button>` : ''}
        ${canW ? `<button class="btn btn-danger btn-sm" onclick="deleteMaintenance(${m.id})">Delete</button>` : '—'}
      </div></td>
    </tr>`).join('') || '<tr><td colspan="10" style="text-align:center; color:var(--muted);">No maintenance or service records yet</td></tr>';
}

function openMaintModal() {
  const sel = document.getElementById('mt-asset_db_id');
  if (sel) {
    sel.innerHTML = (state.assets || []).filter(a => a.status !== 'Scrap')
      .map(a => `<option value="${a.id}">${a.asset_id} - ${a.item_description || a.category}</option>`).join('');
  }
  document.getElementById('mt-service_type').value = 'Preventive';
  document.getElementById('mt-vendor').value = '';
  document.getElementById('mt-ticket_ref').value = '';
  document.getElementById('mt-sent_date').value = new Date().toISOString().slice(0, 10);
  document.getElementById('mt-cost').value = '';
  document.getElementById('mt-status').value = 'In Service';
  document.getElementById('mt-notes').value = '';
  openModal('maint-modal');
}

async function saveMaintenance() {
  try {
    await api('/api/maintenance', {
      method: 'POST',
      body: JSON.stringify({
        asset_db_id: document.getElementById('mt-asset_db_id').value,
        service_type: document.getElementById('mt-service_type').value,
        vendor: document.getElementById('mt-vendor').value,
        ticket_ref: document.getElementById('mt-ticket_ref').value,
        sent_date: document.getElementById('mt-sent_date').value,
        cost: document.getElementById('mt-cost').value,
        status: document.getElementById('mt-status').value,
        notes: document.getElementById('mt-notes').value,
      }),
    });
    closeModal('maint-modal');
    toast('Maintenance record logged');
    await Promise.all([loadMaintenance(), loadAssets(), loadDashboard(), loadAlerts()]);
  } catch (e) { uiAlert(e.message); }
}

async function completeMaintenance(id) {
  try {
    await api(`/api/maintenance/${id}`, { method: 'PUT', body: JSON.stringify({ status: 'Completed' }) });
    toast('Maintenance marked Completed & asset restored to In Stock');
    await Promise.all([loadMaintenance(), loadAssets(), loadDashboard(), loadAlerts()]);
  } catch (e) { uiAlert(e.message); }
}

async function deleteMaintenance(id) {
  if (!(await uiConfirm('Delete this maintenance log?', { title: 'Delete Maintenance Log', okText: 'Delete' }))) return;
  try {
    await api(`/api/maintenance/${id}`, { method: 'DELETE' });
    toast('Maintenance record deleted');
    await loadMaintenance();
  } catch (e) { uiAlert(e.message); }
}

async function loadServerInfo() {
  const grid = document.getElementById('srv-info-grid');
  if (!grid || !state.user?.is_admin) return;
  try {
    const info = await api('/api/server/info');
    const tiles = [
      ['Environment', String(info.app_env || 'development').toUpperCase()],
      ['Host & Port', `${info.host}:${info.port}`],
      ['Debug Mode', info.debug ? 'Enabled (Auto-reload)' : 'Disabled (Production)'],
      ['WSGI Threads', info.threads],
      ['Database Size', `${info.db_size_kb} KB`],
      ['Snapshots Saved', `${info.backup_count} file(s)`],
      ['Python Runtime', info.python_version],
      ['Server Time', info.server_time],
      ['Database Path', info.db_path],
      ['Backup Directory', info.backup_dir],
    ];
    grid.innerHTML = tiles.map(([lbl, val]) => `
      <div class="srv-info-tile">
        <div class="srv-info-lbl">${lbl}</div>
        <div class="srv-info-val">${val}</div>
      </div>`).join('');
  } catch (e) {
    grid.innerHTML = `<div style="color:var(--red); font-size:13px;">${e.message}</div>`;
  }
}

async function loadBackups() {
  try {
    const rows = await api('/api/backups');
    const tb = document.getElementById('backups-tbody');
    if (!tb) return;
    tb.innerHTML = rows.map(b => `
      <tr>
        <td><strong>${b.filename}</strong></td>
        <td>${b.size_kb} KB</td>
        <td>${b.modified}</td>
        <td><div class="actions-cell">
          <a class="btn btn-outline btn-sm" href="/api/backups/download/${encodeURIComponent(b.filename)}">Download</a>
          <button class="btn btn-danger btn-sm" onclick="restoreBackupSnapshot('${b.filename.replace(/'/g, "\\'")}')">Restore</button>
        </div></td>
      </tr>`).join('') || '<tr><td colspan="4" style="text-align:center; color:var(--muted);">No snapshots yet</td></tr>';
  } catch (_) {}
}

async function createBackupNow() {
  try {
    const d = await api('/api/backups', { method: 'POST' });
    toast(`Backup created: ${d.filename}`);
    await loadBackups();
  } catch (e) { uiAlert(e.message); }
}

async function restoreBackupSnapshot(filename) {
  if (!(await uiConfirm(`Restore database from ${filename}? A safety backup of the current database will be created first.`, { title: 'Restore Database', okText: 'Restore', tone: 'warn' }))) return;
  try {
    const d = await api('/api/backups/restore', { method: 'POST', body: JSON.stringify({ filename }) });
    toast(`Restored from ${d.restored_from}`);
    setTimeout(() => location.reload(), 900);
  } catch (e) { uiAlert(e.message); }
}

async function uploadAndRestoreBackup() {
  const fi = document.getElementById('backup-restore-file');
  if (!fi || !fi.files.length) return uiAlert('Select a .db backup file first.', { title: 'No File Selected', tone: 'warn' });
  if (!(await uiConfirm('Restore database from the uploaded file? A safety snapshot of the current database will be created first.', { title: 'Restore Database', okText: 'Upload & Restore', tone: 'warn' }))) return;
  const fd = new FormData();
  fd.append('file', fi.files[0]);
  try {
    const d = await api('/api/backups/restore', { method: 'POST', body: fd });
    fi.value = '';
    toast(`Restored from ${d.restored_from}`);
    setTimeout(() => location.reload(), 900);
  } catch (e) { uiAlert(e.message); }
}

async function loadNotificationSettings() {
  try {
    const d = await api('/api/settings/notifications');
    ['alert_smtp_host', 'alert_smtp_port', 'alert_smtp_user', 'alert_email_to', 'alert_teams_webhook'].forEach(k => {
      const el = document.getElementById(`notif-${k}`);
      if (el) el.value = d[k] || '';
    });
    const pw = document.getElementById('notif-alert_smtp_pass');
    if (pw) pw.placeholder = d.has_smtp_pass ? 'Saved (leave blank to keep)' : 'SMTP password / app password';
  } catch (_) {}
}

async function saveNotificationSettings() {
  try {
    await api('/api/settings/notifications', {
      method: 'POST',
      body: JSON.stringify({
        alert_smtp_host: document.getElementById('notif-alert_smtp_host').value,
        alert_smtp_port: document.getElementById('notif-alert_smtp_port').value,
        alert_smtp_user: document.getElementById('notif-alert_smtp_user').value,
        alert_smtp_pass: document.getElementById('notif-alert_smtp_pass').value,
        alert_email_to: document.getElementById('notif-alert_email_to').value,
        alert_teams_webhook: document.getElementById('notif-alert_teams_webhook').value,
      }),
    });
    toast('Notification settings saved');
    await loadNotificationSettings();
  } catch (e) { uiAlert(e.message); }
}

async function dispatchAlertsNow() {
  try {
    const d = await api('/api/alerts/dispatch', { method: 'POST' });
    if (d.errors && d.errors.length) {
      uiAlert(`Sent with warnings (${d.alert_count} alerts):\n${d.errors.join('\n')}`, { title: 'Dispatch Warnings', tone: 'warn' });
    } else {
      toast(`Dispatched ${d.alert_count} alert(s) (Teams: ${d.teams_sent ? 'Yes' : 'No'}, Email: ${d.email_sent ? 'Yes' : 'No'})`);
    }
  } catch (e) { uiAlert(e.message); }
}

async function loadMyAssets() {
  const d = await api('/api/my-assets');
  document.getElementById('my-assets-tbody').innerHTML = (d.assets || []).map(a => `
    <tr>
      <td><a href="javascript:void(0)" onclick="openTimeline(${a.id})" style="color:var(--brand); font-weight:700; text-decoration:none;">${a.asset_id}</a></td>
      <td>${a.category || ''}</td>
      <td>${a.make_model || ''} ${a.item_description || ''}</td>
      <td>${a.serial_number || '—'}</td>
      <td>${statusBadge(a.status)}</td>
      <td>${a.issued_date || '—'}</td>
      <td>${a.warranty_end ? `${a.warranty_end} ${statusBadge(a.warranty_status)}` : '—'}</td>
      <td><div class="actions-cell">
        <button class="btn btn-primary btn-sm" onclick="openAssetSignModal(${a.id}, 'employee')">${a.employee_signed_at ? 'Re-Sign' : 'Sign Form'}</button>
        <a class="btn btn-outline btn-sm" target="_blank" href="/allotment-form/${a.id}">Allotment PDF</a>
      </div></td>
    </tr>`).join('') || '<tr><td colspan="8" style="text-align:center; color:var(--muted);">No IT Assets currently assigned to you</td></tr>';

  document.getElementById('my-acc-tbody').innerHTML = (d.accessories || []).map(u => `
    <tr>
      <td><strong>${u.asset_id || u.storage_id}</strong></td>
      <td>${u.category || ''}</td>
      <td>${u.item_description || ''}</td>
      <td>${u.make_model || '—'}</td>
      <td>${u.serial_number || '—'}</td>
      <td>${u.site || ''} ${u.location || ''}</td>
      <td>${statusBadge(u.status)}</td>
    </tr>`).join('') || '<tr><td colspan="7" style="text-align:center; color:var(--muted);">No Accessories currently assigned to you</td></tr>';
}

// ── Digital E-Sign on PDF (IT Representative & Employee) ─────────────────────
let sigCtxObj = { mode: 'my', assetId: null, inputTab: 'type', typedStyle: 'script', hasInk: false, uploadedB64: '' };
let sigPadReady = false;

function initSigPad() {
  if (sigPadReady) return;
  const c = document.getElementById('sig-pad-canvas');
  if (!c) return;
  sigPadReady = true;
  const ctx = c.getContext('2d');
  let drawing = false;
  ctx.lineWidth = 2.4;
  ctx.lineCap = 'round';
  ctx.strokeStyle = '#0F172A';
  const pos = (e) => {
    const r = c.getBoundingClientRect();
    const p = e.touches ? e.touches[0] : e;
    return { x: (p.clientX - r.left) * (c.width / r.width), y: (p.clientY - r.top) * (c.height / r.height) };
  };
  c.addEventListener('mousedown', (e) => { drawing = true; sigCtxObj.hasInk = true; const p = pos(e); ctx.beginPath(); ctx.moveTo(p.x, p.y); });
  c.addEventListener('mousemove', (e) => { if (!drawing) return; const p = pos(e); ctx.lineTo(p.x, p.y); ctx.stroke(); });
  window.addEventListener('mouseup', () => { drawing = false; });
  c.addEventListener('touchstart', (e) => { e.preventDefault(); drawing = true; sigCtxObj.hasInk = true; const p = pos(e); ctx.beginPath(); ctx.moveTo(p.x, p.y); }, { passive: false });
  c.addEventListener('touchmove', (e) => { if (!drawing) return; e.preventDefault(); const p = pos(e); ctx.lineTo(p.x, p.y); ctx.stroke(); }, { passive: false });
  window.addEventListener('touchend', () => { drawing = false; });
}

function clearSigPad() {
  const c = document.getElementById('sig-pad-canvas');
  if (c) c.getContext('2d').clearRect(0, 0, c.width, c.height);
  sigCtxObj.hasInk = false;
}

function switchSigMode(tab) {
  sigCtxObj.inputTab = tab || 'type';
  document.querySelectorAll('.sig-tab').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.sigTab === sigCtxObj.inputTab);
  });
  ['type', 'draw', 'upload'].forEach(t => {
    const p = document.getElementById(`sig-panel-${t}`);
    if (p) p.classList.toggle('hidden', t !== sigCtxObj.inputTab);
  });
  if (sigCtxObj.inputTab === 'type') renderTypedSigPreview();
}

function setTypedSigStyle(style) {
  sigCtxObj.typedStyle = style || 'script';
  document.querySelectorAll('.sig-style-pill').forEach(btn => {
    btn.classList.toggle('active', btn.dataset.sigStyle === sigCtxObj.typedStyle);
  });
  renderTypedSigPreview();
}

function renderTypedSigPreview() {
  const c = document.getElementById('sig-typed-canvas');
  if (!c) return '';
  const ctx = c.getContext('2d');
  ctx.clearRect(0, 0, c.width, c.height);
  const name = (document.getElementById('sig-typed-name')?.value || '').trim();
  if (!name) return '';

  const st = sigCtxObj.typedStyle || 'script';
  const cx = c.width / 2;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';

  if (st === 'stamp') {
    ctx.strokeStyle = '#1D4ED8';
    ctx.lineWidth = 2;
    ctx.strokeRect(18, 12, c.width - 36, c.height - 24);
    ctx.fillStyle = '#0F172A';
    let sz = 26;
    ctx.font = `italic 700 ${sz}px Georgia, "Times New Roman", serif`;
    while (ctx.measureText(name).width > c.width - 68 && sz > 14) {
      sz -= 2;
      ctx.font = `italic 700 ${sz}px Georgia, "Times New Roman", serif`;
    }
    ctx.fillText(name, cx, 48);
    ctx.fillStyle = '#2563EB';
    ctx.font = '700 11px "Segoe UI", system-ui, sans-serif';
    const dStr = new Date().toLocaleDateString('en-GB');
    ctx.fillText(`ELECTRONICALLY SIGNED  |  ${dStr}`, cx, 86);
  } else if (st === 'clean') {
    ctx.fillStyle = '#0F172A';
    let sz = 32;
    ctx.font = `700 ${sz}px "Segoe UI", system-ui, sans-serif`;
    while (ctx.measureText(name).width > c.width - 40 && sz > 16) {
      sz -= 2;
      ctx.font = `700 ${sz}px "Segoe UI", system-ui, sans-serif`;
    }
    ctx.fillText(name, cx, 50);
    ctx.strokeStyle = '#64748B';
    ctx.lineWidth = 1.4;
    ctx.beginPath();
    ctx.moveTo(64, 78);
    ctx.lineTo(c.width - 64, 78);
    ctx.stroke();
    ctx.fillStyle = '#475569';
    ctx.font = '600 10.5px "Segoe UI", system-ui, sans-serif';
    ctx.fillText(`e-Signed ${new Date().toLocaleDateString('en-GB')}`, cx, 95);
  } else {
    ctx.fillStyle = '#0F172A';
    let sz = 44;
    ctx.font = `italic 600 ${sz}px "Brush Script MT", "Lucida Handwriting", "Apple Chancery", Georgia, serif`;
    while (ctx.measureText(name).width > c.width - 36 && sz > 18) {
      sz -= 2;
      ctx.font = `italic 600 ${sz}px "Brush Script MT", "Lucida Handwriting", "Apple Chancery", Georgia, serif`;
    }
    ctx.fillText(name, cx, 52);
    ctx.strokeStyle = '#1E293B';
    ctx.lineWidth = 1.6;
    ctx.beginPath();
    ctx.moveTo(75, 84);
    ctx.quadraticCurveTo(cx, 77, c.width - 75, 86);
    ctx.stroke();
  }
  return c.toDataURL('image/png');
}

function uploadSigImage(input) {
  const f = input?.files?.[0];
  if (!f) return;
  const reader = new FileReader();
  reader.onload = () => {
    sigCtxObj.uploadedB64 = reader.result;
    const prevWrap = document.getElementById('sig-upload-preview-wrap');
    const prevImg = document.getElementById('sig-upload-preview');
    if (prevWrap && prevImg) {
      prevImg.src = reader.result;
      prevWrap.classList.remove('hidden');
    }
    switchSigMode('upload');
  };
  reader.readAsDataURL(f);
  input.value = '';
}

function refreshSigPdfPreview() {
  if (!sigCtxObj.assetId) return;
  const frame = document.getElementById('sig-pdf-iframe');
  if (frame) frame.src = `/allotment-form/${sigCtxObj.assetId}?t=${Date.now()}#toolbar=0&view=FitH`;
}

function _configureSigStudioLayout(showPdf) {
  const box = document.getElementById('sig-modal-box');
  const grid = document.getElementById('sig-studio-grid');
  const pdfPane = document.getElementById('sig-pdf-pane');
  if (box) box.classList.toggle('sig-modal-compact', !showPdf);
  if (grid) grid.classList.toggle('sig-studio-single', !showPdf);
  if (pdfPane) pdfPane.classList.toggle('hidden', !showPdf);
  const saveBtn = document.getElementById('sig-save-btn');
  if (saveBtn) saveBtn.textContent = showPdf ? 'Apply E-Sign to PDF' : 'Save Signature';
}

async function openMySignatureModal() {
  initSigPad();
  clearSigPad();
  sigCtxObj = { mode: 'my', assetId: null, inputTab: 'type', typedStyle: 'script', hasInk: false, uploadedB64: '' };
  _configureSigStudioLayout(false);
  document.getElementById('sig-modal-title').textContent = 'My IT Representative Signature';
  document.getElementById('sig-modal-sub').textContent = `Automatically embedded on Allotment Form PDFs generated by ${state.user?.staff_name || 'you'}`;
  const nameIn = document.getElementById('sig-typed-name');
  if (nameIn) nameIn.value = state.user?.staff_name || '';
  const upWrap = document.getElementById('sig-upload-preview-wrap');
  if (upWrap) upWrap.classList.add('hidden');
  setTypedSigStyle('script');
  switchSigMode('type');
  const d = await api('/api/auth/signature');
  const wrap = document.getElementById('sig-existing-wrap');
  const img = document.getElementById('sig-existing-img');
  wrap.classList.toggle('hidden', !d.signature_b64);
  if (d.signature_b64) img.src = d.signature_b64;
  openModal('signature-modal');
}

function openAssetSignModal(assetId, role = 'employee') {
  initSigPad();
  clearSigPad();
  sigCtxObj = { mode: role, assetId, inputTab: 'type', typedStyle: 'script', hasInk: false, uploadedB64: '' };
  _configureSigStudioLayout(true);
  const a = (state.assets || []).find(x => x.id === assetId) || {};
  document.getElementById('sig-modal-title').textContent = role === 'it' ? `E-Sign PDF (IT Rep) — ${a.asset_id || ''}` : `E-Sign PDF (Employee) — ${a.asset_id || ''}`;
  document.getElementById('sig-modal-sub').textContent = role === 'it' ? `IT Representative: ${state.user?.staff_name || 'Admin'}` : `Employee: ${a.assigned_to || 'Assigned User'}`;
  const nameIn = document.getElementById('sig-typed-name');
  if (nameIn) nameIn.value = role === 'it' ? (state.user?.staff_name || '') : (a.assigned_to || '');
  const upWrap = document.getElementById('sig-upload-preview-wrap');
  if (upWrap) upWrap.classList.add('hidden');
  setTypedSigStyle('script');
  switchSigMode('type');

  const existing = role === 'it' ? a.it_signature_b64 : a.employee_signature_b64;
  const wrap = document.getElementById('sig-existing-wrap');
  const img = document.getElementById('sig-existing-img');
  wrap.classList.toggle('hidden', !existing);
  if (existing) img.src = existing;

  const stBadge = document.getElementById('sig-pdf-status');
  if (stBadge) {
    stBadge.textContent = existing ? 'E-Signed' : 'Pending Sign';
    stBadge.className = `badge ${existing ? 'badge-ok' : 'badge-warn'}`;
  }
  const openLink = document.getElementById('sig-pdf-open-link');
  if (openLink) openLink.href = `/allotment-form/${assetId}`;
  refreshSigPdfPreview();
  openModal('signature-modal');
}

async function copyAssetSignLink(assetId) {
  try {
    const d = await api(`/api/assets/${assetId}/sign-link`, { method: 'POST' });
    const fullUrl = `${location.origin}${d.url}`;
    try { await navigator.clipboard.writeText(fullUrl); toast('Employee signing link copied to clipboard'); }
    catch (_) { await uiPrompt('Copy Employee Signing Link:', { title: 'Employee Signing Link', defaultValue: fullUrl, okText: 'Done', tone: 'info' }); }
  } catch (e) { uiAlert(e.message); }
}

async function saveSignatureModal() {
  let b64 = '';
  if (sigCtxObj.inputTab === 'type') {
    b64 = renderTypedSigPreview();
    if (!b64) return uiAlert('Please type your full name to generate the e-signature.', { title: 'Name Required', tone: 'warn' });
  } else if (sigCtxObj.inputTab === 'upload') {
    if (!sigCtxObj.uploadedB64) return uiAlert('Please choose a signature image file first.', { title: 'Image Required', tone: 'warn' });
    b64 = sigCtxObj.uploadedB64;
  } else {
    if (!sigCtxObj.hasInk) return uiAlert('Please draw your signature first.', { title: 'Signature Required', tone: 'warn' });
    b64 = document.getElementById('sig-pad-canvas').toDataURL('image/png');
  }

  try {
    if (sigCtxObj.mode === 'my') {
      await api('/api/auth/signature', { method: 'POST', body: JSON.stringify({ signature_b64: b64 }) });
      closeModal('signature-modal');
      toast('IT Representative signature saved');
    } else {
      await api(`/api/assets/${sigCtxObj.assetId}/sign`, { method: 'POST', body: JSON.stringify({ role: sigCtxObj.mode, signature_b64: b64 }) });
      toast('E-Signature applied to Allotment PDF');
      const wrap = document.getElementById('sig-existing-wrap');
      const img = document.getElementById('sig-existing-img');
      if (wrap && img) { img.src = b64; wrap.classList.remove('hidden'); }
      const stBadge = document.getElementById('sig-pdf-status');
      if (stBadge) { stBadge.textContent = 'E-Signed'; stBadge.className = 'badge badge-ok'; }
      refreshSigPdfPreview();
      await Promise.all([loadAssets(), hasPerm('my-assets', 'read') ? loadMyAssets().catch(() => {}) : Promise.resolve()]);
      if (document.getElementById('timeline-modal')?.classList.contains('open') && typeof openTimeline === 'function') {
        openTimeline(sigCtxObj.assetId);
      }
    }
  } catch (e) { uiAlert(e.message); }
}
