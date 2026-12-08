// ── Accessories (Storage), Asset ID & Unit Breakdown Modal ─────────────────
async function loadStorage() { state.storage = await api('/api/storage'); renderStorage(); }

function onStorageFilterSiteChange() {
  const siteVal = document.getElementById('storage-filter-site')?.value || '';
  fillSelectValues('storage-filter-locker', getLockersForSite(siteVal), 'All Lockers');
  renderStorage();
}

function renderStorage() {
  const q = document.getElementById('storage-search').value.toLowerCase();
  const fSite = document.getElementById('storage-filter-site')?.value || '';
  const fLock = document.getElementById('storage-filter-locker')?.value || '';
  const fCat = document.getElementById('storage-filter-cat')?.value || '';
  const fs = document.getElementById('storage-filter-status').value;
  const canW = hasPerm('storage', 'write'), canD = hasPerm('storage', 'delete');
  renderSiteLockerExplorer('storage-explorer', storageNav, state.storage || [], s => s.site || 'Bidadi - Plant', s => s.storage_id, 'selectStorageNav', 'View All Accessories');
  const showTable = !!(q || fSite || fLock || fCat || fs || storageNav.showAll || (storageNav.site !== null && storageNav.locker !== null));
  const wrap = document.getElementById('storage-table-wrap');
  if (wrap) wrap.classList.toggle('hidden', !showTable);
  if (!showTable) return;
  const rows = applySort(state.storage.filter(s => {
    if (!q && !fSite && !fLock && !fCat && !fs && !storageNav.showAll) {
      if ((s.site || 'Bidadi - Plant') !== storageNav.site) return false;
      if (storageNav.locker !== '__ALL__' && (s.storage_id || 'No Locker') !== storageNav.locker) return false;
    }
    return (!fSite || (s.site || 'Bidadi - Plant') === fSite)
      && (!fLock || (s.storage_id || '') === fLock)
      && (!fCat || s.category === fCat)
      && (!fs || s.stock_status === fs)
      && (!q || JSON.stringify(s).toLowerCase().includes(q));
  }), 'storage');
  document.getElementById('storage-tbody').innerHTML = rows.map(s => {
    const ownerOk = canEditRow(s.created_by);
    const isFaulty = ['faulty','damaged','poor'].includes((s.condition || '').toLowerCase());
    return `
    <tr>
      <td><a href="javascript:void(0)" onclick="openAccDetailModal(${s.id})" style="color:var(--brand); font-weight:700; text-decoration:none;">${s.storage_id}</a></td>
      <td>${s.location || ''}</td><td>${s.category || ''}</td><td>${s.item_description || ''}</td><td>${s.make || ''}</td><td>${s.model || ''}</td><td>${s.serial_number || ''}</td>
      <td>${s.quantity}</td><td>${s.issued_allocated}</td><td><strong>${s.available_stock}</strong></td><td>${s.minimum_stock}</td>
      <td>${statusBadge(s.stock_status)}</td><td>${s.condition || ''}</td><td>${s.created_by || 'admin'}</td>
      <td><div class="actions-cell">
        <button class="btn btn-outline btn-sm" onclick="openAccDetailModal(${s.id})">Units</button>
        ${canW && ownerOk ? `<button class="btn btn-outline btn-sm" onclick="openStorageModal(${s.id})">Edit</button>` : '<span class="locked-pill">Read-Only</span>'}
        ${canD && ownerOk ? `<button class="btn btn-danger btn-sm" onclick="deleteStorage(${s.id})">Delete</button>` : ''}
      </div></td>
    </tr>`;
  }).join('');
}

let activeAccItemId = null;
let activeAccModalOpts = { readOnly: false, editing: false };
let activeAccUnitsData = null;

