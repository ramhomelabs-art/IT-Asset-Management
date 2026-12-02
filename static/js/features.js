// ── Maintenance Log, Backup/Restore Manager, Email/Teams Alerts & My Assets ─
async function loadMaintenance() {
  const rows = await api('/api/maintenance');
  state.maintenance = rows;
  const canW = hasPerm('maintenance', 'write');
  const canD = hasPerm('maintenance', 'delete');
  const mBtn = document.getElementById('maint-write-btn');
  if (mBtn) mBtn.classList.toggle('hidden', !canW);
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
        ${canD ? `<button class="btn btn-danger btn-sm" onclick="deleteMaintenance(${m.id})">Delete</button>` : ''}
        ${!canW && !canD ? '—' : ''}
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
  } catch (e) { alert(e.message); }
}

async function completeMaintenance(id) {
  try {
    await api(`/api/maintenance/${id}`, { method: 'PUT', body: JSON.stringify({ status: 'Completed' }) });
    toast('Maintenance marked Completed & asset restored to In Stock');
    await Promise.all([loadMaintenance(), loadAssets(), loadDashboard(), loadAlerts()]);
  } catch (e) { alert(e.message); }
}

async function deleteMaintenance(id) {
  if (!confirm('Delete this maintenance log?')) return;
  try {
    await api(`/api/maintenance/${id}`, { method: 'DELETE' });
    toast('Maintenance record deleted');
    await loadMaintenance();
  } catch (e) { alert(e.message); }
}

async function openServerManagerModal() {
  switchTab('server-manager');
}

async function loadServerInfo() {
  try {
    const d = await api('/api/server/info');
    document.getElementById('srv-version-sub').textContent = `Version v${d.version} • Environment: ${d.env.toUpperCase()} • ${d.os}`;
    document.getElementById('srv-info-grid').innerHTML = `
      <div><strong>App Version:</strong> v${d.version}</div>
      <div><strong>Environment:</strong> ${statusBadge(d.env === 'production' ? 'OK' : 'Pending')} ${d.env}</div>
      <div><strong>Bind Address:</strong> ${d.host}:${d.port}</div>
      <div><strong>Worker Threads:</strong> ${d.threads}</div>
      <div><strong>Database Size:</strong> ${d.db_size_kb} KB</div>
      <div><strong>Snapshots:</strong> ${d.backups_count}</div>
      <div><strong>PDF Engine:</strong> ${d.pdf_engine}</div>
      <div><strong>Python:</strong> ${d.python_version}</div>`;
  } catch (_) {}
}

async function checkServerUpdates() {
  const el = document.getElementById('srv-update-result');
  if (el) { el.classList.remove('hidden'); el.textContent = 'Checking GitHub repository for updates...'; }
  try {
    const d = await api('/api/server/check-update', { method: 'POST' });
    if (d.ok) {
      el.style.background = '#ECFDF5'; el.style.color = '#047857';
      el.innerHTML = `<strong>Current:</strong> v${d.current_version} &nbsp;|&nbsp; <strong>Latest GitHub Commit:</strong> <code>${d.remote_sha}</code> (${d.remote_date}) — ${d.remote_message}`;
    } else {
      el.style.background = '#FEF3C7'; el.style.color = '#92400E';
      el.textContent = d.error || 'Update check unavailable offline.';
    }
  } catch (e) {
    if (el) { el.style.background = '#FEE2E2'; el.style.color = '#B91C1C'; el.textContent = e.message; }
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
  } catch (e) { alert(e.message); }
}

async function restoreBackupSnapshot(filename) {
  if (!confirm(`Restore database from ${filename}? A safety backup of the current database will be created first.`)) return;
  try {
    const d = await api('/api/backups/restore', { method: 'POST', body: JSON.stringify({ filename }) });
    toast(`Restored from ${d.restored_from}`);
    setTimeout(() => location.reload(), 900);
  } catch (e) { alert(e.message); }
}

async function uploadAndRestoreBackup() {
  const fi = document.getElementById('backup-restore-file');
  if (!fi || !fi.files.length) return alert('Select a .db backup file first.');
  if (!confirm('Restore database from the uploaded file? A safety snapshot of the current database will be created first.')) return;
  const fd = new FormData();
  fd.append('file', fi.files[0]);
  try {
    const res = await fetch('/api/backups/restore', { method: 'POST', body: fd });
    const d = await res.json();
    if (!res.ok) throw new Error(d.error || 'Restore failed');
    fi.value = '';
    toast(`Restored from ${d.restored_from}`);
    setTimeout(() => location.reload(), 900);
  } catch (e) { alert(e.message); }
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
  } catch (e) { alert(e.message); }
}

async function dispatchAlertsNow() {
  try {
    const d = await api('/api/alerts/dispatch', { method: 'POST' });
    if (d.errors && d.errors.length) {
      alert(`Sent with warnings (${d.alert_count} alerts):\n${d.errors.join('\n')}`);
    } else {
      toast(`Dispatched ${d.alert_count} alert(s) (Teams: ${d.teams_sent ? 'Yes' : 'No'}, Email: ${d.email_sent ? 'Yes' : 'No'})`);
    }
  } catch (e) { alert(e.message); }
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

// ── Digital Signature Pad (IT Representative & Employee) ─────────────────────
let sigCtxObj = { mode: 'my', assetId: null, hasInk: false, uploadedB64: '' };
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
  c.addEventListener('mousedown', (e) => { drawing = true; sigCtxObj.hasInk = true; sigCtxObj.uploadedB64 = ''; const p = pos(e); ctx.beginPath(); ctx.moveTo(p.x, p.y); });
  c.addEventListener('mousemove', (e) => { if (!drawing) return; const p = pos(e); ctx.lineTo(p.x, p.y); ctx.stroke(); });
  window.addEventListener('mouseup', () => { drawing = false; });
  c.addEventListener('touchstart', (e) => { e.preventDefault(); drawing = true; sigCtxObj.hasInk = true; sigCtxObj.uploadedB64 = ''; const p = pos(e); ctx.beginPath(); ctx.moveTo(p.x, p.y); }, { passive: false });
  c.addEventListener('touchmove', (e) => { if (!drawing) return; e.preventDefault(); const p = pos(e); ctx.lineTo(p.x, p.y); ctx.stroke(); }, { passive: false });
  window.addEventListener('touchend', () => { drawing = false; });
}

