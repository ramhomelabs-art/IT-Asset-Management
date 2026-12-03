// ── Enterprise Audit & Compliance Dashboard, Hash-Chain Check, SHA-256 Verifier & Exports ──
async function loadAuditPortalTab() {
  try {
    const [dash, logs] = await Promise.all([
      api('/api/v1/audit/dashboard'),
      loadAuditLogsFiltered(true),
    ]);
    renderAuditPortalDashboard(dash);
  } catch (e) {
    toast(e.message, 'error');
  }
}

function renderAuditPortalDashboard(d) {
  const k = d.kpis || {};
  const chain = d.audit_chain || {};
  const kpiEl = document.getElementById('aud-portal-kpis');
  if (kpiEl) {
    kpiEl.innerHTML = [
      ['Total Assets', k.total_assets, 'b-blue'],
      ['Assigned', k.assigned_assets, 'b-blue'],
      ['Available', k.available_assets, 'b-green'],
      ['Pending IT Approvals', k.pending_it_approvals, 'b-amber'],
      ['Pending Emp Ack', k.pending_employee_acks, 'b-purple'],
      ['Finalized', k.finalized_allocations, 'b-green'],
      ['Rejected', k.rejected_allocations, 'b-red'],
      ['Reassigned / Returned', `${k.reassigned_assets || 0} / ${k.returned_assets || 0}`, 'b-gray'],
      ['QR Verifications', k.document_verifications, 'b-blue'],
      ['Audit Events', k.audit_events, 'b-gray'],
    ].map(([lbl, val, cls]) => `
      <div class="aud-kpi-tile">
        <div style="font-size:11px;font-weight:700;color:var(--muted);text-transform:uppercase;">${lbl}</div>
        <div style="font-size:20px;font-weight:800;margin-top:4px;color:var(--navy-dark);">${val ?? 0}</div>
      </div>
    `).join('');
  }
  const chBadge = document.getElementById('aud-chain-badge');
  if (chBadge) {
    chBadge.className = `badge ${chain.valid ? 'b-green' : 'b-red'}`;
    chBadge.textContent = chain.valid ? `Hash Chain Valid (${chain.entries} entries)` : `Integrity Alert: ${chain.message}`;
  }
}

async function verifyAuditChainNow() {
  try {
    const res = await api('/api/v1/audit/verify-chain');
    uiAlert(res.valid ? `All ${res.entries} immutable audit records verified cleanly (SHA-256 chain intact).` : res.message, {
      title: 'Audit Hash-Chain Verification',
      tone: res.valid ? 'success' : 'danger',
    });
  } catch (e) { uiAlert(e.message, { title: 'Verification Error', tone: 'error' }); }
}

async function loadAuditLogsFiltered(silent = false) {
  const qs = new URLSearchParams();
  const ev = document.getElementById('aud-filter-event')?.value || '';
  const q = document.getElementById('aud-filter-q')?.value || '';
  const df = document.getElementById('aud-filter-from')?.value || '';
  const dt = document.getElementById('aud-filter-to')?.value || '';
  if (ev) qs.set('event_type', ev);
  if (q) qs.set('alloc_uid', q);
  if (df) qs.set('date_from', df);
  if (dt) qs.set('date_to', dt);
  try {
    const rows = await api(`/api/v1/audit/logs?${qs.toString()}`);
    const tb = document.getElementById('aud-logs-tbody');
    if (!tb) return rows;
    tb.innerHTML = rows.length ? rows.map(r => `
      <tr>
        <td><code>${_esc(r.audit_uid)}</code></td>
        <td><span class="badge b-blue">${_esc(r.event_type)}</span></td>
        <td><strong>${_esc(r.actor_name)}</strong><div style="font-size:11px;color:var(--muted);">${_esc(r.actor_employee_id)} • ${_esc(r.actor_role)}</div></td>
        <td>${_esc(r.asset_code || '—')}<div style="font-size:11px;color:var(--muted);">${_esc(r.serial_number || '')}</div></td>
        <td>${_esc(r.alloc_uid || '—')}<div style="font-size:11px;color:var(--muted);">${_esc(r.approval_uid || '')}</div></td>
        <td style="font-size:11.5px;">${_esc(r.occurred_at_utc)} ${_esc(r.timezone)}<div style="color:var(--muted);">${_esc(r.ip_address)} • ${_esc(r.auth_method)}</div></td>
        <td><span class="badge ${r.result === 'SUCCESS' ? 'b-green' : 'b-red'}">${_esc(r.result)}</span></td>
      </tr>
    `).join('') : '<tr><td colspan="7" style="text-align:center;color:var(--muted);padding:20px;">No immutable audit records matched.</td></tr>';
    return rows;
  } catch (e) {
    if (!silent) uiAlert(e.message, { title: 'Audit Query Failed', tone: 'error' });
    return [];
  }
}

async function verifyUploadedPdfSha256() {
  const docUid = (document.getElementById('aud-verify-doc-id')?.value || '').trim();
  const f = document.getElementById('aud-verify-file')?.files?.[0];
  if (!docUid || !f) return uiAlert('Enter Document ID (e.g. AAF-2026-000001) and select a PDF file.', { title: 'Missing Input', tone: 'warn' });
  const fd = new FormData();
  fd.append('file', f);
  try {
    const res = await api(`/api/v1/documents/${encodeURIComponent(docUid)}/verify-file`, { method: 'POST', body: fd });
    const out = document.getElementById('aud-verify-result');
    if (out) {
      out.className = `alert-item ${res.matched ? 'alert-info' : 'alert-high'}`;
      out.classList.remove('hidden');
      out.innerHTML = `<strong>${_esc(res.status)}</strong> (${_esc(res.doc_uid)} v${_esc(res.version)})<div style="font-size:11.5px;margin-top:4px;word-break:break-all;">Expected: <code>${_esc(res.expected_sha256)}</code><br>Uploaded: <code>${_esc(res.actual_sha256)}</code></div>`;
    }
  } catch (e) { uiAlert(e.message, { title: 'Hash Verification Failed', tone: 'error' }); }
}

function downloadAuditReport(fmt) {
  window.open(`/api/v1/audit/reports/export?format=${encodeURIComponent(fmt)}`, '_blank');
}
