// ── Audit, Movements, Handovers, Approvals, Logs, Settings & Users ─────────
    function switchAuditMode(mode) {
      auditMode = mode;
      document.getElementById('audit-tab-assets-btn').className = `btn btn-sm ${mode === 'assets' ? 'btn-primary' : 'btn-outline'}`;
      document.getElementById('audit-tab-acc-btn').className = `btn btn-sm ${mode === 'accessories' ? 'btn-primary' : 'btn-outline'}`;
      document.getElementById('audit-assets-wrap').classList.toggle('hidden', mode !== 'assets');
      document.getElementById('audit-acc-wrap').classList.toggle('hidden', mode !== 'accessories');
      renderAudit();
    }

    async function loadAudit() {
      const data = await api('/api/audit');
      state.audit = data;
      const pct = data.pct ?? 0;
      const bar = document.getElementById('audit-progress-bar');
      bar.style.width = `${pct}%`;
      bar.style.background = pct < 50 ? '#EF4444' : (pct < 100 ? '#F59E0B' : '#10B981');
      document.getElementById('audit-progress-text').textContent = `${data.audited_today}/${data.total} (${pct}%)`;
      document.getElementById('audit-status-pill').innerHTML = `${statusBadge(data.completed ? 'OK' : 'Due')} <span style="font-size:11.5px; color:var(--muted); margin-left:4px;">(${data.interval_label || '1 Day'})</span>`;
      document.getElementById('audit-tab-assets-btn').textContent = `IT Assets (${(data.assets || []).length})`;
      document.getElementById('audit-tab-acc-btn').textContent = `Accessories (${(data.accessories || []).length})`;
      renderAudit();
      renderAuditHistoryRows();
    }

    function renderAuditHistoryRows() {
      const tb = document.getElementById('audit-history-tbody');
      if (!tb) return;
      tb.innerHTML = ((state.audit && state.audit.audit_history) || []).map(h => `
        <tr><td style="white-space:nowrap;">${h.timestamp}</td><td><strong>${h.staff_name}</strong></td><td>${h.record_id || '—'}</td><td>${statusBadge(h.action)}</td><td>${h.summary || ''}</td></tr>
      `).join('') || '<tr><td colspan="5" style="text-align:center;color:var(--muted)">No audit history yet</td></tr>';
    }

    function openAuditHistoryModal() {
      renderAuditHistoryRows();
      openModal('audit-history-modal');
    }

    function renderAudit() {
      const data = state.audit || { assets: [], accessories: [], today: '' };
      const q = (document.getElementById('audit-search')?.value || '').toLowerCase();
      const canW = hasPerm('audit', 'write');
      const rows = (data.assets || []).filter(a => !q || JSON.stringify(a).toLowerCase().includes(q));
      document.getElementById('audit-tbody').innerHTML = rows.map(a => {
        const isVerified = a.verification === 'OK' && !a.audit_pending;
        return `
        <tr>
          <td><input type="checkbox" class="audit-chk" value="${a.id}" ${isVerified ? 'disabled' : 'checked'}></td>
          <td><a href="javascript:void(0)" onclick="openTimeline(${a.id})" style="color:var(--brand); font-weight:700; text-decoration:none;">${a.asset_id}</a></td><td>${a.category || ''}</td><td>${a.item_description || ''}</td>
          <td>${a.serial_number || ''}</td><td>${a.location || ''}</td><td>${a.assigned_to || ''}</td>
          <td>${a.last_verified || 'Never'}</td><td>${a.next_audit_due || 'Due Now'}</td><td>${a.verified_by || '—'}</td>
          <td>${statusBadge(a.verification)}</td>
          <td style="text-align:right;">${canW ? (isVerified ? '<button class="btn btn-sm" disabled style="background:#E2E8F0; color:#64748B; border-color:#CBD5E1; cursor:not-allowed;">Verified</button>' : `<button class="btn btn-primary btn-sm" onclick="markSingleAudited(${a.id})">Mark Audited</button>`) : '—'}</td>
        </tr>`;
      }).join('');

      const accRows = (data.accessories || []).filter(s => !q || JSON.stringify(s).toLowerCase().includes(q));
      document.getElementById('audit-acc-tbody').innerHTML = accRows.map(s => {
        const isVerified = s.verification === 'OK' && !s.audit_pending;
        return `
        <tr>
          <td><input type="checkbox" class="audit-acc-chk" value="${s.id}" ${isVerified ? 'disabled' : 'checked'}></td>
          <td><a href="javascript:void(0)" onclick="openAccDetailModal(${s.id}, { readOnly: true })" style="color:var(--brand); font-weight:700; text-decoration:none;">${s.storage_id}</a></td>
          <td>${s.asset_id || '—'}</td>
          <td>${s.site || '—'}</td><td>${s.location || ''}</td><td>${s.category || ''}</td><td>${s.item_description || ''}</td>
          <td><strong>${s.available_stock}</strong> / ${s.quantity}</td>
          <td>${s.last_checked || 'Never'}</td><td>${s.next_audit_due || 'Due Now'}</td><td>${s.checked_by || '—'}</td>
          <td>${statusBadge(s.verification)}</td>
          <td style="text-align:right;">${canW ? (isVerified ? '<button class="btn btn-sm" disabled style="background:#E2E8F0; color:#64748B; border-color:#CBD5E1; cursor:not-allowed;">Verified</button>' : `<button class="btn btn-primary btn-sm" onclick="markSingleAccAudited(${s.id})">Mark Audited</button>`) : '—'}</td>
        </tr>`;
      }).join('');
    }

    function toggleAuditAll(checked) {
      document.querySelectorAll('.audit-chk:not(:disabled)').forEach(c => { c.checked = checked; });
    }
    function toggleAuditAccAll(checked) {
      document.querySelectorAll('.audit-acc-chk:not(:disabled)').forEach(c => { c.checked = checked; });
    }

    async function markSingleAudited(id) {
      await api('/api/audit/verify', { method: 'POST', body: JSON.stringify({ asset_ids: [id] }) });
      toast('Asset audited');
      await Promise.all([loadAudit(), loadAssets(), loadDashboard(), loadAlerts()]);
    }

    async function markSingleAccAudited(id) {
      await api('/api/audit/verify', { method: 'POST', body: JSON.stringify({ storage_ids: [id] }) });
      toast('Accessory audited');
      await Promise.all([loadAudit(), loadStorage(), loadDashboard(), loadAlerts()]);
    }

    async function auditSelected() {
      if (auditMode === 'accessories') {
        const sids = Array.from(document.querySelectorAll('.audit-acc-chk:checked')).map(c => Number(c.value));
        if (!sids.length) { uiAlert('Select at least one accessory to audit.', { title: 'No Selection', tone: 'warn' }); return; }
        await api('/api/audit/verify', { method: 'POST', body: JSON.stringify({ storage_ids: sids }) });
        toast(`Audited ${sids.length} selected accessory record(s)`);
        await Promise.all([loadAudit(), loadStorage(), loadDashboard(), loadAlerts()]);
      } else {
        const ids = Array.from(document.querySelectorAll('.audit-chk:checked')).map(c => Number(c.value));
        if (!ids.length) { uiAlert('Select at least one asset to audit.', { title: 'No Selection', tone: 'warn' }); return; }
        await api('/api/audit/verify', { method: 'POST', body: JSON.stringify({ asset_ids: ids }) });
        toast(`Audited ${ids.length} selected asset(s)`);
        await Promise.all([loadAudit(), loadAssets(), loadDashboard(), loadAlerts()]);
      }
    }

    async function auditAll() {
      await api('/api/audit/verify', { method: 'POST', body: JSON.stringify({ all: true }) });
      toast('Full audit completed for IT Assets & Accessories');
      await Promise.all([loadAudit(), loadAssets(), loadStorage(), loadDashboard(), loadAlerts()]);
    }


    async function loadMovements() {
      const rows = await api('/api/movements');
      state.movements = rows;
      const activeRows = rows.filter(m => !['Completed', 'Rejected'].includes(m.status));
      const canApproveMov = hasPerm('approvals', 'approve');
      document.getElementById('movement-tbody').innerHTML = activeRows.map(m => {
        const idx = rows.indexOf(m);
        return `
        <tr>
          <td>${m.movement_date}</td><td>${statusBadge(m.source_type === 'storage' ? 'Accessories' : (m.source_type === 'batch' ? 'Batch' : 'IT Asset'))}</td>
          <td><strong>${m.asset_id}</strong></td><td>${m.item_description || ''}</td><td>${m.serial_number || '—'}</td><td>${m.quantity || 1}</td>
          <td>${m.from_location || '—'}</td><td>${m.to_location}</td><td>${m.dc_number || '—'}</td>
          <td>${m.dc_file ? `<a class="btn btn-outline btn-sm" target="_blank" href="/api/uploads/${m.dc_file}">View File</a>` : '—'}</td>
          <td>${m.moved_by}</td><td>${statusBadge(m.status)}</td>
          <td><div class="actions-cell">
            ${m.status === 'Pending' && canApproveMov ? `<button class="btn btn-success btn-sm" onclick="reviewMovement(${m.id}, 'Approved')">Approve</button><button class="btn btn-danger btn-sm" onclick="reviewMovement(${m.id}, 'Rejected')">Reject</button>` : ''}
            ${m.status !== 'Pending' ? '—' : ''}
          </div></td>
        </tr>`;
      }).join('') || '<tr><td colspan="13" style="text-align:center;color:var(--muted)">No active asset movements (see History for completed transfers)</td></tr>';
    }

    let sectionHistoryState = { cols: [], rows: [] };

    function renderSectionHistoryRows() {
      const q = (document.getElementById('sh-modal-search')?.value || '').toLowerCase();
      const filtered = sectionHistoryState.rows.filter(r => !q || r.join(' ').toLowerCase().includes(q));
      const colspan = sectionHistoryState.cols.length || 1;
      document.getElementById('sh-modal-body').innerHTML = filtered.map(r => `<tr>${r.map(c => `<td>${c}</td>`).join('')}</tr>`).join('') || `<tr><td colspan="${colspan}" style="text-align:center; color:var(--muted);">No history records found</td></tr>`;
    }

    async function openStandbyHistoryModal() {
      const d = await api('/api/history?section=Standby&limit=100');
      const cols = ['Timestamp', 'Asset ID', 'Action', 'Handled By', 'Details'];
      const rows = (d.logs || []).map(l => [
        l.timestamp || '', `<strong>${l.record_id || '—'}</strong>`, statusBadge(l.action), l.staff_name || '—', l.summary || ''
      ]);
      sectionHistoryState = { cols, rows };
      document.getElementById('sh-modal-title').textContent = 'Standby Asset & Return History';
      document.getElementById('sh-modal-sub').textContent = `${rows.length} logged standby event(s) including returned items`;
      document.getElementById('sh-modal-search').value = '';
      document.getElementById('sh-modal-head').innerHTML = `<tr>${cols.map(c => `<th>${c}</th>`).join('')}</tr>`;
      renderSectionHistoryRows();
      openModal('section-history-modal');
    }

    async function openMovementHistoryModal() {
      const rowsAll = await api('/api/movements');
      state.movements = rowsAll;
      const done = rowsAll.filter(m => ['Completed', 'Rejected'].includes(m.status));
      const cols = ['Date', 'Source', 'Asset / Storage ID', 'Description', 'Qty', 'From → To', 'DC #', 'Document', 'Moved By', 'Status', 'Action'];
      const rows = done.map(m => {
        const idx = rowsAll.indexOf(m);
        return [
          m.movement_date || '',
          statusBadge(m.source_type === 'storage' ? 'Accessories' : (m.source_type === 'batch' ? 'Batch' : 'IT Asset')),
          `<strong>${m.asset_id}</strong>`,
          m.item_description || '',
          m.quantity || 1,
          `${m.from_location || '—'} &rarr; ${m.to_location || '—'}`,
          m.dc_number || '—',
          m.dc_file ? `<a class="btn btn-outline btn-sm" target="_blank" href="/api/uploads/${m.dc_file}">View File</a>` : '—',
          m.moved_by || '—',
          statusBadge(m.status),
          m.status === 'Completed' ? `<button class="btn btn-primary btn-sm" onclick="openDcEmailModal(${idx})">DC Email</button>` : '—'
        ];
      });
      sectionHistoryState = { cols, rows };
      document.getElementById('sh-modal-title').textContent = 'Completed Asset Movement History';
      document.getElementById('sh-modal-sub').textContent = `${rows.length} completed / closed transfer(s)`;
      document.getElementById('sh-modal-search').value = '';
      document.getElementById('sh-modal-head').innerHTML = `<tr>${cols.map(c => `<th>${c}</th>`).join('')}</tr>`;
      renderSectionHistoryRows();
      openModal('section-history-modal');
    }

    async function reviewMovement(movId, decision) {
      try {
        await api(`/api/movements/${movId}/review`, { method: 'POST', body: JSON.stringify({ decision }) });
        toast(`Movement ${decision.toLowerCase()}`);
        await Promise.all([loadMovements(), loadAssets(), loadStorage(), loadApprovals(), loadDashboard(), loadAlerts()]);
      } catch (e) { uiAlert(e.message); }
    }

    function openDcEmailModal(idx) {
      const m = state.movements[idx];
      let items = [];
      try { items = JSON.parse(m.items_json || '[]'); } catch (_) {}
      if (!items.length) {
        items = [{ item_description: m.item_description, category: m.source_type === 'storage' ? 'Storage' : 'Asset', serial_number: '', quantity: m.quantity || 1, cost: '' }];
      }
      const basis = (m.movement_type || 'Non-Returnable').toLowerCase().includes('non') ? 'non-return' : 'returnable';
      const rowsHtml = items.map((it, i) => `
        <tr>
          <td style="border:1px solid #94A3B8; padding:6px 10px;">${i + 1}</td>
          <td style="border:1px solid #94A3B8; padding:6px 10px;">${it.item_description || ''}</td>
          <td style="border:1px solid #94A3B8; padding:6px 10px;">${it.category || ''}</td>
          <td style="border:1px solid #94A3B8; padding:6px 10px;">${it.serial_number || ''}</td>
          <td style="border:1px solid #94A3B8; padding:6px 10px;">${it.quantity || 1}</td>
          <td style="border:1px solid #94A3B8; padding:6px 10px;">${it.cost || ''}</td>
        </tr>`).join('');

      document.getElementById('dc-email-preview').innerHTML = `
        <p>Hi Team,</p>
        <p style="margin:10px 0;">Requesting DC to send the following items from <strong>${m.from_location || 'Plant'}</strong> to <strong>${m.to_location}</strong> on <strong>${basis}</strong> basis${m.dc_number ? ` (Ref: ${m.dc_number})` : ''}</p>
        <table style="border-collapse:collapse; width:100%; font-size:12.5px; margin-top:10px;">
          <thead>
            <tr style="background:#E2E8F0;">
              <th style="border:1px solid #94A3B8; padding:6px 10px; text-align:left;">S.No</th>
              <th style="border:1px solid #94A3B8; padding:6px 10px; text-align:left;">Item Description</th>
              <th style="border:1px solid #94A3B8; padding:6px 10px; text-align:left;">Asset type</th>
              <th style="border:1px solid #94A3B8; padding:6px 10px; text-align:left;">Serial No.</th>
              <th style="border:1px solid #94A3B8; padding:6px 10px; text-align:left;">Qty</th>
              <th style="border:1px solid #94A3B8; padding:6px 10px; text-align:left;">Cost</th>
            </tr>
          </thead>
          <tbody>${rowsHtml}</tbody>
        </table>`;
      openModal('dc-email-modal');
    }

    async function copyDcEmailHtml() {
      const btn = _pendingClickBtn;
      const el = document.getElementById('dc-email-preview');
      try {
        await navigator.clipboard.write([
          new ClipboardItem({
            'text/html': new Blob([el.innerHTML], { type: 'text/html' }),
            'text/plain': new Blob([el.innerText], { type: 'text/plain' }),
          })
        ]);
        if (btn) finishButtonSuccess(btn, 'Copied!');
        toast('Copied formatted email & table for Outlook');
      } catch (_) {
        await navigator.clipboard.writeText(el.innerText);
        if (btn) finishButtonSuccess(btn, 'Copied!');
        toast('Copied email text to clipboard');
      }
    }

    function toggleMovementSource() {
      const isSt = document.getElementById('m-source_type').value === 'storage';
      document.getElementById('m-asset-wrap').classList.toggle('hidden', isSt);
      ['m-st-locker-wrap','m-st-cat-wrap','m-st-item-wrap','m-st-avail-wrap','m-st-cond-wrap','m-st-qty-wrap'].forEach(id => {
        document.getElementById(id).classList.toggle('hidden', !isSt);
      });
      if (isSt) onMoveLockerChange();
      else syncAssetMovementSource();
    }

    function openMovementModal(preselectId = null, sourceType = 'asset') {
      document.getElementById('m-source_type').value = sourceType;
      const active = state.assets.filter(a => a.status !== 'Scrap');
      document.getElementById('m-asset_db_id').innerHTML = active.map(a => `<option value="${a.id}">${a.asset_id} - ${a.item_description || ''}</option>`).join('');
      if (preselectId && sourceType === 'asset') document.getElementById('m-asset_db_id').value = String(preselectId);

      const lockers = Array.from(new Set(state.storage.filter(s => s.available_stock > 0).map(s => s.storage_id)));
      document.getElementById('m-st-locker').innerHTML = lockers.map(l => `<option value="${l}">${l}</option>`).join('');

      dcBatch = [];
      renderDcBatch();
      document.getElementById('m-date').value = new Date().toISOString().slice(0, 10);
      document.getElementById('m-cost').value = '';
      document.getElementById('m-to_loc').value = '';
      document.getElementById('m-dc_number').value = '';
      document.getElementById('m-reason').value = '';
      document.getElementById('m-doc_file').value = '';
      toggleMovementSource();
      openModal('movement-modal');
    }

    function addToDcBatch() {
      const stype = document.getElementById('m-source_type').value;
      const cost = document.getElementById('m-cost').value || '';
      if (stype === 'storage') {
        const sid = document.getElementById('m-st-item').value;
        const item = state.storage.find(s => String(s.id) === String(sid));
        if (!item) return;
        const qty = parseInt(document.getElementById('m-st-qty').value || '1', 10);
        dcBatch.push({ source_type: 'storage', id: item.id, asset_id: item.storage_id, item_description: item.item_description || item.category, category: item.category, serial_number: '', quantity: qty, cost, from_location: item.location || '', storage_id: item.storage_id });
      } else {
        const aid = document.getElementById('m-asset_db_id').value;
        const a = state.assets.find(x => String(x.id) === String(aid));
        if (!a) return;
        dcBatch.push({ source_type: 'asset', id: a.id, asset_id: a.asset_id, item_description: `${a.make_model || ''} ${a.item_description || ''}`.trim(), category: a.category, serial_number: a.serial_number || '', quantity: a.quantity || 1, cost: cost || a.cost || '', from_location: a.location || '', storage_id: a.storage_id || '' });
      }
      renderDcBatch();
    }

    function renderDcBatch() {
      document.getElementById('dc-batch-wrap').classList.toggle('hidden', dcBatch.length === 0);
      document.getElementById('dc-batch-tbody').innerHTML = dcBatch.map((it, i) => `
        <tr><td>${i + 1}</td><td>${it.item_description}</td><td>${it.category}</td><td>${it.serial_number || '—'}</td><td>${it.quantity}</td><td>${it.cost || '—'}</td><td><button type="button" class="btn btn-danger btn-sm" onclick="dcBatch.splice(${i},1); renderDcBatch()">×</button></td></tr>
      `).join('');
    }

    function syncAssetMovementSource() {
      const aid = document.getElementById('m-asset_db_id').value;
      const a = state.assets.find(x => String(x.id) === String(aid));
      document.getElementById('m-from_loc').value = a?.location || '—';
    }

    function onMoveLockerChange() {
      const locker = document.getElementById('m-st-locker').value;
      const inLocker = state.storage.filter(s => s.storage_id === locker && s.available_stock > 0);
      document.getElementById('m-from_loc').value = inLocker[0]?.location || '—';
      const cats = Array.from(new Set(inLocker.map(s => s.category || 'Other')));
      document.getElementById('m-st-cat').innerHTML = cats.map(c => `<option value="${c}">${c}</option>`).join('');
      onMoveCategoryChange();
    }

    function onMoveCategoryChange() {
      const locker = document.getElementById('m-st-locker').value;
      const cat = document.getElementById('m-st-cat').value;
      const items = state.storage.filter(s => s.storage_id === locker && (s.category || 'Other') === cat && s.available_stock > 0);
      document.getElementById('m-st-item').innerHTML = items.map(s => `<option value="${s.id}">${s.item_description || s.category} (${s.available_stock} avail)</option>`).join('');
      onMoveStorageItemChange();
    }

    function onMoveStorageItemChange() {
      const sid = document.getElementById('m-st-item').value;
      const item = state.storage.find(s => String(s.id) === String(sid));
      document.getElementById('m-st-avail').value = item ? item.available_stock : 0;
      document.getElementById('m-st-cond').value = item ? (item.condition || '—') : '—';
      document.getElementById('m-st-qty').max = item ? item.available_stock : 1;
      document.getElementById('m-st-qty').value = 1;
      if (item?.location) document.getElementById('m-from_loc').value = item.location;
    }

    async function submitMovement() {
      const stype = document.getElementById('m-source_type').value;
      const fd = new FormData();
      fd.append('source_type', stype);
      if (dcBatch.length > 0) {
        fd.append('items_json', JSON.stringify(dcBatch));
      } else if (stype === 'storage') {
        fd.append('storage_db_id', document.getElementById('m-st-item').value);
        fd.append('quantity', document.getElementById('m-st-qty').value);
      } else {
        fd.append('asset_db_id', document.getElementById('m-asset_db_id').value);
      }
      fd.append('movement_type', document.getElementById('m-mov_type').value);
      fd.append('movement_date', document.getElementById('m-date').value);
      fd.append('to_location', document.getElementById('m-to_loc').value);
      fd.append('to_storage_id', document.getElementById('m-to_storage').value);
      fd.append('dc_number', document.getElementById('m-dc_number').value);
      fd.append('reason', document.getElementById('m-reason').value);
      const doc = document.getElementById('m-doc_file').files[0]; if (doc) fd.append('doc_file', doc);
      try {
        const d = await api('/api/movements', { method: 'POST', body: fd });
        closeModal('movement-modal');
        toast(d.pending_approval ? 'Movement submitted for Admin approval' : 'Movement completed & stock updated');
        await Promise.all([loadMovements(), loadAssets(), loadStorage(), loadDashboard(), loadAlerts()]);
      } catch (e) { uiAlert(e.message); }
    }

    async function loadHandovers() {
      state.handovers = await api('/api/handovers');
      const adm = state.user?.is_admin;
      document.getElementById('handover-tbody').innerHTML = state.handovers.map((h, idx) => {
        const pct = h.completion_pct ?? 0;
        const barCol = pct < 50 ? '#EF4444' : (pct < 100 ? '#F59E0B' : '#10B981');
        return `
        <tr>
          <td style="white-space:nowrap;"><strong>${h.handover_date}</strong></td>
          <td>${h.outgoing_person || '—'}</td>
          <td>${h.incoming_person || '—'}</td>
          <td style="min-width:155px;">
            <div style="display:flex; align-items:center; gap:8px;">
              <div class="progress-track" style="flex:1; min-width:70px;"><div class="progress-fill" style="width:${pct}%; background:${barCol};"></div></div>
              <span style="font-size:12px; font-weight:700; color:${barCol};">${pct}%</span>
            </div>
            ${pct < 50 ? `<button class="btn btn-danger btn-sm" style="margin-top:5px;" onclick="openInvestigateModal(${idx})">Investigate</button>` : ''}
          </td>
          <td>${statusBadge(h.audit_status === 'Pending Audit' ? 'Pending' : 'OK')}</td>
          <td>${h.missing_items || '—'}</td><td>${h.damaged_items || '—'}</td>
          <td>${h.pending_actions || '—'}</td><td>${h.key_notes || '—'}</td>
          <td style="white-space:nowrap;">${adm ? `<button class="btn btn-outline btn-sm" onclick="openHandoverModal(${h.id})">Edit</button> <button class="btn btn-danger btn-sm" onclick="deleteHandover(${h.id})">Delete</button>` : '—'}</td>
        </tr>`;
      }).join('');
    }

    function openInvestigateModal(idx) {
      const h = state.handovers[idx];
      const checks = [
        ['IT Store Checked', h.it_store_checked],
        ['Pedestals Checked', h.pedestals_checked],
        ['Inventory Updated', h.inventory_updated],
        ['Open Tickets Reviewed', h.open_tickets_reviewed],
      ];
      document.getElementById('investigate-body').innerHTML = `
        <div style="background:#FEF2F2; border:1px solid #FCA5A5; border-radius:10px; padding:12px; margin-bottom:14px; font-size:13px;">
          <strong>Date:</strong> ${h.handover_date} &nbsp;|&nbsp; <strong>Outgoing:</strong> ${h.outgoing_person || '—'} (${h.outgoing_shift || ''}) &nbsp;|&nbsp; <strong>Incoming:</strong> ${h.incoming_person || '—'} (${h.incoming_shift || ''}) &nbsp;|&nbsp; <strong>Score:</strong> ${h.completion_pct}%
        </div>
        <div class="table-wrap" style="margin-bottom:14px;">
          <table><thead><tr><th>Checklist Item</th><th>Status</th></tr></thead><tbody>
            ${checks.map(([lbl, st]) => `<tr><td>${lbl}</td><td>${statusBadge((st || '').includes('Done') ? 'OK' : 'Overdue')} ${st || 'Pending'}</td></tr>`).join('')}
          </tbody></table>
        </div>
        <div class="form-grid" style="grid-template-columns:1fr; gap:8px; font-size:13px;">
          <div><strong>Missing Items:</strong> ${h.missing_items || 'None'}</div>
          <div><strong>Damaged Items:</strong> ${h.damaged_items || 'None'}</div>
          <div><strong>Pending Actions:</strong> ${h.pending_actions || 'None'}</div>
          <div><strong>Key Notes:</strong> ${h.key_notes || 'None'}</div>
        </div>`;
      openModal('investigate-modal');
    }

    function openHandoverModal(h = null) {
      if (typeof h === 'number') h = (state.handovers || []).find(x => x.id === h) || null;
      document.getElementById('handover-modal-title').textContent = h ? `Edit Handover (${h.handover_date})` : 'Log Shift Handover';
      document.getElementById('h-id').value = h?.id || '';
      ['handover_date','outgoing_shift','outgoing_person','incoming_shift','incoming_person','it_store_checked','pedestals_checked','inventory_updated','open_tickets_reviewed','missing_items','damaged_items','pending_actions','key_notes'].forEach(f => {
        const el = document.getElementById(`h-${f}`);
        if (el) el.value = h ? (h[f] ?? '') : (f === 'handover_date' ? new Date().toISOString().slice(0, 10) : (f.endsWith('checked') || f.endsWith('updated') || f.endsWith('reviewed') ? 'Done' : ''));
      });
      if (!h) document.getElementById('h-outgoing_person').value = state.user?.staff_name || '';
      openModal('handover-modal');
    }

    async function saveHandover() {
      try {
        const id = document.getElementById('h-id').value;
        const payload = {};
        ['handover_date','outgoing_shift','outgoing_person','incoming_shift','incoming_person','it_store_checked','pedestals_checked','inventory_updated','open_tickets_reviewed','missing_items','damaged_items','pending_actions','key_notes'].forEach(f => { payload[f] = document.getElementById(`h-${f}`).value; });
        const res = await api(id ? `/api/handovers/${id}` : '/api/handovers', { method: id ? 'PUT' : 'POST', body: JSON.stringify(payload) });
        closeModal('handover-modal'); toast(res.pending_approval ? 'Handover submitted for approval' : 'Handover saved');
        await Promise.all([loadHandovers(), loadDashboard(), loadAlerts()]);
      } catch (e) { uiAlert(e.message); }
    }

    async function deleteHandover(id) {
      if (!(await uiConfirm('Delete this handover entry?', { title: 'Delete Handover', okText: 'Delete' }))) return;
      try { await api(`/api/handovers/${id}`, { method: 'DELETE' }); toast('Handover deleted'); await Promise.all([loadHandovers(), loadDashboard()]); }
      catch (e) { uiAlert(e.message); }
    }

    let approvalTab = 'Pending';
    function setApprovalTab(tab) {
      approvalTab = tab;
      document.getElementById('app-tab-pending').className = `btn btn-sm ${tab === 'Pending' ? 'btn-primary' : 'btn-outline'}`;
      document.getElementById('app-tab-reviewed').className = `btn btn-sm ${tab === 'Reviewed' ? 'btn-primary' : 'btn-outline'}`;
      renderApprovals();
    }

    async function loadApprovals() {
      state.approvals = await api('/api/approvals');
      renderApprovals();
    }

    function renderApprovals() {
      const pendingList = state.approvals.filter(a => a.status === 'Pending');
      const reviewedList = state.approvals.filter(a => a.status !== 'Pending');
      document.getElementById('app-cnt-pending').textContent = pendingList.length;
      document.getElementById('app-cnt-reviewed').textContent = reviewedList.length;
      const b = document.getElementById('nav-approval-count');
      b.textContent = pendingList.length; b.classList.toggle('hidden', pendingList.length === 0);

      const rows = approvalTab === 'Pending' ? pendingList : reviewedList;
      const canApp = hasPerm('approvals', 'approve');
      document.getElementById('approvals-tbody').innerHTML = rows.map(a => {
        const idx = state.approvals.indexOf(a);
        return `
        <tr>
          <td>#${a.id}</td><td><strong>${a.requested_by}</strong></td><td>${a.requested_at}</td><td>${a.section}</td>
          <td>${statusBadge(a.action)}</td><td>${a.summary}</td><td>${statusBadge(a.status)}</td>
          <td style="white-space:nowrap;">
            <button class="btn btn-outline btn-sm" onclick="inspectApproval(${idx})">Inspect</button>
            ${a.status === 'Pending' && canApp ? `<button class="btn btn-success btn-sm" onclick="decideApproval(${a.id}, 'Approved')">Approve</button> <button class="btn btn-danger btn-sm" onclick="decideApproval(${a.id}, 'Rejected')">Reject</button>` : (a.reviewed_by ? `<span style="font-size:11px;color:var(--muted)">by ${a.reviewed_by} (${a.reviewed_at || ''})</span>` : '')}
          </td>
        </tr>`;
      }).join('') || `<tr><td colspan="8" style="text-align:center;color:var(--muted)">No ${approvalTab.toLowerCase()} requests</td></tr>`;
    }

    function inspectApproval(idx) {
      const a = state.approvals[idx];
      renderDiffModal(a.requested_by, a.requested_at, a.action, a.before_json ? JSON.parse(a.before_json) : {}, a.payload_json ? JSON.parse(a.payload_json) : {});
    }

    async function decideApproval(id, decision) {
      let note = '';
      if (decision === 'Rejected') {
        const res = await uiPrompt('Enter a rejection reason (optional):', { title: 'Reject Request', placeholder: 'Reason for rejection...', okText: 'Reject', tone: 'warn' });
        if (res === null) return;
        note = res;
      }
      try {
        await api(`/api/approvals/${id}/decide`, { method: 'POST', body: JSON.stringify({ decision, note }) });
        toast(`Request ${decision}`);
        await Promise.all([loadApprovals(), loadAlerts(), loadDashboard(), loadAssets(), loadStorage(), loadHandovers()]);
      } catch (e) { uiAlert(e.message); }
    }

    async function loadHistory() {
      const q = encodeURIComponent(document.getElementById('hist-q')?.value || '');
      const sec = encodeURIComponent(document.getElementById('hist-section')?.value || '');
      const act = encodeURIComponent(document.getElementById('hist-action')?.value || '');
      const lim = encodeURIComponent(document.getElementById('hist-limit')?.value || '10');
      const d = await api(`/api/history?q=${q}&section=${sec}&action=${act}&limit=${lim}`);
      state.historyLogs = d.logs;

      document.getElementById('sessions-tbody').innerHTML = d.sessions.map(s => {
        const mins = Math.floor((s.duration_seconds || 0) / 60), secs = (s.duration_seconds || 0) % 60;
        return `<tr><td><strong>${s.staff_name}</strong></td><td>${statusBadge(s.role)}</td><td>${!s.logout_time ? '<span class="badge b-green">Active</span>' : '<span class="badge b-gray">Signed Out</span>'}</td><td>${s.device_info || ''} · <code>${s.ip_address || ''}</code></td><td>${s.login_time}</td><td>${mins}m ${secs}s</td><td><strong>${s.actions_count || 0}</strong></td></tr>`;
      }).join('');

      document.getElementById('history-tbody').innerHTML = d.logs.map((l, idx) => `
        <tr><td>${l.timestamp}</td><td><strong>${l.staff_name}</strong></td><td>${l.section}</td><td>${l.record_id || ''}</td><td>${statusBadge(l.action)}</td><td>${l.summary}</td><td>${(l.before_json || l.after_json) ? `<button class="btn btn-outline btn-sm" onclick="openDiff(${idx})">Inspect</button>` : '—'}</td></tr>
      `).join('');
    }

    function openDiff(idx) {
      const l = state.historyLogs[idx];
      renderDiffModal(l.staff_name, l.timestamp, `${l.section} · ${l.action}`, l.before_json ? JSON.parse(l.before_json) : {}, l.after_json ? JSON.parse(l.after_json) : {}, l.summary);
    }

    function renderDiffModal(actor, ts, action, b, a, summary = '') {
      const keys = Array.from(new Set([...Object.keys(b), ...Object.keys(a)])).filter(k => k !== 'updated_at');
      const changedRows = [];
      const unchangedRows = [];
      keys.forEach(k => {
        const bv = typeof b[k] === 'object' ? JSON.stringify(b[k]) : (b[k] ?? '—');
        const av = typeof a[k] === 'object' ? JSON.stringify(a[k]) : (a[k] ?? '—');
        if (String(bv) !== String(av)) changedRows.push({ k, bv, av });
        else unchangedRows.push({ k, bv, av });
      });

      document.getElementById('diff-body').innerHTML = `
        <div style="background:#F8FAFC; border:1px solid var(--border); border-radius:10px; padding:12px; margin-bottom:14px; font-size:12.5px;">
          <div><strong>Actor:</strong> ${actor} &nbsp;|&nbsp; <strong>Time:</strong> ${ts} &nbsp;|&nbsp; <strong>Action:</strong> ${action}</div>
          ${summary ? `<div style="margin-top:4px; color:var(--muted);"><strong>Summary:</strong> ${summary}</div>` : ''}
        </div>
        ${changedRows.length ? `
          <div style="font-size:12px; font-weight:700; color:var(--navy-dark); margin-bottom:6px;">Changed Fields (${changedRows.length})</div>
          <div class="table-wrap" style="margin-bottom:14px;"><table><thead><tr><th>Field</th><th>Previous Value</th><th>New Value</th></tr></thead><tbody>
            ${changedRows.map(r => `<tr style="background:#FFFBEB;"><td><strong>${r.k}</strong></td><td style="color:#B91C1C; text-decoration:line-through;">${r.bv}</td><td style="color:#047857; font-weight:700;">${r.av}</td></tr>`).join('')}
          </tbody></table></div>
        ` : '<div style="font-size:12.5px; color:var(--muted); margin-bottom:12px;">No field-level diff recorded (snapshot below).</div>'}
        ${unchangedRows.length ? `
          <div style="font-size:12px; font-weight:700; color:var(--muted); margin-bottom:6px;">Record Context (${unchangedRows.length} unchanged fields)</div>
          <div class="table-wrap"><table><thead><tr><th>Field</th><th>Value</th></tr></thead><tbody>
            ${unchangedRows.map(r => `<tr><td>${r.k}</td><td>${r.bv}</td></tr>`).join('')}
          </tbody></table></div>
        ` : ''}`;
      openModal('diff-modal');
    }

    function toggleCustomAuditInput() {
      const isCust = document.getElementById('set-audit-preset').value === 'custom';
      document.getElementById('set-audit-days-wrap').classList.toggle('hidden', !isCust);
      document.getElementById('set-audit-date-wrap').classList.toggle('hidden', !isCust);
    }

    function syncCustomDateToDays() {
      const val = document.getElementById('set-audit-date').value;
      if (!val) return;
      const diff = Math.max(1, Math.ceil((new Date(val) - new Date(new Date().toISOString().slice(0, 10))) / 86400000));
      document.getElementById('set-audit-days').value = diff;
    }

    async function loadAuditSettings() {
      try {
        const d = await api('/api/settings/audit');
        const preset = document.getElementById('set-audit-preset');
        const days = String(d.audit_interval_days || 1);
        if (['1','7','30','90','180','365'].includes(days)) {
          preset.value = days;
        } else {
          preset.value = 'custom';
          document.getElementById('set-audit-days').value = days;
        }
        toggleCustomAuditInput();
      } catch (_) {}
    }

    async function saveAuditSettings() {
      const preset = document.getElementById('set-audit-preset');
      const isCust = preset.value === 'custom';
      const days = isCust ? Number(document.getElementById('set-audit-days').value || 1) : Number(preset.value);
      const label = isCust ? `Custom (${days} Days)` : preset.options[preset.selectedIndex].text;
      try {
        await api('/api/settings/audit', { method: 'POST', body: JSON.stringify({ audit_interval_days: days, audit_interval_label: label }) });
        toast(`Audit interval set to ${label}`);
        await Promise.all([loadAudit(), loadAssets(), loadDashboard(), loadAlerts()]);
      } catch (e) { uiAlert(e.message); }
    }

    async function loadAllotmentTemplateInfo() {
      try {
        const d = await api('/api/settings/allotment-template');
        const nameEl = document.getElementById('tpl-status-name');
        const metaEl = document.getElementById('tpl-status-meta');
        const remBtn = document.getElementById('tpl-remove-btn');
        if (nameEl) nameEl.textContent = d.has_template ? `Active Template: ${d.filename}` : 'No Word template configured (using fallback PDF)';
        if (metaEl) metaEl.textContent = d.is_custom ? `Custom uploaded template${d.updated_at ? ' • Updated: ' + d.updated_at : ''}` : 'Built-in Word template';
        if (remBtn) remBtn.classList.toggle('hidden', !d.is_custom);
      } catch (_) {}
    }

    async function uploadAllotmentTemplate() {
      const fi = document.getElementById('tpl-file-input');
      if (!fi || !fi.files.length) return uiAlert('Select a .docx Word template file first.', { title: 'No File Selected', tone: 'warn' });
      const fd = new FormData();
      fd.append('file', fi.files[0]);
      try {
        const d = await api('/api/settings/allotment-template', { method: 'POST', body: fd });
        fi.value = '';
        toast(`Template updated: ${d.filename}`);
        await loadAllotmentTemplateInfo();
      } catch (e) { uiAlert(e.message); }
    }

    async function removeAllotmentTemplate() {
      if (!(await uiConfirm('Remove the custom Word template and revert to the default template?', { title: 'Remove Template', okText: 'Remove' }))) return;
      try {
        await api('/api/settings/allotment-template', { method: 'DELETE' });
        toast('Custom template removed');
        await loadAllotmentTemplateInfo();
      } catch (e) { uiAlert(e.message); }
    }

    function renderAssetIdSettings() {
      const cfg = state.assetIdConfig || {};
      const setVal = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
      setVal('set-aid-prefix', cfg.prefix || 'AST');
      setVal('set-aid-acc-prefix', cfg.accessory_prefix || 'ACC');
      setVal('set-aid-sep', cfg.separator !== undefined ? cfg.separator : '-');
      setVal('set-aid-digits', String(cfg.digits || 3));
      const incSite = document.getElementById('set-aid-inc-site');
      if (incSite) incSite.checked = cfg.include_site !== false;
      const incCat = document.getElementById('set-aid-inc-cat');
      if (incCat) incCat.checked = cfg.include_category !== false;

      const sites = getAllKnownSites();
      const sGrid = document.getElementById('set-site-codes-grid');
      if (sGrid) {
        const sCodes = cfg.site_codes || {};
        sGrid.innerHTML = sites.map(s => {
          const def = sCodes[s] || s.replace(/[^A-Za-z0-9]/g, '').slice(0, 3).toUpperCase();
          return `<span style="font-size:12px;font-weight:600;">${s}</span><input class="aid-site-code" data-site="${s.replace(/"/g, '&quot;')}" value="${def}" maxlength="8" oninput="updateAssetIdPreview()" style="padding:5px 8px;text-transform:uppercase;" />`;
        }).join('') || '<span style="font-size:12px;color:var(--muted);">No sites configured</span>';
      }

      const allCats = Array.from(new Set([
        ...(state.lists['Category'] || []).map(x => x.value),
        ...(state.lists['Accessory Category'] || []).map(x => x.value),
      ]));
      const cGrid = document.getElementById('set-cat-codes-grid');
      if (cGrid) {
        const cCodes = cfg.category_codes || {};
        cGrid.innerHTML = allCats.map(c => {
          const def = cCodes[c] || c.replace(/[^A-Za-z0-9]/g, '').slice(0, 3).toUpperCase();
          return `<span style="font-size:12px;font-weight:600;">${c}</span><input class="aid-cat-code" data-cat="${c.replace(/"/g, '&quot;')}" value="${def}" maxlength="8" oninput="updateAssetIdPreview()" style="padding:5px 8px;text-transform:uppercase;" />`;
        }).join('');
      }
      updateAssetIdPreview();
    }

    function readAssetIdConfigForm() {
      const site_codes = {};
      document.querySelectorAll('.aid-site-code').forEach(el => {
        if (el.dataset.site) site_codes[el.dataset.site] = (el.value || '').trim().toUpperCase();
      });
      const category_codes = {};
      document.querySelectorAll('.aid-cat-code').forEach(el => {
        if (el.dataset.cat) category_codes[el.dataset.cat] = (el.value || '').trim().toUpperCase();
      });
      return {
        prefix: (document.getElementById('set-aid-prefix')?.value || 'AST').trim().toUpperCase(),
        accessory_prefix: (document.getElementById('set-aid-acc-prefix')?.value || 'ACC').trim().toUpperCase(),
        separator: document.getElementById('set-aid-sep')?.value ?? '-',
        digits: Number(document.getElementById('set-aid-digits')?.value || 3),
        include_site: !!document.getElementById('set-aid-inc-site')?.checked,
        include_category: !!document.getElementById('set-aid-inc-cat')?.checked,
        site_codes,
        category_codes,
      };
    }

    function updateAssetIdPreview() {
      const cfg = readAssetIdConfigForm();
      const firstSite = Object.keys(cfg.site_codes)[0] || 'Bidadi - Plant';
      const firstCat = Object.keys(cfg.category_codes)[0] || 'Laptop';
      const sCode = cfg.site_codes[firstSite] || 'BD';
      const cCode = cfg.category_codes[firstCat] || 'LPT';
      const parts = [cfg.prefix || 'AST'];
      if (cfg.include_site) parts.push(sCode);
      if (cfg.include_category) parts.push(cCode);
      const preview = `${parts.join(cfg.separator)}${cfg.separator}${'1'.padStart(cfg.digits, '0')}`;
      const el = document.getElementById('set-aid-preview');
      if (el) el.textContent = preview;
    }

    async function saveAssetIdConfig() {
      try {
        const cfg = readAssetIdConfigForm();
        const res = await api('/api/settings/asset-id-config', { method: 'POST', body: JSON.stringify(cfg) });
        state.assetIdConfig = res.config || cfg;
        toast('Asset ID generation rules saved');
      } catch (e) { uiAlert(e.message); }
    }

    function renderSiteMappingsSettings() {
      const sel = document.getElementById('set-map-site');
      if (!sel) return;
      const prev = sel.value;
      const sites = getAllKnownSites();
      sel.innerHTML = sites.map(s => `<option value="${s}">${s}</option>`).join('');
      if (prev && sites.includes(prev)) sel.value = prev;
      loadSiteMappingFields();
    }

    function loadSiteMappingFields() {
      const site = document.getElementById('set-map-site')?.value || '';
      const entry = (state.siteMappings || {})[site] || {};
      const locsEl = document.getElementById('set-map-locations');
      const locksEl = document.getElementById('set-map-lockers');
      if (locsEl) locsEl.value = (entry.locations || []).join(', ');
      if (locksEl) locksEl.value = (entry.lockers || []).join(', ');
    }

    async function saveSiteMapping() {
      const site = document.getElementById('set-map-site')?.value || '';
      if (!site) return uiAlert('Select a site first.', { title: 'Site Required', tone: 'warn' });
      const splitCsv = (v) => String(v || '').split(',').map(x => x.trim()).filter(Boolean);
      const next = { ...(state.siteMappings || {}) };
      next[site] = {
        locations: splitCsv(document.getElementById('set-map-locations')?.value),
        lockers: splitCsv(document.getElementById('set-map-lockers')?.value),
      };
      try {
        const res = await api('/api/settings/site-mappings', { method: 'POST', body: JSON.stringify(next) });
        state.siteMappings = res.mappings || next;
        await loadLists();
        toast(`Saved locations & lockers for ${site}`);
      } catch (e) { uiAlert(e.message); }
    }

    function renderListsSettings() {
      loadAuditSettings();
      loadAllotmentTemplateInfo();
      const sel = document.getElementById('new-list-name');
      if (sel) {
        const prev = sel.value;
        const stdLists = ['Accessory Category', 'Assign Type', 'Category', 'Condition', 'Disposal Method', 'Item Description', 'Location', 'Scrap Reason', 'Site', 'Staff', 'Status', 'Storage ID', 'Storage Location'];
        const names = Array.from(new Set([...stdLists, ...Object.keys(state.lists || {})])).sort();
        sel.innerHTML = names.map(n => `<option value="${n}">${n}</option>`).join('');
        if (prev && names.includes(prev)) sel.value = prev;
      }
      document.getElementById('lists-grid').innerHTML = Object.entries(state.lists).map(([k, items]) => `
        <div class="card"><div class="card-header"><span class="card-title">${k === 'Category' ? 'IT Asset Category' : k}</span><span class="card-sub">${items.length}</span></div><div>${items.map(i => `<span class="chip">${i.value} <button onclick="deleteListItem(${i.id})">×</button></span>`).join('')}</div></div>
      `).join('');
    }

    async function addListItem() {
      try { await api('/api/lists', { method: 'POST', body: JSON.stringify({ list_name: document.getElementById('new-list-name').value, value: document.getElementById('new-list-value').value }) }); document.getElementById('new-list-value').value = ''; await loadLists(); renderListsSettings(); toast('Option added'); }
      catch (e) { uiAlert(e.message); }
    }

    async function deleteListItem(id) {
      try { await api(`/api/lists/${id}`, { method: 'DELETE' }); await loadLists(); renderListsSettings(); toast('Option removed'); }
      catch (e) { uiAlert(e.message); }
    }

    async function loadRbacAndUsers() {
      const [rbac, users] = await Promise.all([api('/api/rbac/roles'), api('/api/users')]);
      state.rbac = rbac;
      const roleOpts = rbac.roles.map(r => `<option value="${r.name}">${r.name}</option>`).join('');
      document.getElementById('rbac-role-select').innerHTML = roleOpts;
      document.getElementById('u-role').innerHTML = roleOpts;
      document.getElementById('up-role').innerHTML = roleOpts;
      renderRbacMatrix();

      state.users = users;
      document.getElementById('users-tbody').innerHTML = users.map(u => `
        <tr>
          <td><strong>${u.username}</strong></td><td>${u.login_id || u.username}</td><td>${u.email || '—'}</td><td>${u.full_name}</td>
          <td><select onchange="updateUserRole(${u.id}, this.value)">${rbac.roles.map(r => `<option value="${r.name}" ${r.name === u.role ? 'selected' : ''}>${r.name}</option>`).join('')}</select></td>
          <td>${u.created_at}</td>
          <td style="white-space:nowrap;">
            <button class="btn btn-outline btn-sm" onclick="openUserProfileModal(${u.id})">Edit Profile</button>
            <button class="btn btn-outline btn-sm" onclick="resetUserPw(${u.id})">Reset Password</button>
            <button class="btn btn-danger btn-sm" onclick="deleteUser(${u.id})">Delete</button>
          </td>
        </tr>`).join('');
    }

    function openUserProfileModal(u) {
      if (typeof u === 'number') u = (state.users || []).find(x => x.id === u) || {};
      document.getElementById('up-id').value = u.id;
      document.getElementById('up-username').value = u.username || '';
      document.getElementById('up-loginid').value = u.login_id || '';
      document.getElementById('up-email').value = u.email || '';
      document.getElementById('up-fullname').value = u.full_name || '';
      document.getElementById('up-role').value = u.role || 'User';
      openModal('user-profile-modal');
    }

    async function saveUserProfile() {
      const uid = document.getElementById('up-id').value;
      try {
        await api(`/api/users/${uid}`, {
          method: 'PUT',
          body: JSON.stringify({
            username: document.getElementById('up-username').value,
            login_id: document.getElementById('up-loginid').value,
            email: document.getElementById('up-email').value,
            full_name: document.getElementById('up-fullname').value,
            role: document.getElementById('up-role').value,
          })
        });
        closeModal('user-profile-modal');
        toast('User profile updated');
        await loadLists();
        loadRbacAndUsers();
      } catch (e) { uiAlert(e.message); }
    }

    function renderRbacMatrix() {
      const rname = document.getElementById('rbac-role-select').value;
      const roleObj = state.rbac.roles.find(r => r.name === rname);
      const perms = roleObj?.permissions || {};
      document.getElementById('rbac-matrix-tbody').innerHTML = state.rbac.pages.map(p => {
        const pm = perms[p.key] || {};
        return `<tr>
          <td><strong>${p.label}</strong></td>
          <td><input type="checkbox" data-page="${p.key}" data-act="read" ${pm.read ? 'checked' : ''}></td>
          <td><input type="checkbox" data-page="${p.key}" data-act="write" ${pm.write ? 'checked' : ''}></td>
          <td><input type="checkbox" data-page="${p.key}" data-act="delete" ${pm.delete ? 'checked' : ''}></td>
          <td><input type="checkbox" data-page="${p.key}" data-act="approve" ${pm.approve ? 'checked' : ''}></td>
        </tr>`;
      }).join('');
    }

    async function createRole() {
      try {
        await api('/api/rbac/roles', { method: 'POST', body: JSON.stringify({ name: document.getElementById('role-new-name').value, description: document.getElementById('role-new-desc').value }) });
        document.getElementById('role-new-name').value = ''; document.getElementById('role-new-desc').value = '';
        toast('Role created'); loadRbacAndUsers();
      } catch (e) { uiAlert(e.message); }
    }

    async function saveRbacPermissions() {
      const rname = document.getElementById('rbac-role-select').value;
      const permissions = {};
      document.querySelectorAll('#rbac-matrix-tbody input[type="checkbox"]').forEach(cb => {
        const pk = cb.dataset.page, act = cb.dataset.act;
        permissions[pk] = permissions[pk] || {};
        permissions[pk][act] = cb.checked;
      });
      try { await api(`/api/rbac/roles/${encodeURIComponent(rname)}/permissions`, { method: 'PUT', body: JSON.stringify({ permissions }) }); toast(`Permissions saved for ${rname}`); loadRbacAndUsers(); }
      catch (e) { uiAlert(e.message); }
    }

    async function createUser() {
      try {
        await api('/api/users', { method: 'POST', body: JSON.stringify({ username: document.getElementById('u-username').value, login_id: document.getElementById('u-loginid').value, email: document.getElementById('u-email').value, full_name: document.getElementById('u-fullname').value, role: document.getElementById('u-role').value, password: document.getElementById('u-password').value }) });
        ['u-username','u-loginid','u-email','u-fullname','u-password'].forEach(id => document.getElementById(id).value = '');
        toast('User created & Staff list updated');
        await loadLists();
        loadRbacAndUsers();
      } catch (e) { uiAlert(e.message); }
    }

    async function updateUserRole(uid, role) {
      try { await api(`/api/users/${uid}/role`, { method: 'PUT', body: JSON.stringify({ role }) }); toast('User role updated'); }
      catch (e) { uiAlert(e.message); }
    }

    function _resetPwToggleVisibility(inputId) {
      const inp = document.getElementById(inputId);
      const tog = inp?.parentElement?.querySelector('.pw-toggle');
      if (inp) { inp.type = 'password'; inp.value = ''; }
      if (tog) {
        tog.classList.remove('is-visible');
        tog.setAttribute('aria-pressed', 'false');
        tog.setAttribute('aria-label', 'Show password');
        tog.title = 'Show password';
      }
    }

    function goResetPwStep(step) {
      const s1 = document.getElementById('rpw-step-1');
      const s2 = document.getElementById('rpw-step-2');
      const p1 = document.getElementById('rpw-pill-1');
      const p2 = document.getElementById('rpw-pill-2');
      const line = document.getElementById('rpw-line-fill');
      clearInlineErr('rpw-err-1');
      clearInlineErr('rpw-err-2');
      if (step === 1) {
        s2.classList.add('hidden');
        s1.classList.remove('hidden');
        p1.className = 'rpw-step-pill active';
        p1.querySelector('.rpw-step-num').textContent = '1';
        p2.className = 'rpw-step-pill';
        if (line) line.style.width = '0%';
        setTimeout(() => document.getElementById('rpw-current')?.focus(), 40);
      } else {
        s1.classList.add('hidden');
        s2.classList.remove('hidden');
        p1.className = 'rpw-step-pill done';
        p1.querySelector('.rpw-step-num').innerHTML = '&#10003;';
        p2.className = 'rpw-step-pill active';
        if (line) line.style.width = '100%';
        setTimeout(() => document.getElementById('rpw-new')?.focus(), 40);
      }
    }

    function resetUserPw(uid, uname) {
      if (!uname) uname = (state.users || []).find(x => x.id === uid)?.username || '';
      document.getElementById('rpw-uid').value = uid;
      document.getElementById('rpw-uname').value = uname;
      document.getElementById('rpw-title').textContent = `Reset Password — ${uname}`;
      const isSelf = state.user && state.user.username === uname;
      document.getElementById('rpw-sub').textContent = isSelf
        ? `Enter your current password for ${uname} first`
        : `Enter current password for ${uname} (or Admin password) to continue`;
      ['rpw-current', 'rpw-new', 'rpw-confirm'].forEach(_resetPwToggleVisibility);
      const hint = document.getElementById('rpw-match-hint');
      if (hint) hint.textContent = '';
      goResetPwStep(1);
      openModal('reset-pw-modal');
    }

    async function verifyResetCurrentPassword() {
      const uid = document.getElementById('rpw-uid').value;
      const curPw = document.getElementById('rpw-current').value || '';
      clearInlineErr('rpw-err-1');
      if (!curPw) {
        showInlineErr('rpw-err-1', 'Please enter the current password', '#reset-pw-modal .modal');
        return;
      }
      try {
        await api(`/api/users/${uid}/verify-current-password`, {
          method: 'POST',
          body: JSON.stringify({ current_password: curPw }),
        });
        goResetPwStep(2);
      } catch (e) {
        showInlineErr('rpw-err-1', e.message, '#reset-pw-modal .modal');
      }
    }

    function updateResetPwMatchHint() {
      const pw = document.getElementById('rpw-new')?.value || '';
      const cf = document.getElementById('rpw-confirm')?.value || '';
      const hint = document.getElementById('rpw-match-hint');
      if (!hint) return;
      if (!pw && !cf) { hint.textContent = ''; return; }
      if (pw.length < 4) {
        hint.style.color = '#B45309';
        hint.textContent = 'Enter at least 4 characters';
      } else if (!cf) {
        hint.style.color = 'var(--muted)';
        hint.textContent = 'Re-enter new password to confirm';
      } else if (pw === cf) {
        hint.style.color = '#047857';
        hint.textContent = 'Passwords match';
      } else {
        hint.style.color = '#B91C1C';
        hint.textContent = 'Passwords do not match';
      }
    }

    async function submitResetUserPassword() {
      const uid = document.getElementById('rpw-uid').value;
      const uname = document.getElementById('rpw-uname').value;
      const curPw = document.getElementById('rpw-current').value || '';
      const newPw = document.getElementById('rpw-new').value || '';
      const confPw = document.getElementById('rpw-confirm').value || '';
      clearInlineErr('rpw-err-2');
      if (newPw.length < 4) {
        showInlineErr('rpw-err-2', 'New password must be at least 4 characters', '#reset-pw-modal .modal');
        return;
      }
      if (newPw !== confPw) {
        showInlineErr('rpw-err-2', 'New password and confirmation do not match', '#reset-pw-modal .modal');
        return;
      }
      try {
        await api(`/api/users/${uid}/reset-password`, {
          method: 'POST',
          body: JSON.stringify({ current_password: curPw, new_password: newPw }),
        });
        closeModal('reset-pw-modal');
        toast(`Password updated for ${uname}`, 'success');
      } catch (e) {
        showInlineErr('rpw-err-2', e.message, '#reset-pw-modal .modal');
      }
    }

    async function deleteUser(uid) {
      if (!(await uiConfirm('Delete this user account? This cannot be undone.', { title: 'Delete User', okText: 'Delete' }))) return;
      try { await api(`/api/users/${uid}`, { method: 'DELETE' }); toast('User deleted'); loadRbacAndUsers(); }
      catch (e) { uiAlert(e.message); }
    }

    init();