function clearSigPad() {
  const c = document.getElementById('sig-pad-canvas');
  if (c) c.getContext('2d').clearRect(0, 0, c.width, c.height);
  sigCtxObj.hasInk = false;
  sigCtxObj.uploadedB64 = '';
}

function uploadSigImage(input) {
  const f = input?.files?.[0];
  if (!f) return;
  const reader = new FileReader();
  reader.onload = () => {
    sigCtxObj.uploadedB64 = reader.result;
    sigCtxObj.hasInk = true;
    const img = new Image();
    img.onload = () => {
      const c = document.getElementById('sig-pad-canvas');
      const ctx = c.getContext('2d');
      ctx.clearRect(0, 0, c.width, c.height);
      const scale = Math.min(c.width / img.width, c.height / img.height, 1);
      const w = img.width * scale, h = img.height * scale;
      ctx.drawImage(img, (c.width - w) / 2, (c.height - h) / 2, w, h);
    };
    img.src = reader.result;
  };
  reader.readAsDataURL(f);
  input.value = '';
}

async function openMySignatureModal() {
  initSigPad();
  clearSigPad();
  sigCtxObj = { mode: 'my', assetId: null, hasInk: false, uploadedB64: '' };
  document.getElementById('sig-modal-title').textContent = 'My IT Representative Signature';
  document.getElementById('sig-modal-sub').textContent = `Automatically embedded on Allotment Form PDFs generated by ${state.user?.staff_name || 'you'}`;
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
  sigCtxObj = { mode: role, assetId, hasInk: false, uploadedB64: '' };
  const a = (state.assets || []).find(x => x.id === assetId) || {};
  document.getElementById('sig-modal-title').textContent = role === 'it' ? `IT Representative Sign — ${a.asset_id || ''}` : `Employee Signature — ${a.asset_id || ''}`;
  document.getElementById('sig-modal-sub').textContent = role === 'it' ? 'Sign as IT Representative' : `Employee: ${a.assigned_to || 'Assigned User'}`;
  const existing = role === 'it' ? a.it_signature_b64 : a.employee_signature_b64;
  const wrap = document.getElementById('sig-existing-wrap');
  const img = document.getElementById('sig-existing-img');
  wrap.classList.toggle('hidden', !existing);
  if (existing) img.src = existing;
  openModal('signature-modal');
}

async function copyAssetSignLink(assetId) {
  try {
    const d = await api(`/api/assets/${assetId}/sign-link`, { method: 'POST' });
    const fullUrl = `${location.origin}${d.url}`;
    try { await navigator.clipboard.writeText(fullUrl); toast('Employee signing link copied to clipboard'); }
    catch (_) { prompt('Copy Employee Signing Link:', fullUrl); }
  } catch (e) { alert(e.message); }
}

async function sendAssetSignEmail(assetId, mode = 'allotment') {
  const a = (state.assets || []).find(x => x.id === assetId) || {};
  const defEmail = (mode === 'return' ? a.return_from_email : a.assigned_email) || a.assigned_email || '';
  const email = prompt(`Enter employee email for ${mode === 'return' ? 'Return' : 'Allotment'} e-Sign link:`, defEmail);
  if (email === null) return;
  try {
    const d = await api(`/api/assets/${assetId}/send-sign-email`, { method: 'POST', body: JSON.stringify({ mode, email: email.trim() }) });
    const fullUrl = `${location.origin}${d.sign_url}`;
    if (d.email_sent) {
      toast(d.email_note);
    } else {
      try { await navigator.clipboard.writeText(fullUrl); } catch (_) {}
      alert(`${d.email_note}.\n\nSigning link copied / ready to share:\n${fullUrl}`);
    }
  } catch (e) { alert(e.message); }
}

async function saveSignatureModal() {
  if (!sigCtxObj.hasInk) return alert('Please draw or upload a signature first.');
  const b64 = sigCtxObj.uploadedB64 || document.getElementById('sig-pad-canvas').toDataURL('image/png');
  try {
    if (sigCtxObj.mode === 'my') {
      await api('/api/auth/signature', { method: 'POST', body: JSON.stringify({ signature_b64: b64 }) });
      closeModal('signature-modal');
      toast('IT Representative signature saved');
    } else {
      await api(`/api/assets/${sigCtxObj.assetId}/sign`, { method: 'POST', body: JSON.stringify({ role: sigCtxObj.mode, signature_b64: b64 }) });
      closeModal('signature-modal');
      toast('Signature saved to Allotment Form');
      await Promise.all([loadAssets(), hasPerm('my-assets', 'read') ? loadMyAssets().catch(() => {}) : Promise.resolve()]);
      if (document.getElementById('timeline-modal')?.classList.contains('open') && typeof openTimeline === 'function') {
        openTimeline(sigCtxObj.assetId);
      }
    }
  } catch (e) { alert(e.message); }
}
