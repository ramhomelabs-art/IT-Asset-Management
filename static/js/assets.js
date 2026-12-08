// ── IT Assets, Standby, Assign & Scrap ─────────────────────────────────────
    function toggleAllAssets(checked) {
      document.querySelectorAll('.asset-chk').forEach(c => { c.checked = checked; });
      updateAssetBulkButtons();
    }

    function updateAssetBulkButtons() {
      const cnt = document.querySelectorAll('.asset-chk:checked').length;
      const bQr = document.getElementById('btn-bulk-qr');
      const bMov = document.getElementById('btn-bulk-movement');
      const bScr = document.getElementById('btn-bulk-scrap');
      const show = cnt >= 2;
      if (bQr) { bQr.classList.toggle('hidden', cnt < 1); bQr.textContent = `Print QR Labels (${cnt})`; }
      if (bMov) { bMov.classList.toggle('hidden', !show); bMov.textContent = `Bulk Movement (${cnt})`; }
      if (bScr) { bScr.classList.toggle('hidden', !show); bScr.textContent = `Bulk Scrap (${cnt})`; }
    }

    async function loadAssets() { state.assets = await api('/api/assets'); renderAssets(); renderStandbyScrap(); }

    function onAssetFilterSiteChange() {
      const siteVal = document.getElementById('asset-filter-site')?.value || '';
      fillSelectValues('asset-filter-locker', getLockersForSite(siteVal), 'All Lockers');
      renderAssets();
    }

    function renderAssets() {
      const q = document.getElementById('asset-search').value.toLowerCase();
      const fSite = document.getElementById('asset-filter-site')?.value || '';
      const fLock = document.getElementById('asset-filter-locker')?.value || '';
      const fs = document.getElementById('asset-filter-status').value;
      const fc = document.getElementById('asset-filter-cat').value;
      const canW = hasPerm('assets', 'write'), canD = hasPerm('assets', 'delete');
      renderSiteLockerExplorer('assets-explorer', assetsNav, state.assets || [], a => a.site || 'Bidadi - Plant', a => a.storage_id, 'selectAssetsNav', 'View All Assets');
      const showTable = !!(q || fSite || fLock || fs || fc || assetsNav.showAll || (assetsNav.site !== null && assetsNav.locker !== null));
      const wrap = document.getElementById('assets-table-wrap');
      if (wrap) wrap.classList.toggle('hidden', !showTable);
      if (!showTable) { updateAssetBulkButtons(); return; }
      const rows = applySort(state.assets.filter(a => {
        if (!q && !fSite && !fLock && !fs && !fc && !assetsNav.showAll) {
          if ((a.site || 'Bidadi - Plant') !== assetsNav.site) return false;
          if (assetsNav.locker !== '__ALL__' && (a.storage_id || 'No Locker') !== assetsNav.locker) return false;
        }
        return (!fSite || (a.site || 'Bidadi - Plant') === fSite)
          && (!fLock || (a.storage_id || '') === fLock)
          && (!fs || a.status === fs)
          && (!fc || a.category === fc)
          && (!q || JSON.stringify(a).toLowerCase().includes(q));
      }), 'assets');
      const selAll = document.getElementById('assets-select-all');
      if (selAll) selAll.checked = false;
      document.getElementById('assets-tbody').innerHTML = rows.map(a => {
        const ownerOk = canEditRow(a.created_by);
        const isAssigned = ['In Use', 'Standby', 'Temporary', 'Replacement'].includes(a.status);
        const isFaulty = ['faulty','damaged','poor'].includes((a.condition || '').toLowerCase()) && a.status !== 'Scrap';
        return `
        <tr>
          <td><input type="checkbox" class="asset-chk" value="${a.id}" onchange="updateAssetBulkButtons()"></td>
          <td><a href="javascript:void(0)" onclick="openTimeline(${a.id})" style="color:var(--brand); font-weight:700; text-decoration:none;">${a.asset_id}</a></td><td>${a.category || ''}</td><td>${a.item_description || ''}</td>
          <td>${a.make || ''}</td><td>${a.model || ''}</td><td>${a.serial_number || ''}</td><td>${a.quantity}</td>
          <td>${a.condition || ''}</td><td>${statusBadge(a.status)}</td><td>${a.location || ''}</td>
          <td>${a.assigned_to || ''}</td><td>${statusBadge(a.verification)}</td><td>${a.created_by || 'admin'}</td>
          <td><div class="actions-cell">
            ${canW && a.status !== 'Scrap' && !isAssigned ? `<button class="btn btn-primary btn-sm" onclick="openAssignById('asset', ${a.id})">Assign</button>` : ''}
            ${canW && isAssigned ? `<button class="btn btn-success btn-sm" onclick="returnToStock(${a.id})">Return</button>` : ''}
            ${a.assigned_to && a.assigned_to !== 'IT Storage' ? `<a class="btn btn-outline btn-sm" target="_blank" href="/allotment-form/${a.id}">Form</a>` : ''}
            ${!isAssigned ? (canW && ownerOk ? `<button class="btn btn-outline btn-sm" onclick="openAssetModal(${a.id})">Edit</button>` : '<span class="locked-pill">Read-Only</span>') : ''}
            ${!isAssigned && canD && ownerOk ? `<button class="btn btn-danger btn-sm" onclick="deleteAsset(${a.id})">Delete</button>` : ''}
          </div></td>
        </tr>`;
      }).join('');
      updateAssetBulkButtons();
    }

    function getSelectedAssetRows() {
      const ids = new Set(Array.from(document.querySelectorAll('.asset-chk:checked')).map(c => Number(c.value)));
      return (state.assets || []).filter(a => ids.has(a.id) && a.status !== 'Scrap');
    }

    function bulkMoveToScrap() {
      const rows = getSelectedAssetRows();
      if (!rows.length) { uiAlert('Select at least one active IT Asset to move to Scrap.', { title: 'No Selection', tone: 'warn' }); return; }
      document.getElementById('sc-type').value = 'bulk-asset';
      document.getElementById('sc-id').value = rows.map(r => r.id).join(',');
      document.getElementById('sc-label').value = `${rows.length} selected IT asset(s): ${rows.slice(0, 3).map(r => r.asset_id).join(', ')}${rows.length > 3 ? '...' : ''}`;
      document.getElementById('sc-qty-wrap').classList.add('hidden');
      document.getElementById('sc-remarks').value = '';
      openModal('scrap-modal');
    }

    function bulkMoveToMovement() {
      const rows = getSelectedAssetRows();
      if (!rows.length) { uiAlert('Select at least one active IT Asset for Asset Movement.', { title: 'No Selection', tone: 'warn' }); return; }
      openMovementModal();
      dcBatch = rows.map(a => ({
        source_type: 'asset', id: a.id, asset_id: a.asset_id,
        item_description: `${a.make_model || ''} ${a.item_description || ''}`.trim(),
        category: a.category, serial_number: a.serial_number || '',
        quantity: a.quantity || 1, cost: a.cost || '', from_location: a.location || '', storage_id: a.storage_id || ''
      }));
      document.getElementById('m-from_loc').value = rows[0].location || '';
      renderDcBatch();
      toast(`Loaded ${rows.length} asset(s) into DC Movement batch`);
    }

    let auditMode = 'assets';

    function renderStandbyScrap() {
      const canW = hasPerm('standby', 'write');
      document.getElementById('standby-tbody').innerHTML = state.assets.filter(a => a.listed_in === 'Standby').map(a => {
        const cls = a.due_days_left !== null && a.due_days_left < 0 ? 'b-red' : (a.due_days_left !== null && a.due_days_left <= 2 ? 'b-amber' : 'b-green');
        return `
        <tr>
          <td><a href="javascript:void(0)" onclick="openTimeline(${a.id})" style="color:var(--brand); font-weight:700; text-decoration:none;">${a.asset_id}</a></td><td>${a.category}</td><td>${a.item_description}</td><td>${a.serial_number || ''}</td>
          <td>${statusBadge(a.status)}</td><td>${a.assigned_to || ''}</td><td>${a.issued_date || ''}</td>
          <td>${a.expected_return || ''}</td><td><span class="badge ${cls}">${a.due_label}</span></td><td>${a.standby_purpose || ''}</td>
          <td style="white-space:nowrap;">
            ${a.assigned_to && a.assigned_to !== 'IT Storage' ? `<a class="btn btn-outline btn-sm" target="_blank" href="/allotment-form/${a.id}">Form</a> ` : ''}
            ${canW ? `<button class="btn btn-outline btn-sm" onclick="extendLoaner(${a.id})">+7d</button> <button class="btn btn-success btn-sm" onclick="returnToStock(${a.id})">Return</button>` : '—'}
          </td>
        </tr>`;
      }).join('') || '<tr><td colspan="11" style="text-align:center;color:var(--muted)">No standby assets</td></tr>';

      renderScrapTable();
    }

    function renderScrapTable() {
      const tb = document.getElementById('scrap-tbody');
      if (!tb) return;
      const canW = hasPerm('scrap', 'write');
      const q = (document.getElementById('scrap-search')?.value || '').trim().toLowerCase();
      const st = document.getElementById('scrap-filter-status')?.value || '';
      const allScrap = (state.assets || []).filter(a => a.listed_in === 'Scrap');
      const rows = allScrap.filter(a => {
        if (st && (a.disposal_status || 'Approved') !== st) return false;
        if (!q) return true;
        return [a.asset_id, a.category, a.item_description, a.serial_number, a.disposal_buyer, a.ewaste_cert_no, a.disposal_invoice_ref]
          .some(v => (v || '').toLowerCase().includes(q));
      });
      const sumEl = document.getElementById('scrap-summary-text');
      if (sumEl) sumEl.textContent = `${rows.length} of ${allScrap.length} scrapped record(s)`;
      tb.innerHTML = rows.map(a => {
        const certInfo = [
          a.disposal_buyer ? `<strong>${a.disposal_buyer}</strong>` : '',
          a.disposal_sale_value ? `Value: ${a.disposal_sale_value}` : '',
          a.ewaste_cert_no ? `Cert: <code>${a.ewaste_cert_no}</code>` : '',
          a.disposal_invoice_ref ? `Ref: ${a.disposal_invoice_ref}` : ''
        ].filter(Boolean).join('<br>');
        const acts = [
          canW ? `<button class="btn btn-primary btn-sm" onclick="openScrapDisposeModal(${a.id})">Dispose / Sold</button>` : '',
          `<a class="btn btn-outline btn-sm" target="_blank" href="/scrap-ewaste-certificate/${a.id}">E-Waste Cert</a>`,
          a.ewaste_cert_file ? `<a class="btn btn-outline btn-sm" target="_blank" href="/api/scrap/${a.id}/ewaste-cert/download">View File</a>` : ''
        ].filter(Boolean).join(' ');
        return `
          <tr>
            <td><a href="javascript:void(0)" onclick="openTimeline(${a.id})" style="color:var(--brand); font-weight:700; text-decoration:none;">${a.asset_id}</a></td>
            <td>${a.category || ''}</td>
            <td>${a.item_description || ''}</td>
            <td>${a.serial_number || ''}</td>
            <td>${a.quantity || 1}</td>
            <td>${a.scrap_date || ''}</td>
            <td>${a.scrap_reason || ''}</td>
            <td>${a.disposal_method || ''}</td>
            <td>${statusBadge(a.disposal_status || 'Approved')}</td>
            <td style="font-size:12px;">${certInfo || '<span style="color:var(--muted);">—</span>'}</td>
            <td><div class="actions-cell">${acts}</div></td>
          </tr>`;
      }).join('') || '<tr><td colspan="11" style="text-align:center;color:var(--muted)">No scrapped assets</td></tr>';
    }

    function openScrapDisposeModal(id) {
      const a = (state.assets || []).find(x => x.id === id);
      if (!a) return;
      document.getElementById('sd-id').value = id;
      document.getElementById('sd-label').value = `${a.asset_id} — ${a.item_description || ''} (SN: ${a.serial_number || 'N/A'})`;
      document.getElementById('sd-method').value = a.disposal_method || 'E-Waste Recycled';
      document.getElementById('sd-status').value = a.disposal_status && a.disposal_status !== 'Approved' ? a.disposal_status : 'Disposed - E-Waste Certified';
      document.getElementById('sd-date').value = a.disposal_date || new Date().toISOString().slice(0, 10);
      document.getElementById('sd-buyer').value = a.disposal_buyer || '';
      document.getElementById('sd-value').value = a.disposal_sale_value || '';
      document.getElementById('sd-invoice').value = a.disposal_invoice_ref || '';
      document.getElementById('sd-norm').value = a.ewaste_norm || 'E-Waste (Management) Rules, 2022 (CPCB Form-6)';
      document.getElementById('sd-auth').value = a.ewaste_recycler_auth || '';
      document.getElementById('sd-cert-no').value = a.ewaste_cert_no || '';
      document.getElementById('sd-weight').value = a.ewaste_weight_kg || '';
      document.getElementById('sd-remarks').value = a.remarks || '';
      const f = document.getElementById('sd-cert-file');
      if (f) f.value = '';
      openModal('scrap-dispose-modal');
    }

    async function submitScrapDisposal() {
      const id = document.getElementById('sd-id').value;
      const certNoInput = document.getElementById('sd-cert-no').value.trim();
      const autoCert = certNoInput || `EW-${id}-${new Date().toISOString().slice(0, 10).replace(/-/g, '')}`;
      try {
        await api(`/api/scrap/${id}/dispose`, {
          method: 'POST',
          body: JSON.stringify({
            disposal_method: document.getElementById('sd-method').value,
            disposal_status: document.getElementById('sd-status').value,
            disposal_date: document.getElementById('sd-date').value,
            disposal_buyer: document.getElementById('sd-buyer').value.trim(),
            disposal_sale_value: document.getElementById('sd-value').value.trim(),
            disposal_invoice_ref: document.getElementById('sd-invoice').value.trim(),
            ewaste_norm: document.getElementById('sd-norm').value,
            ewaste_recycler_auth: document.getElementById('sd-auth').value.trim(),
            ewaste_cert_no: autoCert,
            ewaste_weight_kg: document.getElementById('sd-weight').value.trim(),
            remarks: document.getElementById('sd-remarks').value.trim(),
          })
        });
        const f = document.getElementById('sd-cert-file')?.files?.[0];
        if (f) {
          const fd = new FormData();
          fd.append('file', f);
          const res = await fetch(`/api/scrap/${id}/ewaste-cert`, { method: 'POST', body: fd });
          if (!res.ok) throw new Error((await res.json()).error || 'Certificate upload failed');
        }
        closeModal('scrap-dispose-modal');
        toast('Scrap disposal & E-Waste certificate saved');
        await Promise.all([loadAssets(), loadDashboard()]);
      } catch (e) { alert(e.message); }
    }

    function getLoanerPool() {
      const src = document.getElementById('l-source').value;
      if (src === 'storage') return (state.storage || []).filter(s => (s.available_stock || 0) > 0);
      return (state.assets || []).filter(a => a.status === 'In Stock');
    }

    function populateLoanerSites() {
      const pool = getLoanerPool();
      const sites = [...new Set(pool.map(x => x.site || 'Bidadi - Plant'))];
      document.getElementById('l-site').innerHTML = '<option value="__ALL__">All Sites</option>' + sites.map(s => `<option value="${s}">${s}</option>`).join('');
      populateLoanerLockers();
    }

    function populateLoanerLockers() {
      const siteVal = document.getElementById('l-site').value;
      const pool = getLoanerPool().filter(x => siteVal === '__ALL__' || (x.site || 'Bidadi - Plant') === siteVal);
      const lockers = [...new Set(pool.map(x => x.storage_id || 'No Locker'))];
      document.getElementById('l-locker').innerHTML = '<option value="__ALL__">All Lockers</option>' + lockers.map(l => `<option value="${l}">${l}</option>`).join('');
      populateLoanerItems();
    }

    function populateLoanerItems() {
      const src = document.getElementById('l-source').value;
      const siteVal = document.getElementById('l-site').value;
      const lockVal = document.getElementById('l-locker').value;
      const sel = document.getElementById('l-asset-id');
      const qtyWrap = document.getElementById('l-qty-wrap');
      const lbl = document.getElementById('l-item-label');
      const pool = getLoanerPool().filter(x =>
        (siteVal === '__ALL__' || (x.site || 'Bidadi - Plant') === siteVal) &&
        (lockVal === '__ALL__' || (x.storage_id || 'No Locker') === lockVal)
      );
      if (src === 'storage') {
        lbl.textContent = 'Available Accessory';
        qtyWrap.classList.remove('hidden');
        sel.innerHTML = pool.map(s => `<option value="${s.id}" data-avail="${s.available_stock}">${s.storage_id} - ${s.item_description || s.category} (Avail: ${s.available_stock})</option>`).join('') || '<option value="">No available accessories</option>';
        document.getElementById('l-qty').value = 1;
      } else {
        lbl.textContent = 'Available IT Asset';
        qtyWrap.classList.add('hidden');
        sel.innerHTML = pool.map(a => `<option value="${a.id}">${a.asset_id} - ${a.make_model || ''} ${a.item_description || ''} (${a.serial_number || 'No SN'})</option>`).join('') || '<option value="">No In-Stock assets</option>';
      }
      onLoanerItemChange();
    }

    async function onLoanerItemChange() {
      const src = document.getElementById('l-source').value;
      const id = document.getElementById('l-asset-id').value;
      const unitWrap = document.getElementById('l-unit-wrap');
      const unitSel = document.getElementById('l-unit-id');
      if (src !== 'storage' || !id) { unitWrap.classList.add('hidden'); unitSel.innerHTML = ''; return; }
      try {
        const d = await api(`/api/storage/${id}/units`);
        const availUnits = (d.units || []).filter(u => u.status === 'Available');
        if (availUnits.length) {
          unitWrap.classList.remove('hidden');
          unitSel.innerHTML = '<option value="">Any / Bulk Quantity</option>' + availUnits.map((u, idx) => `<option value="${u.id}">Unit #${idx + 1} — SN: ${u.serial_number || 'N/A'} | ${u.make_model || d.item.item_description} (${u.condition})</option>`).join('');
        } else {
          unitWrap.classList.add('hidden');
          unitSel.innerHTML = '';
        }
      } catch (_) { unitWrap.classList.add('hidden'); }
    }

    function openLoanerModal() {
      document.getElementById('l-source').value = 'asset';
      populateLoanerSites();
      document.getElementById('l-expected_return').value = new Date(Date.now() + 7 * 86400000).toISOString().slice(0, 10);
      openModal('loaner-modal');
    }

    async function submitLoaner() {
      const src = document.getElementById('l-source').value;
      const id = document.getElementById('l-asset-id').value; if (!id) return;
      const unitId = document.getElementById('l-unit-id').value;
      const payload = {
        status: document.getElementById('l-status').value,
        assigned_to: document.getElementById('l-assigned_to').value,
        expected_return: document.getElementById('l-expected_return').value,
        standby_purpose: document.getElementById('l-purpose').value,
      };
      try {
        let res;
        if (src === 'storage' && unitId) {
          payload.remarks = payload.standby_purpose;
          res = await api(`/api/storage/${id}/units/${unitId}/assign`, { method: 'POST', body: JSON.stringify(payload) });
        } else if (src === 'storage') {
          payload.quantity = Number(document.getElementById('l-qty').value || 1);
          payload.remarks = payload.standby_purpose;
          res = await api(`/api/storage/${id}/assign`, { method: 'POST', body: JSON.stringify(payload) });
        } else {
          res = await api(`/api/assets/${id}/issue-loaner`, { method: 'POST', body: JSON.stringify(payload) });
        }
        closeModal('loaner-modal'); toast(res.pending_approval ? 'Submitted for Admin approval' : 'Standby item issued');
        await Promise.all([loadAssets(), loadStorage(), loadDashboard(), loadAlerts()]);
      } catch (e) { uiAlert(e.message); }
    }

    async function extendLoaner(id) {
      try { const res = await api(`/api/assets/${id}/extend-loaner`, { method: 'POST' }); toast(res.pending_approval ? 'Extension submitted for approval' : 'Return extended by 7 days'); await Promise.all([loadAssets(), loadDashboard(), loadAlerts()]); }
      catch (e) { uiAlert(e.message); }
    }

    async function returnToStock(id) {
      if (!(await uiConfirm('Return this asset to In Stock?', { title: 'Return to Stock', okText: 'Return', tone: 'info' }))) return;
      try { const res = await api(`/api/assets/${id}/return-stock`, { method: 'POST' }); toast(res.pending_approval ? 'Return submitted for approval' : 'Returned to stock'); await Promise.all([loadAssets(), loadStorage(), loadDashboard(), loadAlerts()]); }
      catch (e) { uiAlert(e.message); }
    }

    function syncAssetUnitRows() {
      const id = document.getElementById('a-id').value;
      const qty = Math.max(1, Math.min(100, Number(document.getElementById('a-quantity').value || 1)));
      const wrap = document.getElementById('a-units-wrap');
      if (id || qty <= 1) { wrap.classList.add('hidden'); return; }
      wrap.classList.remove('hidden');
      document.getElementById('a-units-title').textContent = `Bulk Asset Entries (${qty} individual assets will be created)`;
      const baseId = (document.getElementById('a-asset_id').value || 'AST-001').trim();
      const m = baseId.match(/^(.*?)(\d+)$/);
      const defMake = document.getElementById('a-make').value || '';
      const defModel = document.getElementById('a-model').value || '';
      const defCond = document.getElementById('a-condition').value || 'New';
      const conds = (state.lists['Condition'] || [{ value: 'New' }, { value: 'Good' }, { value: 'Fair' }, { value: 'Faulty' }]).map(x => x.value);
      const existing = Array.from(document.querySelectorAll('#a-units-tbody tr')).map(tr => ({
        asset_id: tr.querySelector('.au-aid').value,
        make: tr.querySelector('.au-make').value,
        model: tr.querySelector('.au-model').value,
        serial_number: tr.querySelector('.au-sn').value,
        condition: tr.querySelector('.au-cond').value,
      }));
      const rows = [];
      for (let i = 0; i < qty; i++) {
        const nextAid = m ? `${m[1]}${String(Number(m[2]) + i).padStart(m[2].length, '0')}` : `${baseId}-${i + 1}`;
        const u = existing[i] || { asset_id: nextAid, make: defMake, model: defModel, serial_number: '', condition: defCond };
        rows.push(`
          <tr>
            <td>${i + 1}</td>
            <td><input class="au-aid" value="${u.asset_id}" style="width:130px;" /></td>
            <td><input class="au-make" value="${u.make || defMake}" placeholder="Make" style="width:110px;" /></td>
            <td><input class="au-model" value="${u.model || defModel}" placeholder="Model" style="width:130px;" /></td>
            <td><input class="au-sn" value="${u.serial_number || ''}" placeholder="Serial No. #${i + 1}" style="width:140px;" /></td>
            <td><select class="au-cond">${conds.map(c => `<option value="${c}" ${c === (u.condition || defCond) ? 'selected' : ''}>${c}</option>`).join('')}</select></td>
          </tr>`);
      }
      document.getElementById('a-units-tbody').innerHTML = rows.join('');
    }

    function applyDefaultsToAssetUnits() {
      const defMake = document.getElementById('a-make').value || '';
      const defModel = document.getElementById('a-model').value || '';
      const defCond = document.getElementById('a-condition').value || 'New';
      document.querySelectorAll('#a-units-tbody tr').forEach(tr => {
        if (defMake) tr.querySelector('.au-make').value = defMake;
        if (defModel) tr.querySelector('.au-model').value = defModel;
        if (defCond) tr.querySelector('.au-cond').value = defCond;
      });
    }

    function regenerateAssetId() {
      const id = document.getElementById('a-id').value;
      const aidEl = document.getElementById('a-asset_id');
      if (id || !aidEl || aidEl.dataset.manual === '1') return;
      const site = document.getElementById('a-site')?.value || '';
      const cat = document.getElementById('a-category')?.value || '';
      aidEl.value = generateNextAssetId({ isAccessory: false, site, category: cat });
      document.querySelectorAll('#a-units-tbody tr').forEach((tr, idx) => {
        const m = aidEl.value.match(/^(.*?)(\d+)$/);
        const nextAid = m ? `${m[1]}${String(Number(m[2]) + idx).padStart(m[2].length, '0')}` : `${aidEl.value}-${idx + 1}`;
        const inp = tr.querySelector('.au-aid');
        if (inp) inp.value = nextAid;
      });
    }

    function onAssetSiteChange(preserveLoc = null, preserveLock = null) {
      const siteVal = document.getElementById('a-site')?.value || '';
      fillSelectValues('a-location', getLocationsForSite(siteVal, false));
      fillSelectValues('a-storage_id', getLockersForSite(siteVal));
      if (preserveLoc) document.getElementById('a-location').value = preserveLoc;
      if (preserveLock) document.getElementById('a-storage_id').value = preserveLock;
      regenerateAssetId();
    }

    function syncAssetDescriptionOptions(preserveVal = null) {
      const cat = document.getElementById('a-category')?.value || '';
      const opts = getDescriptionsForAssetCategory(cat);
      const dl = document.getElementById('a-item_desc_list');
      if (dl) dl.innerHTML = opts.map(v => `<option value="${String(v).replace(/"/g, '&quot;')}"></option>`).join('');
      const inp = document.getElementById('a-item_description');
      if (!inp) return;
      if (preserveVal !== null && preserveVal !== undefined) {
        inp.value = preserveVal;
        inp.dataset.manual = preserveVal ? '1' : '';
      } else if (inp.dataset.manual !== '1') {
        inp.value = opts[0] || cat || '';
      }
    }

    function onAssetCategoryChange() {
      regenerateAssetId();
      syncAssetDescriptionOptions();
    }

    function openAssignById(type, id) {
      if (type === 'storage') {
        const s = (state.storage || []).find(x => x.id === id);
        if (!s) return;
        const isFaulty = ['faulty','damaged','poor'].includes((s.condition || '').toLowerCase());
        return openAssignModal('storage', s.id, `${s.storage_id} - ${s.item_description || ''}`, s.available_stock || s.quantity || 1, isFaulty);
      }
      const a = (state.assets || []).find(x => x.id === id);
      if (!a) return;
      const isFaulty = ['faulty','damaged','poor'].includes((a.condition || '').toLowerCase()) && a.status !== 'Scrap';
      return openAssignModal('asset', a.id, `${a.asset_id} - ${a.item_description || ''}`, a.quantity || 1, isFaulty);
    }

    function openAssetModal(a = null) {
      if (typeof a === 'number') a = (state.assets || []).find(x => x.id === a) || null;
      document.getElementById('asset-modal-title').textContent = a ? `Edit ${a.asset_id}` : 'Add IT Asset';
      document.getElementById('a-id').value = a?.id || '';
      const aidEl = document.getElementById('a-asset_id');
      if (aidEl) aidEl.dataset.manual = a ? '1' : '';
      const descEl = document.getElementById('a-item_description');
      if (descEl) descEl.dataset.manual = a ? '1' : '';
      const todayStr = new Date().toISOString().slice(0, 10);
      ['asset_id','category','item_description','make','model','serial_number','quantity','condition','status','site','location','storage_id','assigned_to','ticket_ref','cost','purchase_date','warranty_end','amc_vendor','last_verified','verified_by','expected_return','remarks'].forEach(f => {
        const el = document.getElementById(`a-${f}`);
        if (!el) return;
        if (a) el.value = a[f] ?? '';
        else if (el.tagName === 'SELECT') el.selectedIndex = 0;
        else if (f === 'quantity') el.value = 1;
        else if (f === 'assigned_to') el.value = 'IT Storage';
        else if (f === 'last_verified') el.value = todayStr;
        else el.value = '';
      });
      onAssetSiteChange(a?.location || null, a?.storage_id || null);
      syncAssetDescriptionOptions(a ? (a.item_description ?? '') : null);
      if (!a) regenerateAssetId();
      document.getElementById('a-verified_by').value = state.user?.staff_name || '';
      document.getElementById('a-units-tbody').innerHTML = '';
      syncAssetUnitRows();
      openModal('asset-modal');
    }

    async function saveAsset() {
      try {
        const id = document.getElementById('a-id').value;
        const payload = {};
        ['asset_id','category','item_description','make','model','serial_number','quantity','condition','status','site','location','storage_id','assigned_to','ticket_ref','cost','purchase_date','warranty_end','amc_vendor','last_verified','verified_by','expected_return','remarks'].forEach(f => { payload[f] = document.getElementById(`a-${f}`).value; });
        payload.make_model = `${payload.make || ''} ${payload.model || ''}`.trim();
        if (!id && Number(payload.quantity) > 1) {
          payload.units = Array.from(document.querySelectorAll('#a-units-tbody tr')).map(tr => {
            const mk = tr.querySelector('.au-make').value.trim();
            const md = tr.querySelector('.au-model').value.trim();
            return {
              asset_id: tr.querySelector('.au-aid').value,
              make: mk,
              model: md,
              make_model: `${mk} ${md}`.trim(),
              serial_number: tr.querySelector('.au-sn').value,
              condition: tr.querySelector('.au-cond').value,
            };
          });
        }
        const res = await api(id ? `/api/assets/${id}` : '/api/assets', { method: id ? 'PUT' : 'POST', body: JSON.stringify(payload) });
        closeModal('asset-modal'); toast(res.pending_approval ? 'Change submitted for Admin approval' : 'Asset saved');
        await Promise.all([loadAssets(), loadDashboard(), loadAlerts()]);
      } catch (e) { uiAlert(e.message); }
    }

    async function deleteAsset(id) {
      if (!(await uiConfirm('Delete this asset?', { title: 'Delete Asset', okText: 'Delete' }))) return;
      try { const res = await api(`/api/assets/${id}`, { method: 'DELETE' }); toast(res.pending_approval ? 'Deletion submitted for approval' : 'Asset deleted'); await Promise.all([loadAssets(), loadDashboard(), loadAlerts()]); }
      catch (e) { uiAlert(e.message); }
    }

    async function submitBulkImport() {
      const fi = document.getElementById('bulk-file'); if (!fi.files.length) return;
      const fd = new FormData(); fd.append('file', fi.files[0]);
      try {
        const d = await api('/api/assets/import', { method: 'POST', body: fd });
        closeModal('bulk-modal'); fi.value = ''; toast(`Imported ${d.imported} assets`);
        await Promise.all([loadAssets(), loadDashboard(), loadAlerts()]);
      } catch (e) { uiAlert(e.message); }
    }


    function openAssignModal(type, id, label, maxQty, isFaulty) {
      assignCtx = { type, id, label, maxQty, isFaulty };
      document.getElementById('as-type').value = type;
      document.getElementById('as-id').value = id;
      document.getElementById('as-label').value = label;
      document.getElementById('as-qty-wrap').classList.toggle('hidden', type !== 'storage');
      document.getElementById('as-qty').max = maxQty;
      document.getElementById('as-qty').value = 1;
      document.getElementById('as-scrap-btn').classList.toggle('hidden', !isFaulty);
      document.getElementById('as-status').value = 'In Use';
      document.getElementById('as-ret-wrap').classList.add('hidden');
      document.getElementById('as-assigned_to').value = '';
      document.getElementById('as-department').value = '';
      document.getElementById('as-job_title').value = '';
      document.getElementById('as-manager_name').value = '';
      document.getElementById('as-accessories').value = '';
      document.getElementById('as-ticket').value = '';
      document.getElementById('as-remarks').value = '';
      openModal('assign-modal');
    }

    async function verifyNow(id) {
      try {
        await api(`/api/assets/${id}/verify-now`, { method: 'POST' });
        toast('Asset verified for today');
        await Promise.all([loadAssets(), loadDashboard(), loadAlerts()]);
      } catch (e) { uiAlert(e.message); }
    }

    async function openTimeline(id) {
      try {
        const d = await api(`/api/assets/${id}/timeline`);
        const a = d.asset;
        const canW = hasPerm('assets', 'write');
        const isFaulty = ['faulty','damaged','poor'].includes((a.condition || '').toLowerCase()) && a.status !== 'Scrap';
        document.getElementById('timeline-title').textContent = `Asset Details — ${a.asset_id}`;
        const qrBtn = document.getElementById('timeline-qr-btn');
        if (qrBtn) qrBtn.onclick = () => openAssetQr(a.id);
        document.getElementById('timeline-body').innerHTML = `
          <div style="display:flex; flex-wrap:wrap; justify-content:space-between; align-items:center; gap:8px; margin-bottom:12px;">
            <div style="font-size:14px;"><strong>${a.make_model || ''} ${a.item_description || ''}</strong> &nbsp; ${statusBadge(a.status)} &nbsp; ${statusBadge(a.verification)}</div>
            <div style="display:flex; flex-wrap:wrap; gap:6px;">
              ${a.assigned_to && a.assigned_to !== 'IT Storage' ? `<a class="btn btn-outline btn-sm" target="_blank" href="/allotment-form/${a.id}">Allotment Form PDF</a>` : ''}
              ${canW && a.assigned_to && a.assigned_to !== 'IT Storage' ? `<button class="btn btn-outline btn-sm" onclick="openAssetSignModal(${a.id}, 'employee')">${a.employee_signed_at ? 'Signed (' + a.employee_signed_at + ')' : 'Employee Sign'}</button><button class="btn btn-outline btn-sm" onclick="copyAssetSignLink(${a.id})">Copy Sign Link</button>` : ''}
              ${canW && a.status !== 'Scrap' ? `<button class="btn btn-primary btn-sm" onclick="closeModal('timeline-modal'); openAssignById('asset', ${a.id})">Assign</button>` : ''}
              ${canW && ['In Use','Standby','Temporary','Replacement'].includes(a.status) ? `<button class="btn btn-success btn-sm" onclick="closeModal('timeline-modal'); returnToStock(${a.id})">Return to Stock</button>` : ''}
              ${canW && canEditRow(a.created_by) ? `<button class="btn btn-outline btn-sm" onclick="closeModal('timeline-modal'); openAssetModal(${a.id})">Edit</button>` : ''}
            </div>
          </div>
          <div style="display:grid; grid-template-columns:repeat(auto-fit, minmax(185px,1fr)); gap:8px; background:#F8FAFC; border:1px solid var(--border); border-radius:10px; padding:12px 14px; margin-bottom:14px; font-size:12.5px;">
            <div><strong>Category:</strong> ${a.category || '—'}</div>
            <div><strong>Serial No.:</strong> ${a.serial_number || '—'}</div>
            <div><strong>Condition:</strong> ${a.condition || '—'}</div>
            <div><strong>Quantity:</strong> ${a.quantity || 1}</div>
            <div><strong>Site:</strong> ${a.site || '—'}</div>
            <div><strong>Location:</strong> ${a.location || '—'}</div>
            <div><strong>Locker / Storage ID:</strong> ${a.storage_id || '—'}</div>
            <div><strong>Assigned To:</strong> ${a.assigned_to || '—'}</div>
            <div><strong>Department:</strong> ${a.department || '—'}</div>
            <div><strong>Job Title:</strong> ${a.job_title || '—'}</div>
            <div><strong>Manager:</strong> ${a.manager_name || '—'}</div>
            <div><strong>Accessories:</strong> ${a.accessories || '—'}</div>
            <div><strong>Ticket Ref:</strong> ${a.ticket_ref || '—'}</div>
            <div><strong>Purchase Date:</strong> ${a.purchase_date || '—'}</div>
            <div><strong>Warranty / AMC:</strong> ${a.warranty_end ? `${a.warranty_end} ${statusBadge(a.warranty_status)}` : '—'}${a.amc_vendor ? ` (${a.amc_vendor})` : ''}</div>
            <div><strong>Employee e-Sign:</strong> ${a.employee_sign_ref ? `${statusBadge('OK')} ${a.employee_sign_ref} (${a.employee_signed_at || ''}${a.employee_sign_ip ? ', IP ' + a.employee_sign_ip : ''})` : 'Pending'}</div>
            <div><strong>IT Rep e-Sign:</strong> ${a.it_sign_ref ? `${statusBadge('OK')} ${a.it_sign_ref} (${a.it_signed_by || ''})` : 'Auto on PDF'}</div>
            <div><strong>Last Verified:</strong> ${a.last_verified || 'Never'}</div>
            <div><strong>Verified By:</strong> ${a.verified_by || '—'}</div>
            <div><strong>Unit Cost:</strong> ${a.cost || '—'}</div>
            <div><strong>Remarks:</strong> ${a.remarks || '—'}</div>
            ${a.status === 'Scrap' ? `<div><strong>Scrap Date:</strong> ${a.scrap_date || '—'}</div><div><strong>Scrap Reason:</strong> ${a.scrap_reason || '—'}</div><div><strong>Approved By:</strong> ${a.approved_by || '—'}</div><div><strong>Disposal Method:</strong> ${a.disposal_method || '—'}</div>` : ''}
          </div>
          <div style="font-weight:700; font-size:13px; margin-bottom:6px;">Asset Movements & DCs</div>
          <div class="table-wrap" style="margin-bottom:14px;"><table><thead><tr><th>Date</th><th>From &rarr; To</th><th>DC #</th><th>Status</th><th>Document</th></tr></thead><tbody>
            ${(d.movements || []).map(m => `<tr><td>${m.movement_date || ''}</td><td>${m.from_location || '—'} &rarr; ${m.to_location || '—'}</td><td>${m.dc_number || '—'}</td><td>${statusBadge(m.status)}</td><td>${m.dc_file ? `<a class="btn btn-outline btn-sm" target="_blank" href="/api/uploads/${m.dc_file}">View File</a>` : '—'}</td></tr>`).join('') || '<tr><td colspan="5" style="text-align:center;color:var(--muted)">No movements recorded</td></tr>'}
          </tbody></table></div>
          <div style="font-weight:700; font-size:13px; margin-bottom:6px;">Complete History & Audit Log</div>
          <div class="table-wrap"><table><thead><tr><th>Timestamp</th><th>User</th><th>Section</th><th>Action</th><th>Summary</th></tr></thead><tbody>
            ${d.logs.map(l => `<tr><td>${l.timestamp}</td><td>${l.staff_name}</td><td>${l.section}</td><td>${statusBadge(l.action)}</td><td>${l.summary}</td></tr>`).join('') || '<tr><td colspan="5" style="text-align:center;color:var(--muted)">No history yet</td></tr>'}
          </tbody></table></div>`;
        openModal('timeline-modal');
      } catch (e) { uiAlert(e.message); }
    }

    function jumpFromAssignToMove() {
      closeModal('assign-modal');
      openMovementModal(assignCtx.id, assignCtx.type);
    }

    function jumpFromAssignToScrap() {
      closeModal('assign-modal');
      openScrapModal(assignCtx.type, assignCtx.id, assignCtx.label, assignCtx.maxQty);
    }

    async function submitAssign() {
      const type = document.getElementById('as-type').value;
      const id = document.getElementById('as-id').value;
      let url = `/api/assets/${id}/assign`;
      if (type === 'storage') url = `/api/storage/${id}/assign`;
      else if (type === 'storage-unit') { const [sid, uid] = String(id).split(':'); url = `/api/storage/${sid}/units/${uid}/assign`; }
      try {
        const res = await api(url, {
          method: 'POST',
          body: JSON.stringify({
            status: document.getElementById('as-status').value,
            quantity: document.getElementById('as-qty').value,
            assigned_to: document.getElementById('as-assigned_to').value,
            department: document.getElementById('as-department').value,
            job_title: document.getElementById('as-job_title').value,
            manager_name: document.getElementById('as-manager_name').value,
            accessories: document.getElementById('as-accessories').value,
            expected_return: document.getElementById('as-expected_return').value,
            ticket_ref: document.getElementById('as-ticket').value,
            remarks: document.getElementById('as-remarks').value,
          })
        });
        closeModal('assign-modal');
        toast(res.pending_approval ? 'Assignment submitted for Admin approval' : 'Item assigned & status updated');
        await Promise.all([loadAssets(), loadStorage(), loadDashboard(), loadAlerts()]);
        if (hasPerm('approvals', 'read')) loadApprovals();
        if (!res.pending_approval && type === 'asset') {
          window.open(`/allotment-form/${id}`, '_blank');
        } else if (!res.pending_approval && type === 'storage-unit') {
          const [sid] = String(id).split(':');
          if (sid && typeof openAccDetailModal === 'function') openAccDetailModal(Number(sid));
        }
      } catch (e) { uiAlert(e.message); }
    }


    function openScrapModal(type, id, label, maxQty) {
      document.getElementById('sc-type').value = type;
      document.getElementById('sc-id').value = id;
      document.getElementById('sc-label').value = label;
      document.getElementById('sc-qty-wrap').classList.toggle('hidden', type !== 'storage');
      document.getElementById('sc-qty').max = maxQty;
      document.getElementById('sc-qty').value = maxQty;
      document.getElementById('sc-remarks').value = '';
      openModal('scrap-modal');
    }

    async function submitMoveToScrap() {
      const type = document.getElementById('sc-type').value;
      const id = document.getElementById('sc-id').value;
      const bodyObj = {
        quantity: document.getElementById('sc-qty').value,
        scrap_reason: document.getElementById('sc-reason').value,
        disposal_method: document.getElementById('sc-method').value,
        remarks: document.getElementById('sc-remarks').value,
      };
      try {
        let res;
        if (type === 'bulk-asset') {
          bodyObj.asset_ids = id.split(',').map(Number);
          res = await api('/api/assets/bulk-scrap', { method: 'POST', body: JSON.stringify(bodyObj) });
        } else if (type === 'storage-unit') {
          const [sid, uid] = String(id).split(':');
          res = await api(`/api/storage/${sid}/units/${uid}/scrap`, { method: 'POST', body: JSON.stringify(bodyObj) });
        } else {
          const url = type === 'storage' ? `/api/storage/${id}/move-to-scrap` : `/api/assets/${id}/move-to-scrap`;
          res = await api(url, { method: 'POST', body: JSON.stringify(bodyObj) });
        }
        closeModal('scrap-modal');
        toast(res.pending_approval ? 'Scrap request submitted for Admin approval' : 'Moved to Scrap Register');
        await Promise.all([loadAssets(), loadStorage(), loadAlerts(), loadDashboard()]);
        if (hasPerm('approvals', 'read')) loadApprovals();
      } catch (e) { uiAlert(e.message); }
    }

    let dcBatch = [];
