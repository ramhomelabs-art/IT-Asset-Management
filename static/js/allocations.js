// ── Enterprise Allocation Workflow, Handover Checklist, IT Sign-Off & Employee Acknowledgement ──
let entState = { allocations: [], employees: [], dirAssets: [], currentDetail: null, sigActionMode: 'approve' };

const DEFAULT_HANDOVER_ACCESSORIES = [
  'Laptop', 'Power Adapter', 'Docking Station', 'Mouse', 'Keyboard', 'Headset', 'Carry Bag', 'Monitor', 'Other'
];

function _esc(s) {
  return String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function allocStatusBadge(st) {
  const map = {
    DRAFT: 'b-gray',
    ALLOCATED: 'b-blue',
    PENDING_MANAGER_APPROVAL: 'b-amber',
    MANAGER_APPROVED: 'b-blue',
    PENDING_IT_APPROVAL: 'b-amber',
    IT_APPROVED: 'b-blue',
    IT_REJECTED: 'b-red',
    CORRECTION_REQUIRED: 'b-amber',
    PENDING_EMPLOYEE_ACKNOWLEDGEMENT: 'b-purple',
    EMPLOYEE_ACCEPTED: 'b-blue',
    EMPLOYEE_REJECTED: 'b-red',
    FINALIZED: 'b-green',
    REVOKED: 'b-gray',
    REASSIGNED: 'b-gray',
    CANCELLED: 'b-red',
  };
  return `<span class="badge ${map[st] || 'b-gray'}">${_esc(st)}</span>`;
}

function buildWorkflowStepperHtml(st) {
  const stepOrder = [
    { key: 'details', lbl: 'Asset Details' },
    { key: 'emp', lbl: 'Employee' },
    { key: 'it', lbl: 'IT Approval' },
    { key: 'ack', lbl: 'Employee Ack' },
    { key: 'final', lbl: 'Finalized' },
  ];
  let idxDone = 0;
  if (['ALLOCATED', 'PENDING_MANAGER_APPROVAL', 'MANAGER_APPROVED', 'PENDING_IT_APPROVAL', 'CORRECTION_REQUIRED', 'IT_REJECTED'].includes(st)) idxDone = 2;
  if (['IT_APPROVED', 'PENDING_EMPLOYEE_ACKNOWLEDGEMENT', 'EMPLOYEE_REJECTED'].includes(st)) idxDone = 3;
  if (st === 'EMPLOYEE_ACCEPTED') idxDone = 4;
  if (['FINALIZED', 'REASSIGNED', 'REVOKED'].includes(st)) idxDone = 5;

  return `<div class="wf-stepper">${stepOrder.map((s, i) => {
    const done = i < idxDone;
    const active = i === idxDone && !['IT_REJECTED', 'EMPLOYEE_REJECTED', 'CANCELLED'].includes(st);
    const cls = done ? 'done' : (active ? 'active' : '');
    const mark = done ? '✓' : (active ? '●' : '');
    return `<div class="wf-step ${cls}"><span class="wf-dot">${mark}</span><span>${s.lbl}</span></div>`;
  }).join('<span class="wf-sep">→</span>')}</div>`;
}

async function loadAllocationsTab() {
  const q = (document.getElementById('alloc-search')?.value || '').trim();
  const st = (document.getElementById('alloc-filter-status')?.value || '').trim();
  const qs = new URLSearchParams();
  if (q) qs.set('q', q);
  if (st) qs.set('status', st);
  try {
    const list = await api(`/api/v1/allocations?${qs.toString()}`);
    entState.allocations = list || [];
    renderAllocationsTable();
  } catch (e) {
    toast(e.message, 'error');
  }
  const createBtn = document.getElementById('btn-new-allocation');
  if (createBtn) createBtn.classList.toggle('hidden', !hasEntPerm('allocation.create'));
}

function renderAllocationsTable() {
  const tb = document.getElementById('alloc-tbody');
  if (!tb) return;
  if (!entState.allocations.length) {
    tb.innerHTML = '<tr><td colspan="7" style="text-align:center;color:var(--muted);padding:28px;">No enterprise allocations match the current filter.</td></tr>';
    return;
  }
  tb.innerHTML = entState.allocations.map(a => `
    <tr>
      <td><strong>${_esc(a.alloc_uid)}</strong><div style="font-size:11px;color:var(--muted);">v${_esc(a.current_doc_version)}</div></td>
      <td><strong>${_esc(a.asset_code)}</strong><div style="font-size:11px;color:var(--muted);">${_esc(a.category || '')} • S/N: ${_esc(a.asset_serial || '—')}</div></td>
      <td><strong>${_esc(a.employee_name_snapshot)}</strong><div style="font-size:11px;color:var(--muted);">${_esc(a.employee_id_snapshot)} • ${_esc(a.department_snapshot)}</div></td>
      <td>${allocStatusBadge(a.status)}</td>
      <td style="font-size:11.5px;">${a.latest_approval_uid ? `IT: <code>${_esc(a.latest_approval_uid)}</code><br>` : ''}${a.latest_ack_uid ? `Ack: <code>${_esc(a.latest_ack_uid)}</code>` : '<span style="color:var(--muted);">—</span>'}</td>
      <td style="font-size:12px;">${_esc(a.allocation_date)}</td>
      <td>
        <button class="btn btn-outline btn-sm" onclick="openAllocationDetail('${_esc(a.alloc_uid)}')">Review / Act</button>
        ${a.doc_uid ? `<a class="btn btn-outline btn-sm" href="/api/v1/documents/${_esc(a.doc_uid)}/download" target="_blank" style="text-decoration:none;">PDF</a>` : ''}
      </td>
    </tr>
  `).join('');
}

async function openNewAllocationModal() {
  try {
    const [emps, assets] = await Promise.all([
      api('/api/v1/directory/employees'),
      api('/api/v1/directory/assets'),
    ]);
    entState.employees = emps || [];
    entState.dirAssets = assets || [];
    const empSel = document.getElementById('new-alloc-employee');
    const astSel = document.getElementById('new-alloc-asset');
    empSel.innerHTML = entState.employees.map(e => `<option value="${_esc(e.user_uuid)}">${_esc(e.full_name)} (${_esc(e.employee_id)} — ${_esc(e.department)})</option>`).join('');
    const availAssets = entState.dirAssets.filter(a => !a.active_alloc_uid);
    astSel.innerHTML = availAssets.length
      ? availAssets.map(a => `<option value="${_esc(a.asset_uuid)}">${_esc(a.asset_id)} — ${_esc(a.make_model || a.category)} (S/N: ${_esc(a.serial_number || 'N/A')})</option>`).join('')
      : '<option value="">No unallocated active assets available</option>';

    document.getElementById('new-alloc-date').value = new Date().toISOString().slice(0, 10);
    document.getElementById('new-alloc-return').value = '';
    document.getElementById('new-alloc-remarks').value = '';
    document.getElementById('new-alloc-cond-notes').value = '';
    document.getElementById('new-alloc-checklist').innerHTML = DEFAULT_HANDOVER_ACCESSORIES.map((name, i) => `
      <label class="chk-pill"><input type="checkbox" class="alloc-chk-item" value="${_esc(name)}" ${i < 2 ? 'checked' : ''} /> <span>${_esc(name)}</span></label>
    `).join('');
    openModal('new-allocation-modal');
  } catch (e) {
    uiAlert(e.message, { title: 'Load Directory Failed', tone: 'error' });
  }
}

async function submitNewAllocation(submitImmediately) {
  const asset_uuid = document.getElementById('new-alloc-asset')?.value;
  const employee_user_uuid = document.getElementById('new-alloc-employee')?.value;
  if (!asset_uuid || !employee_user_uuid) return uiAlert('Select both an available asset and an employee.', { title: 'Required Fields', tone: 'warn' });
  const accessories = Array.from(document.querySelectorAll('.alloc-chk-item:checked')).map(el => ({ item_name: el.value, is_included: true, serial_or_qty: '1' }));
  try {
    const res = await api('/api/v1/allocations', {
      method: 'POST',
      headers: { 'Idempotency-Key': `alloc-${Date.now()}-${Math.random().toString(36).slice(2, 8)}` },
      body: JSON.stringify({
        asset_uuid,
        employee_user_uuid,
        allocation_type: document.getElementById('new-alloc-type')?.value || 'Permanent',
        allocation_date: document.getElementById('new-alloc-date')?.value || '',
        expected_return_date: document.getElementById('new-alloc-return')?.value || '',
        condition_grade: document.getElementById('new-alloc-cond')?.value || 'GOOD',
        condition_notes: document.getElementById('new-alloc-cond-notes')?.value || '',
        manager_approval_required: Boolean(document.getElementById('new-alloc-mgr-req')?.checked),
        remarks: document.getElementById('new-alloc-remarks')?.value || '',
        accessories,
        submit_immediately: Boolean(submitImmediately),
      }),
    });
    closeModal('new-allocation-modal');
    toast(`Allocation ${res.alloc_uid} created (${res.status})`);
    await loadAllocationsTab();
    openAllocationDetail(res.alloc_uid);
  } catch (e) {
    uiAlert(e.message, { title: 'Allocation Error', tone: 'error' });
  }
}

async function openAllocationDetail(allocUid) {
  try {
    const d = await api(`/api/v1/allocations/${encodeURIComponent(allocUid)}`);
    entState.currentDetail = d;
    if (d.allocation.is_own_employee && d.allocation.status === 'PENDING_EMPLOYEE_ACKNOWLEDGEMENT') {
      api(`/api/v1/allocations/${encodeURIComponent(allocUid)}/view`, { method: 'POST' }).catch(() => {});
    }
    renderAllocationDetailModal(d);
    openModal('alloc-detail-modal');
  } catch (e) {
    uiAlert(e.message, { title: 'Load Allocation Failed', tone: 'error' });
  }
}

function renderAllocationDetailModal(d) {
  const a = d.allocation;
  const ast = d.asset;
  document.getElementById('alloc-det-title').textContent = `${a.alloc_uid} (v${a.current_doc_version}) — ${ast.asset_id}`;
  document.getElementById('alloc-det-sub').innerHTML = `${allocStatusBadge(a.status)} • Employee: <strong>${_esc(a.employee_name)}</strong> (${_esc(a.employee_id)}) • Dept: ${_esc(a.department)}`;
  document.getElementById('alloc-det-stepper').innerHTML = buildWorkflowStepperHtml(a.status);

  const accHtml = (d.accessories || []).length
    ? d.accessories.map(x => `<span class="badge b-blue" style="margin:2px;">✓ ${_esc(x.item_name)}</span>`).join('')
    : '<span style="color:var(--muted);">None selected</span>';

  const approvalsHtml = (d.approvals || []).length
    ? d.approvals.map(ap => `<div class="ent-ev-row"><strong>${_esc(ap.approval_uid)}</strong> • ${_esc(ap.decision_status)} by <strong>${_esc(ap.actor_name)}</strong> (${_esc(ap.employee_id)}, ${_esc(ap.actor_role)})<div style="font-size:11.5px;color:var(--muted);">${_esc(ap.occurred_at_utc)} UTC (${_esc(ap.timezone)}) • Auth: ${_esc(ap.auth_method)}${ap.reason_code ? ` • Reason: ${_esc(ap.reason_code)}` : ''}${ap.comments ? ` • ${_esc(ap.comments)}` : ''}</div></div>`).join('')
    : '<div style="font-size:12px;color:var(--muted);">No IT Engineering or Manager review recorded yet.</div>';

  const acksHtml = (d.acknowledgements || []).length
    ? d.acknowledgements.map(ak => `<div class="ent-ev-row"><strong>${_esc(ak.ack_uid)}</strong> • ${_esc(ak.decision)} by <strong>${_esc(ak.employee_name)}</strong> (${_esc(ak.employee_id)})<div style="font-size:11.5px;color:var(--muted);">${_esc(ak.occurred_at_utc)} UTC (${_esc(ak.timezone)}) • Auth: ${_esc(ak.auth_method)}${ak.reason_code ? ` • Reason: ${_esc(ak.reason_code)}` : ''}</div></div>`).join('')
    : '<div style="font-size:12px;color:var(--muted);">Pending employee acknowledgement.</div>';

  const prevHtml = (d.previous_assignments || []).map(p => `<div style="font-size:12px;padding:3px 0;">${_esc(p.employee_name)} — ${_esc(p.assigned_from)} → ${_esc(p.assigned_to || 'Current')} ${p.is_current ? '<span class="badge b-green">Current</span>' : ''}</div>`).join('') || '<span style="font-size:12px;color:var(--muted);">First assignment</span>';

  const photosHtml = (d.photos || []).map(p => `<a href="/api/v1/allocations/${_esc(a.alloc_uid)}/photos/${_esc(p.file_uuid)}" target="_blank" class="badge b-blue" style="text-decoration:none;margin:2px;">📷 ${_esc(p.photo_category)}</a>`).join('') || '<span style="font-size:12px;color:var(--muted);">No handover photos</span>';

  const docHtml = (d.document_versions || []).map(dv => `<div class="ent-ev-row"><strong>v${_esc(dv.version_label)}</strong> (${_esc(dv.doc_status)}) • Generated: ${_esc(dv.generated_at_utc)} UTC<div style="font-size:11px;word-break:break-all;color:var(--muted);">SHA-256: <code>${_esc(dv.sha256_hex || '—')}</code></div></div>`).join('') || '';

  document.getElementById('alloc-det-body').innerHTML = `
    <div class="ent-two-col">
      <div class="ent-box">
        <h4>Asset &amp; Handover Details</h4>
        <div class="ent-kv"><span>Asset ID:</span><strong>${_esc(ast.asset_id)} (${_esc(ast.category)})</strong></div>
        <div class="ent-kv"><span>Make / Model:</span><strong>${_esc(ast.make)} ${_esc(ast.model)}</strong></div>
        <div class="ent-kv"><span>Serial Number:</span><strong>${_esc(ast.serial_number || '—')}</strong></div>
        <div class="ent-kv"><span>Location:</span><span>${_esc(ast.site)} / ${_esc(ast.location)}</span></div>
        <div class="ent-kv"><span>Condition:</span><strong>${_esc(d.conditions?.[0]?.condition_grade || 'GOOD')}</strong></div>
        <div style="margin-top:8px;"><div style="font-size:11.5px;font-weight:700;color:var(--muted);margin-bottom:4px;">Handover Accessories:</div>${accHtml}</div>
        <div style="margin-top:8px;"><div style="font-size:11.5px;font-weight:700;color:var(--muted);margin-bottom:4px;">Evidence Photos:</div>${photosHtml}</div>
        ${hasEntPerm('allocation.create') && a.status !== 'FINALIZED' ? `<div style="margin-top:8px;"><label class="btn btn-outline btn-sm" style="cursor:pointer;">+ Upload Handover Photo<input type="file" accept="image/*" style="display:none;" onchange="uploadAllocPhoto('${_esc(a.alloc_uid)}', this)" /></label></div>` : ''}
      </div>
      <div class="ent-box">
        <h4>Approval &amp; Acknowledgement Trail</h4>
        <div style="margin-bottom:10px;"><div style="font-size:11.5px;font-weight:700;color:var(--muted);margin-bottom:4px;">IT Engineering / Manager Sign-Off:</div>${approvalsHtml}</div>
        <div style="margin-bottom:10px;"><div style="font-size:11.5px;font-weight:700;color:var(--muted);margin-bottom:4px;">Employee Acknowledgement:</div>${acksHtml}</div>
        <div><div style="font-size:11.5px;font-weight:700;color:var(--muted);margin-bottom:4px;">Asset Assignment Lineage:</div>${prevHtml}</div>
      </div>
    </div>
    ${docHtml ? `<div class="ent-box" style="margin-top:12px;"><h4>Immutable Document Versions &amp; SHA-256 Digests</h4>${docHtml}</div>` : ''}
  `;

  // Role-gated action buttons
  const actBar = document.getElementById('alloc-det-actions');
  const btns = [];
  if (a.status === 'ALLOCATED' && hasEntPerm('allocation.initiate')) {
    btns.push(`<button class="btn btn-primary" onclick="submitAllocForApproval('${_esc(a.alloc_uid)}', ${a.lock_version})">Submit for IT Approval</button>`);
  }
  if ((a.status === 'PENDING_IT_APPROVAL' || a.status === 'PENDING_MANAGER_APPROVAL') && (hasEntPerm('approval.it.decide') || hasEntPerm('approval.manager.decide'))) {
    btns.push(`<button class="btn btn-primary" onclick="openApproveConfirmModal('${_esc(a.alloc_uid)}', ${a.lock_version})">APPROVE</button>`);
    btns.push(`<button class="btn btn-danger" onclick="openRejectOrCorrectionPrompt('${_esc(a.alloc_uid)}', ${a.lock_version}, 'reject')">REJECT</button>`);
    btns.push(`<button class="btn btn-outline" onclick="openRejectOrCorrectionPrompt('${_esc(a.alloc_uid)}', ${a.lock_version}, 'request-correction')">REQUEST CORRECTION</button>`);
  }
  if (['CORRECTION_REQUIRED', 'IT_REJECTED', 'EMPLOYEE_REJECTED'].includes(a.status) && hasEntPerm('allocation.create')) {
    btns.push(`<button class="btn btn-primary" onclick="openCorrectionVersionPrompt('${_esc(a.alloc_uid)}', ${a.lock_version})">Create Corrected Version (${_esc(a.current_doc_version)} → next)</button>`);
  }
  if (a.status === 'PENDING_EMPLOYEE_ACKNOWLEDGEMENT' && a.is_own_employee) {
    btns.push(`<button class="btn btn-primary" onclick="openEmployeeAcceptModal('${_esc(a.alloc_uid)}', ${a.lock_version})">ACCEPT ASSET</button>`);
    btns.push(`<button class="btn btn-danger" onclick="openEmployeeRejectPrompt('${_esc(a.alloc_uid)}', ${a.lock_version})">REJECT</button>`);
  }
  if (a.status === 'FINALIZED') {
    if (hasEntPerm('allocation.reassign')) btns.push(`<button class="btn btn-outline" onclick="openReassignPrompt('${_esc(a.alloc_uid)}', ${a.lock_version})">Reassign Asset</button>`);
    if (hasEntPerm('asset.return')) btns.push(`<button class="btn btn-outline" onclick="openReturnPrompt('${_esc(a.alloc_uid)}', ${a.lock_version})">Process Return / Revoke</button>`);
  }
  if (d.document) {
    btns.push(`<a class="btn btn-outline" href="/api/v1/documents/${_esc(d.document.doc_uid)}/download?download=1" target="_blank" style="text-decoration:none;">Download Final PDF</a>`);
  } else {
    btns.push(`<a class="btn btn-outline" href="/api/v1/documents/${_esc(a.alloc_uid)}/download?preview=1" target="_blank" style="text-decoration:none;">Draft PDF Preview</a>`);
  }
  actBar.innerHTML = btns.join('');
}

async function submitAllocForApproval(uid, ver) {
  try {
    await api(`/api/v1/allocations/${encodeURIComponent(uid)}/submit`, {
      method: 'POST',
      headers: { 'Idempotency-Key': `sub-${uid}-${ver}` },
      body: JSON.stringify({ expected_version: ver }),
    });
    toast('Submitted for approval');
    await openAllocationDetail(uid);
    loadAllocationsTab();
  } catch (e) { uiAlert(e.message, { title: 'Submit Failed', tone: 'error' }); }
}

function openApproveConfirmModal(uid, ver) {
  const a = entState.currentDetail.allocation;
  entState.sigActionMode = 'approve';
  document.getElementById('ent-confirm-title').textContent = 'Confirm Electronic Approval';
  document.getElementById('ent-confirm-msg').innerHTML = `You are approving allocation of Asset <strong>${_esc(a.asset_id || entState.currentDetail.asset.asset_id)}</strong> to <strong>${_esc(a.employee_name)}</strong>.<br><br>By selecting <strong>Confirm Approval</strong>, you confirm that:<ul><li>Asset details are correct.</li><li>Serial number has been verified.</li><li>Asset is physically available.</li><li>Allocation is authorized.</li><li>This approval will be recorded in the immutable audit trail.</li></ul>`;
  document.getElementById('ent-confirm-terms').checked = false;
  document.getElementById('ent-confirm-comments').value = '';
  document.getElementById('ent-confirm-opt-sig').value = '';
  document.getElementById('ent-confirm-btn').textContent = 'Confirm Approval';
  document.getElementById('ent-confirm-btn').onclick = () => executeApproveOrAccept(uid, ver, 'approve');
  openModal('ent-confirm-modal');
}

function openEmployeeAcceptModal(uid, ver) {
  const a = entState.currentDetail.allocation;
  entState.sigActionMode = 'accept';
  document.getElementById('ent-confirm-title').textContent = 'Acknowledge & Accept IT Asset';
  document.getElementById('ent-confirm-msg').innerHTML = `You are electronically acknowledging receipt of Asset <strong>${_esc(entState.currentDetail.asset.asset_id)}</strong> (S/N: ${_esc(entState.currentDetail.asset.serial_number || '—')}) under IT Asset Policy ${_esc(a.terms_version)}. This generates the finalized immutable PDF, SHA-256 digest, and audit record.`;
  document.getElementById('ent-confirm-terms').checked = false;
  document.getElementById('ent-confirm-comments').value = '';
  document.getElementById('ent-confirm-opt-sig').value = '';
  document.getElementById('ent-confirm-btn').textContent = 'Confirm Acceptance';
  document.getElementById('ent-confirm-btn').onclick = () => executeApproveOrAccept(uid, ver, 'accept');
  openModal('ent-confirm-modal');
}

async function executeApproveOrAccept(uid, ver, mode) {
  if (!document.getElementById('ent-confirm-terms').checked) {
    return uiAlert('Please check the confirmation box before proceeding.', { title: 'Confirmation Required', tone: 'warn' });
  }
  const comments = document.getElementById('ent-confirm-comments').value.trim();
  let optSig = document.getElementById('ent-confirm-opt-sig').value.trim();
  const typedName = (document.getElementById('ent-opt-typed-name')?.value || '').trim();
  if (typedName && !optSig) {
    // Render crisp optional single-use visual PNG if user typed a visual stamp
    const c = document.createElement('canvas'); c.width = 360; c.height = 90;
    const ctx = c.getContext('2d'); ctx.font = 'italic 600 32px Georgia, serif'; ctx.fillStyle = '#0F172A';
    ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillText(typedName, 180, 45);
    optSig = c.toDataURL('image/png');
  }
  const endpoint = mode === 'approve' ? `/api/v1/allocations/${encodeURIComponent(uid)}/approve` : `/api/v1/allocations/${encodeURIComponent(uid)}/acknowledge`;
  const payload = mode === 'approve'
    ? { expected_version: ver, confirm_checklist: true, comments, optional_signature_b64: optSig }
    : { expected_version: ver, decision: 'ACCEPTED', terms_accepted: true, comments, optional_signature_b64: optSig };
  try {
    const res = await api(endpoint, {
      method: 'POST',
      headers: { 'Idempotency-Key': `${mode}-${uid}-${ver}` },
      body: JSON.stringify(payload),
    });
    closeModal('ent-confirm-modal');
    toast(mode === 'approve' ? `Approved (${res.approval_uid})` : `Asset Accepted & Finalized (${res.document?.doc_uid || ''})`);
    await openAllocationDetail(uid);
    loadAllocationsTab();
  } catch (e) { uiAlert(e.message, { title: 'Action Failed', tone: 'error' }); }
}

async function openRejectOrCorrectionPrompt(uid, ver, endpointAct) {
  const title = endpointAct === 'reject' ? 'Reject Asset Allocation' : 'Request Allocation Correction';
  const reason = await uiPrompt(`Enter mandatory ${endpointAct === 'reject' ? 'rejection' : 'correction'} reason:`, { title, tone: 'warn', placeholder: 'e.g. Serial number does not match physical device' });
  if (!reason || !reason.trim()) return;
  try {
    await api(`/api/v1/allocations/${encodeURIComponent(uid)}/${endpointAct}`, {
      method: 'POST',
      body: JSON.stringify({ expected_version: ver, reason: reason.trim(), comments: reason.trim() }),
    });
    toast(endpointAct === 'reject' ? 'Allocation rejected and logged' : 'Correction requested');
    await openAllocationDetail(uid);
    loadAllocationsTab();
  } catch (e) { uiAlert(e.message, { title: 'Failed', tone: 'error' }); }
}

async function openEmployeeRejectPrompt(uid, ver) {
  const reason = await uiPrompt('Reason for rejecting this asset (required for audit trail):', { title: 'Reject Asset', tone: 'warn', placeholder: 'e.g. Serial number shown does not match physical device' });
  if (!reason || !reason.trim()) return;
  try {
    await api(`/api/v1/allocations/${encodeURIComponent(uid)}/acknowledge`, {
      method: 'POST',
      body: JSON.stringify({ expected_version: ver, decision: 'REJECTED', reason: reason.trim(), comments: reason.trim() }),
    });
    toast('Asset rejection recorded and IT notified');
    await openAllocationDetail(uid);
    loadAllocationsTab();
  } catch (e) { uiAlert(e.message, { title: 'Reject Failed', tone: 'error' }); }
}

async function openCorrectionVersionPrompt(uid, ver) {
  const reason = await uiPrompt('Reason for creating new document version:', { title: 'New Allocation Version', tone: 'info', placeholder: 'e.g. Corrected verified serial number' });
  if (!reason || !reason.trim()) return;
  const newSerial = await uiPrompt('Updated Serial Number (leave blank to keep current):', { title: 'Serial Number Correction', defaultValue: entState.currentDetail.asset.serial_number || '' });
  try {
    const res = await api(`/api/v1/allocations/${encodeURIComponent(uid)}/new-version`, {
      method: 'POST',
      body: JSON.stringify({ expected_version: ver, reason: reason.trim(), serial_number: (newSerial || '').trim(), submit_immediately: true }),
    });
    toast(`Created v${res.version} and submitted for re-approval`);
    await openAllocationDetail(uid);
    loadAllocationsTab();
  } catch (e) { uiAlert(e.message, { title: 'Version Update Failed', tone: 'error' }); }
}

async function openReassignPrompt(uid, ver) {
  const targetUser = await uiPrompt('Enter target Employee Username or Employee ID (e.g. EMP-00003):', { title: 'Reassign Finalized Asset', tone: 'info' });
  if (!targetUser || !targetUser.trim()) return;
  const reason = await uiPrompt('Reason for reassignment:', { title: 'Reassignment Reason', defaultValue: 'Department / Role Transfer' });
  if (!reason) return;
  try {
    const res = await api(`/api/v1/allocations/${encodeURIComponent(uid)}/reassign`, {
      method: 'POST',
      body: JSON.stringify({ expected_version: ver, new_employee_user_uuid: targetUser.trim(), reason: reason.trim(), submit_immediately: true }),
    });
    toast(`Reassigned! Preserved ${uid}; created ${res.new_alloc_uid}`);
    await loadAllocationsTab();
    openAllocationDetail(res.new_alloc_uid);
  } catch (e) { uiAlert(e.message, { title: 'Reassign Failed', tone: 'error' }); }
}

async function openReturnPrompt(uid, ver) {
  const cond = await uiPrompt('Return Inspection Condition (NEW / GOOD / USED / DAMAGED):', { title: 'Asset Return Inspection', defaultValue: 'GOOD' });
  if (!cond) return;
  const target = await uiPrompt('Target Asset Status (AVAILABLE / REPAIR / RETIRED):', { title: 'Post-Return Status', defaultValue: 'AVAILABLE' });
  if (!target) return;
  const missing = await uiPrompt('Missing accessories or damage notes (optional):', { title: 'Inspection Notes', defaultValue: 'None' });
  try {
    await api(`/api/v1/allocations/${encodeURIComponent(uid)}/return`, {
      method: 'POST',
      body: JSON.stringify({ expected_version: ver, condition_grade: cond.trim().toUpperCase(), target_asset_status: target.trim().toUpperCase(), missing_accessories: missing || '' }),
    });
    toast(`Return inspected & allocation ${uid} revoked`);
    await openAllocationDetail(uid);
    loadAllocationsTab();
  } catch (e) { uiAlert(e.message, { title: 'Return Failed', tone: 'error' }); }
}

async function uploadAllocPhoto(uid, input) {
  const f = input?.files?.[0];
  if (!f) return;
  const fd = new FormData();
  fd.append('file', f);
  fd.append('category', 'serial');
  try {
    await api(`/api/v1/allocations/${encodeURIComponent(uid)}/photos`, { method: 'POST', body: fd });
    toast('Handover evidence photo stored securely in vault');
    await openAllocationDetail(uid);
  } catch (e) { uiAlert(e.message, { title: 'Photo Upload Failed', tone: 'error' }); }
  input.value = '';
}