function renderAccUnitsTable() {
  const d = activeAccUnitsData;
  if (!d) return;
  const s = d.item;
  const canW = hasPerm('storage', 'write') && !activeAccModalOpts.readOnly;
  const isEditing = canW && activeAccModalOpts.editing;
  const conds = (state.lists['Condition'] || [{ value: 'New' }, { value: 'Good' }, { value: 'Fair' }, { value: 'Faulty' }]).map(x => x.value);
  const escVal = v => String(v || '').replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;');
  const escTxt = v => String(v || '').replace(/&/g, '&amp;').replace(/</g, '&lt;');
  document.getElementById('acc-units-tbody').innerHTML = (d.units || []).map((u, idx) => `
    <tr data-unit-id="${u.id}">
      <td>${idx + 1}</td>
      <td>${isEditing ? `<input class="unit-aid" value="${escVal(u.asset_id)}" placeholder="Asset ID" style="width:120px;" />` : `<strong class="unit-aid-text">${escTxt(u.asset_id) || '—'}</strong>`}</td>
      <td>${isEditing ? `<input class="unit-sn" value="${escVal(u.serial_number)}" placeholder="Serial No." style="width:140px;" />` : `<span class="unit-sn-text">${escTxt(u.serial_number) || '—'}</span>`}</td>
      <td>${isEditing ? `<input class="unit-make" value="${escVal(u.make)}" placeholder="Make" style="width:110px;" />` : `<span class="unit-make-text">${escTxt(u.make) || '—'}</span>`}</td>
      <td>${isEditing ? `<input class="unit-model" value="${escVal(u.model)}" placeholder="Model" style="width:120px;" />` : `<span class="unit-model-text">${escTxt(u.model) || '—'}</span>`}</td>
      <td>${isEditing ? `<select class="unit-cond">${conds.map(c => `<option value="${c}" ${c === u.condition ? 'selected' : ''}>${c}</option>`).join('')}</select>` : `<span>${escTxt(u.condition) || '—'}</span>`}</td>
      <td>${statusBadge(u.status)}</td>
      <td>${escTxt(u.assigned_to) || '—'}</td>
      <td style="text-align:right;"><div class="actions-cell">
        ${u.status === 'Available' ? `
          <button class="btn btn-outline btn-sm" onclick="openUnitQr(${s.id}, ${u.id})">QR</button>
          ${canW ? `
            <button class="btn btn-primary btn-sm" onclick="openUnitAssignModal(${s.id}, ${u.id}, this)">Assign</button>
            <button class="btn btn-outline btn-sm" onclick="openUnitMoveModal(${s.id}, this)">Move</button>
            <button class="btn btn-danger btn-sm" onclick="openUnitScrapModal(${s.id}, ${u.id}, this)">Scrap</button>
            <button class="btn btn-danger btn-sm" onclick="deleteStorageUnit(${s.id}, ${u.id})">Delete</button>
          ` : ''}
        ` : (canW ? `<button class="btn btn-success btn-sm" onclick="returnStorageUnit(${s.id}, ${u.id})">Return</button>` : statusBadge(u.status))}
      </div></td>
    </tr>`).join('') || '<tr><td colspan="9" style="text-align:center; color:var(--muted);">No units (Quantity is 0)</td></tr>';
  const hasUnits = (d.units || []).length > 0;
  document.getElementById('acc-units-add-btn')?.classList.toggle('hidden', !canW || isEditing);
  document.getElementById('acc-units-edit-btn').classList.toggle('hidden', !canW || !hasUnits || isEditing);
  document.getElementById('acc-units-save-btn').classList.toggle('hidden', !canW || !hasUnits || !isEditing);
}

async function addStorageUnitInModal() {
  if (!activeAccItemId) return;
  try {
    const d = await api(`/api/storage/${activeAccItemId}/units`, { method: 'POST', body: JSON.stringify({}) });
    toast(`Added accessory unit ${d.asset_id}`);
    await Promise.all([loadStorage(), loadDashboard()]);
    await openAccDetailModal(activeAccItemId, { readOnly: activeAccModalOpts.readOnly });
  } catch (e) { uiAlert(e.message); }
}

async function deleteStorageUnit(itemId, unitId) {
  if (!(await uiConfirm('Delete this accessory unit from the locker?', { title: 'Delete Accessory Unit', okText: 'Delete' }))) return;
  try {
    await api(`/api/storage/${itemId}/units/${unitId}`, { method: 'DELETE' });
    toast('Accessory unit deleted');
    await Promise.all([loadStorage(), loadDashboard()]);
    await openAccDetailModal(itemId, { readOnly: activeAccModalOpts.readOnly });
  } catch (e) { uiAlert(e.message); }
}

async function returnStorageUnit(itemId, unitId) {
  if (!(await uiConfirm('Return this accessory unit back to Available stock?', { title: 'Return Accessory', okText: 'Return' }))) return;
  try {
    await api(`/api/storage/${itemId}/units/${unitId}/return`, { method: 'POST' });
    toast('Accessory unit returned to Available');
    await Promise.all([loadStorage(), loadAssets(), loadDashboard(), loadAlerts()]);
    await openAccDetailModal(itemId, { readOnly: activeAccModalOpts.readOnly });
  } catch (e) { uiAlert(e.message); }
}

async function openAccDetailModal(itemId, opts = {}) {
  activeAccItemId = itemId;
  activeAccModalOpts = { readOnly: !!opts.readOnly, editing: false };
  const d = await api(`/api/storage/${itemId}/units`);
  activeAccUnitsData = d;
  const s = d.item;
  document.getElementById('acc-detail-title').textContent = `${s.storage_id} - ${s.item_description || s.category}`;
  document.getElementById('acc-detail-sub').textContent = `Site: ${s.site || s.location || '—'} | Location: ${s.location || '—'}`;
  document.getElementById('acc-detail-meta').innerHTML = `
    <div><strong>Category:</strong> ${s.category || '—'}</div>
    <div><strong>Condition:</strong> ${s.condition || '—'}</div>
    <div><strong>Total Qty:</strong> ${s.quantity}</div>
    <div><strong>Issued:</strong> ${s.issued_allocated}</div>
    <div><strong>Available:</strong> <span style="color:#059669; font-weight:700;">${s.available_stock}</span></div>
    <div><strong>Minimum:</strong> ${s.minimum_stock}</div>`;
  renderAccUnitsTable();
  openModal('acc-detail-modal');
}

function enableAccUnitsEdit() {
  activeAccModalOpts.editing = true;
  renderAccUnitsTable();
}

async function saveAccUnits() {
  if (!activeAccItemId) return;
  const units = Array.from(document.querySelectorAll('#acc-units-tbody tr[data-unit-id]')).map(tr => {
    const mk = tr.querySelector('.unit-make')?.value.trim() || '';
    const md = tr.querySelector('.unit-model')?.value.trim() || '';
    return {
      id: Number(tr.getAttribute('data-unit-id')),
      asset_id: tr.querySelector('.unit-aid').value,
      serial_number: tr.querySelector('.unit-sn').value,
      make: mk,
      model: md,
      make_model: `${mk} ${md}`.trim(),
      condition: tr.querySelector('.unit-cond').value,
    };
  });
  await api(`/api/storage/${activeAccItemId}/units`, { method: 'PUT', body: JSON.stringify({ units }) });
  toast('Unit serials & details saved');
  await loadStorage();
  await openAccDetailModal(activeAccItemId, { readOnly: activeAccModalOpts.readOnly });
}

function _readUnitField(tr, cls) {
  if (!tr) return '';
  const inp = tr.querySelector('.' + cls);
  if (inp) return inp.value.trim();
  const txt = (tr.querySelector('.' + cls + '-text')?.textContent || '').trim();
  return txt === '—' ? '' : txt;
}

function _unitRowLabel(itemId, btnEl) {
  const s = (state.storage || []).find(x => x.id === itemId) || {};
  const tr = btnEl ? btnEl.closest('tr[data-unit-id]') : null;
  const sn = _readUnitField(tr, 'unit-sn');
  const idx = tr ? tr.children[0].textContent.trim() : '';
  return `${s.storage_id || ''} - ${s.item_description || s.category || ''} (SN: ${sn || ('#' + idx)})`;
}

function openUnitAssignModal(itemId, unitId, btnEl) {
  const label = typeof btnEl === 'string' ? btnEl : _unitRowLabel(itemId, btnEl);
  closeModal('acc-detail-modal');
  openAssignModal('storage-unit', `${itemId}:${unitId}`, label, 1, false);
}

function openUnitMoveModal(itemId, btnEl) {
  const s = (state.storage || []).find(x => x.id === itemId);
  if (!s) return;
  const tr = btnEl && btnEl.closest ? btnEl.closest('tr[data-unit-id]') : null;
  const sn = _readUnitField(tr, 'unit-sn');
  const mk = _readUnitField(tr, 'unit-make');
  const md = _readUnitField(tr, 'unit-model');
  const mm = `${mk} ${md}`.trim();
  closeModal('acc-detail-modal');
  openMovementModal();
  dcBatch = [{
    source_type: 'storage', id: s.id, asset_id: s.asset_id || s.storage_id,
    item_description: `${mm ? mm + ' ' : ''}${s.item_description || s.category}`,
    category: s.category, serial_number: sn, quantity: 1,
    cost: s.cost || '', from_location: s.location || '', storage_id: s.storage_id
  }];
  document.getElementById('m-from_loc').value = s.location || '';
  renderDcBatch();
  toast('Unit loaded into Asset Movement batch');
}

function openUnitScrapModal(itemId, unitId, btnEl) {
  const label = typeof btnEl === 'string' ? btnEl : _unitRowLabel(itemId, btnEl);
  closeModal('acc-detail-modal');
  document.getElementById('sc-type').value = 'storage-unit';
  document.getElementById('sc-id').value = `${itemId}:${unitId}`;
  document.getElementById('sc-label').value = label;
  document.getElementById('sc-qty-wrap').classList.add('hidden');
  document.getElementById('sc-remarks').value = '';
  openModal('scrap-modal');
}

let storageModalUnits = [];

function readStorageUnitInputs() {
  return Array.from(document.querySelectorAll('#s-units-tbody tr')).map(tr => {
    const mk = tr.querySelector('.su-make')?.value.trim() || '';
    const md = tr.querySelector('.su-model')?.value.trim() || '';
    return {
      asset_id: tr.querySelector('.su-aid').value,
      make: mk,
      model: md,
      make_model: `${mk} ${md}`.trim(),
      serial_number: tr.querySelector('.su-sn').value,
      condition: tr.querySelector('.su-cond').value,
      status: tr.querySelector('.su-status').value,
    };
  });
}

function syncStorageUnitRows() {
  const existing = readStorageUnitInputs();
  if (existing.length) storageModalUnits = existing;
  const qty = Math.max(0, Math.min(100, Number(document.getElementById('s-quantity').value || 0)));
  const issued = Math.max(0, Number(document.getElementById('s-issued_allocated').value || 0));
  const defMake = (document.getElementById('s-make')?.value || '').trim();
  const defModel = (document.getElementById('s-model')?.value || '').trim();
  const defAid = (document.getElementById('s-asset_id')?.value || '').trim();
  const defCond = document.getElementById('s-condition').value || 'New';
  const conds = (state.lists['Condition'] || [{ value: 'New' }, { value: 'Good' }, { value: 'Fair' }, { value: 'Faulty' }]).map(x => x.value);
  const wrap = document.getElementById('s-units-wrap');
  wrap.classList.toggle('hidden', qty === 0);
  document.getElementById('s-units-title').textContent = `Unit Entries (${qty} item${qty === 1 ? '' : 's'})`;
  const rows = [];
  for (let i = 0; i < qty; i++) {
    const autoAid = defAid ? `${defAid}-${String(i + 1).padStart(2, '0')}` : '';
    const u = storageModalUnits[i] || { asset_id: autoAid, make: defMake, model: defModel, serial_number: '', condition: defCond, status: i < issued ? 'Issued' : 'Available' };
    rows.push(`
      <tr>
        <td>${i + 1}</td>
        <td><input class="su-aid" value="${u.asset_id || autoAid}" placeholder="Auto" style="width:100%; min-width:110px;" /></td>
        <td><input class="su-make" value="${u.make || defMake}" placeholder="Make" style="width:100%; min-width:95px;" /></td>
        <td><input class="su-model" value="${u.model || defModel}" placeholder="Model" style="width:100%; min-width:105px;" /></td>
        <td><input class="su-sn" value="${u.serial_number || ''}" placeholder="Serial No. #${i + 1}" style="width:100%; min-width:120px;" /></td>
        <td><select class="su-cond">${conds.map(c => `<option value="${c}" ${c === (u.condition || defCond) ? 'selected' : ''}>${c}</option>`).join('')}</select></td>
        <td><select class="su-status"><option value="Available" ${u.status !== 'Issued' ? 'selected' : ''}>Available</option><option value="Issued" ${u.status === 'Issued' ? 'selected' : ''}>Issued</option></select></td>
      </tr>`);
  }
  document.getElementById('s-units-tbody').innerHTML = rows.join('');
}

function applyDefaultsToStorageUnits() {
  const defMake = document.getElementById('s-make')?.value.trim() || '';
  const defModel = document.getElementById('s-model')?.value.trim() || '';
  const defCond = document.getElementById('s-condition').value || 'New';
  document.querySelectorAll('#s-units-tbody tr').forEach(tr => {
    if (defMake) tr.querySelector('.su-make').value = defMake;
    if (defModel) tr.querySelector('.su-model').value = defModel;
    if (defCond) tr.querySelector('.su-cond').value = defCond;
  });
}

function regenerateStorageId() {
  const id = document.getElementById('s-id').value;
  const aidEl = document.getElementById('s-asset_id');
  if (id || !aidEl || aidEl.dataset.manual === '1') return;
  const site = document.getElementById('s-site')?.value || '';
  const cat = document.getElementById('s-category')?.value || '';
  aidEl.value = generateNextAssetId({ isAccessory: true, site, category: cat });
  syncStorageUnitRows();
}

function onStorageSiteChange(preserveLoc = null, preserveLock = null) {
  const siteVal = document.getElementById('s-site')?.value || '';
  fillSelectValues('s-location', getLocationsForSite(siteVal, true));
  fillSelectValues('s-storage_id', getLockersForSite(siteVal));
  if (preserveLoc) document.getElementById('s-location').value = preserveLoc;
  if (preserveLock) document.getElementById('s-storage_id').value = preserveLock;
  regenerateStorageId();
}

function onStorageCategoryChange(preserveDesc = null) {
  const catVal = document.getElementById('s-category')?.value || '';
  const descs = getDescriptionsForAccessoryCategory(catVal);
  if (preserveDesc && !descs.includes(preserveDesc)) descs.unshift(preserveDesc);
  const dl = document.getElementById('s-item_desc_list');
  if (dl) dl.innerHTML = descs.map(v => `<option value="${v.replace(/"/g, '&quot;')}">`).join('');
  const descEl = document.getElementById('s-item_description');
  if (descEl) {
    if (preserveDesc !== null) descEl.value = preserveDesc;
    else if (!descEl.value && descs.length) descEl.value = descs[0];
  }
  regenerateStorageId();
}

async function openStorageModal(s = null) {
  if (typeof s === 'number') s = (state.storage || []).find(x => x.id === s) || null;
  document.getElementById('storage-modal-title').textContent = s ? `Edit ${s.storage_id}` : 'Add Accessory';
  document.getElementById('s-id').value = s?.id || '';
  const aidEl = document.getElementById('s-asset_id');
  if (aidEl) aidEl.dataset.manual = s ? '1' : '';
  const todayStr = new Date().toISOString().slice(0, 10);
  ['storage_id','asset_id','site','location','category','item_description','make','model','quantity','issued_allocated','minimum_stock','condition','cost','last_checked','checked_by','remarks'].forEach(f => {
    const el = document.getElementById(`s-${f}`);
    if (!el) return;
    if (s) el.value = s[f] ?? '';
    else if (el.tagName === 'SELECT') el.selectedIndex = 0;
    else if (f === 'quantity' || f === 'minimum_stock') el.value = 1;
    else if (f === 'issued_allocated') el.value = 0;
    else if (f === 'last_checked') el.value = todayStr;
    else el.value = '';
  });
  const catEl = document.getElementById('s-category');
  if (s?.category && catEl && !Array.from(catEl.options).some(o => o.value === s.category)) {
    const opt = document.createElement('option');
    opt.value = s.category;
    opt.textContent = s.category;
    catEl.appendChild(opt);
  }
  if (s?.category && catEl) catEl.value = s.category;
  onStorageSiteChange(s?.location || null, s?.storage_id || null);
  onStorageCategoryChange(s ? (s.item_description || '') : null);
  if (!s) regenerateStorageId();
  document.getElementById('s-checked_by').value = state.user?.staff_name || '';
  storageModalUnits = [];
  document.getElementById('s-units-tbody').innerHTML = '';
  if (s?.id) {
    try {
      const ud = await api(`/api/storage/${s.id}/units`);
      storageModalUnits = ud.units || [];
    } catch (_) {}
  }
  syncStorageUnitRows();
  openModal('storage-modal');
}

async function saveStorage() {
  try {
    const id = document.getElementById('s-id').value;
    const payload = {};
    ['storage_id','asset_id','site','location','category','item_description','make','model','quantity','issued_allocated','minimum_stock','condition','cost','last_checked','checked_by','remarks'].forEach(f => {
      const el = document.getElementById(`s-${f}`);
      if (el) payload[f] = el.value;
    });
    payload.make_model = `${payload.make || ''} ${payload.model || ''}`.trim();
    payload.units = readStorageUnitInputs();
    const res = await api(id ? `/api/storage/${id}` : '/api/storage', { method: id ? 'PUT' : 'POST', body: JSON.stringify(payload) });
    closeModal('storage-modal'); toast(res.pending_approval ? 'Change submitted for Admin approval' : 'Accessory saved');
    await Promise.all([loadStorage(), loadDashboard(), loadAlerts()]);
  } catch (e) { uiAlert(e.message); }
}

async function deleteStorage(id) {
  if (!(await uiConfirm('Delete this storage item?', { title: 'Delete Accessory', okText: 'Delete' }))) return;
  try { const res = await api(`/api/storage/${id}`, { method: 'DELETE' }); toast(res.pending_approval ? 'Deletion submitted for approval' : 'Storage deleted'); await Promise.all([loadStorage(), loadDashboard(), loadAlerts()]); }
  catch (e) { uiAlert(e.message); }
}
