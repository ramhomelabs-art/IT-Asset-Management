// ── Dashboard, Charts & KPI Drill-Down Modals ────────────────────────────────
function renderApex(elId, opts) {
  const el = document.getElementById(elId);
  if (!el) return;
  const merged = {
    ...opts,
    chart: { background: 'transparent', animations: { enabled: !state.apex[elId] }, ...(opts.chart || {}) },
    grid: { borderColor: '#F1F5F9', strokeDashArray: 4, ...(opts.grid || {}) }
  };
  if (state.apex[elId]) {
    try {
      state.apex[elId].updateOptions(merged, false, false);
      return;
    } catch (_) {
      state.apex[elId].destroy();
    }
  }
  state.apex[elId] = new ApexCharts(el, merged);
  state.apex[elId].render();
}

const KPI_ICONS = {
  box: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/></svg>',
  laptop: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><rect x="2" y="3" width="20" height="14" rx="2"/><path d="M8 21h8M12 17v4"/></svg>',
  check: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M22 11.08V12a10 10 0 1 1-5.93-9.14"/><polyline points="22 4 12 14.01 9 11.01"/></svg>',
  clock: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>',
  alert: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>',
  trash: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6"/></svg>',
  layers: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><polygon points="12 2 2 7 12 12 22 7 12 2"/><polyline points="2 17 12 22 22 17"/><polyline points="2 12 12 17 22 12"/></svg>',
  swap: '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><path d="M17 1l4 4-4 4"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><path d="M7 23l-4-4 4-4"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/></svg>',
};

async function loadDashboard() {
  const d = await api('/api/dashboard');
  const k = d.kpis;
  const updEl = document.getElementById('dash-last-updated');
  if (updEl) updEl.textContent = `Updated ${new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}`;

  const pillsEl = document.getElementById('dash-quick-pills');
  if (pillsEl) {
    const auditCol = k.audit_today_pct < 100 || k.audit_pending_count > 0 ? '#F59E0B' : '#10B981';
    pillsEl.innerHTML = `
      <span class="dash-pill" onclick="switchTab('audit')"><span class="dash-pill-dot" style="background:${auditCol};"></span>Today's Audit: ${k.audit_today_count}/${k.audit_total_active} (${k.audit_today_pct}%)</span>
      <span class="dash-pill" onclick="switchTab('approvals')"><span class="dash-pill-dot" style="background:${k.pending_approvals > 0 ? '#EF4444' : '#10B981'};"></span>Pending Approvals: ${k.pending_approvals}</span>
      <span class="dash-pill" onclick="openKpiModal('standby')"><span class="dash-pill-dot" style="background:${k.overdue_returns > 0 ? '#EF4444' : '#10B981'};"></span>Overdue Standby: ${k.overdue_returns}</span>
      <span class="dash-pill" onclick="openKpiModal('low_stock')"><span class="dash-pill-dot" style="background:${k.low_stock > 0 ? '#F59E0B' : '#10B981'};"></span>Low Stock Accessories: ${k.low_stock}</span>
      <span class="dash-pill" onclick="switchTab('maintenance')"><span class="dash-pill-dot" style="background:${k.maint_active > 0 ? '#F59E0B' : '#10B981'};"></span>In Service: ${k.maint_active || 0}</span>
      <span class="dash-pill" onclick="switchTab('assets')"><span class="dash-pill-dot" style="background:${k.warranty_expiring > 0 ? '#EF4444' : '#10B981'};"></span>Warranty Alerts: ${k.warranty_expiring || 0}</span>
      <span class="dash-pill" onclick="switchTab('movement')"><span class="dash-pill-dot" style="background:#38BDF8;"></span>DC Movements: ${k.movements_total}</span>
    `;
  }

  const renderKpiRow = (elId, items) => {
    const target = document.getElementById(elId);
    if (!target) return;
    target.innerHTML = items.map(([l, v, s, col, kind, ico]) => `
      <div class="kpi-card" style="border-top-color:${col || 'var(--brand)'};" onclick="openKpiModal('${kind || ''}')">
        <div class="kpi-top">
          <div class="kpi-label">${l}</div>
          <div class="kpi-ico" style="background:${col}18; color:${col};">${KPI_ICONS[ico] || KPI_ICONS.box}</div>
        </div>
        <div class="kpi-value">${v}</div>
        <div class="kpi-sub">${s}</div>
      </div>`).join('');
  };

  renderKpiRow('kpi-row-1', [
    ['IT Assets Total', k.it_assets_qty, `${k.it_assets_records} asset records`, '#2563EB', 'it_total', 'laptop'],
    ['IT In Use', k.it_in_use, `Permanent: ${k.permanent_assigned}`, '#10B981', 'it_in_use', 'check'],
    ['IT In Stock', k.it_in_stock, 'Ready to deploy', '#0EA5E9', 'it_in_stock', 'layers'],
    ['Standby Loans', k.standby_temp, `Overdue: ${k.overdue_returns}`, '#8B5CF6', 'standby', 'clock'],
    ['Faulty / Repair', k.it_faulty, `Fault rate: ${k.fault_rate_pct}%`, '#F59E0B', 'it_faulty', 'alert'],
    ['Scrapped', k.scrapped, `Scrap rate: ${k.scrap_rate_pct}%`, '#64748B', 'scrapped', 'trash'],
  ]);

  renderKpiRow('kpi-row-2', [
    ['Accessories Total', k.storage_qty, `${k.storage_skus} locker SKUs`, '#2563EB', 'acc_total', 'box'],
    ['Accessories Avail', k.store_avail, 'Ready in lockers', '#10B981', 'acc_avail', 'check'],
    ['Accessories Issued', k.store_issued, 'Allocated units', '#0EA5E9', 'acc_issued', 'layers'],
    ['Low Stock Items', k.low_stock, `Stock health: ${k.stock_health_pct}%`, k.low_stock > 0 ? '#EF4444' : '#10B981', 'low_stock', 'alert'],
    ['Audit Due (All)', k.combined_ver_due, `IT: ${k.verification_due} | Acc: ${k.acc_ver_due}`, k.combined_ver_due > 0 ? '#F59E0B' : '#10B981', 'ver_due', 'clock'],
    ['Last Handover', k.last_handover_date, `Checks: ${k.handover_checklist} | Inc: ${k.missing_damaged}`, '#6366F1', 'handover', 'swap'],
  ]);

  renderApex('apex-radial', {
    chart: { type: 'radialBar', height: 260 },
    series: [k.utilization_pct, k.verified_pct, k.stock_health_pct],
    labels: ['Utilization', 'Verified', 'Stock Health'],
    colors: ['#2563EB', '#10B981', '#8B5CF6'],
    plotOptions: { radialBar: { hollow: { size: '35%' }, dataLabels: { value: { fontSize: '14px', fontWeight: 700 } } } },
    legend: { show: true, position: 'bottom', fontSize: '11.5px' }
  });

  renderApex('apex-activity', {
    chart: { type: 'area', height: 260, toolbar: { show: false } },
    series: [{ name: 'Events', data: d.charts.activity_trend.map(x => x.count) }],
    xaxis: { categories: d.charts.activity_trend.map(x => x.date) },
    stroke: { curve: 'smooth', width: 3 },
    colors: [state.brand.brand_color || '#2563EB'],
    fill: { type: 'gradient', gradient: { opacityFrom: 0.4, opacityTo: 0.05 } },
    dataLabels: { enabled: false }
  });

  renderApex('apex-status', {
    chart: { type: 'donut', height: 260 },
    series: [k.it_in_use, k.it_in_stock, k.standby_temp, k.store_avail, k.store_issued, k.faulty_repair],
    labels: ['IT In Use', 'IT In Stock', 'Standby', 'Acc Available', 'Acc Issued', 'Faulty'],
    colors: ['#2563EB', '#10B981', '#8B5CF6', '#0EA5E9', '#6366F1', '#F59E0B'],
    plotOptions: { pie: { donut: { size: '66%', labels: { show: true, total: { show: true, label: 'Total Units' } } } } },
    legend: { position: 'bottom', fontSize: '11px' }, dataLabels: { enabled: false }
  });

  renderApex('apex-category', {
    chart: { type: 'bar', height: 260, toolbar: { show: false } },
    series: [{ name: 'Qty', data: d.charts.by_category.slice(0, 8).map(x => x[1]) }],
    xaxis: { categories: d.charts.by_category.slice(0, 8).map(x => x[0]) },
    plotOptions: { bar: { horizontal: true, borderRadius: 5, barHeight: '55%' } },
    colors: ['#2563EB']
  });

  const sbEl = document.getElementById('storage-bars');
  if (sbEl) {
    sbEl.innerHTML = d.charts.storage_stock.map(s => {
      const pct = s.total > 0 ? Math.min(100, Math.round((s.available / s.total) * 100)) : 0;
      const col = s.available < s.minimum ? '#EF4444' : '#10B981';
      return `<div class="stock-row clickable" onclick="openAccDetailModal(${s.id}, { readOnly: true })" title="Click to view units"><div class="stock-row-top"><span>${s.label}</span><span style="color:${col}">${s.available} / ${s.minimum} min</span></div><div class="progress-track"><div class="progress-fill" style="width:${pct}%; background:${col};"></div></div></div>`;
    }).join('') || '<div style="font-size:12.5px; color:var(--muted);">No accessories configured</div>';
  }

  renderApex('apex-location', {
    chart: { type: 'bar', height: 250, toolbar: { show: false } },
    series: [{ name: 'Units', data: d.charts.by_location.slice(0, 8).map(x => x[1]) }],
    xaxis: { categories: d.charts.by_location.slice(0, 8).map(x => x[0]) },
    plotOptions: { bar: { horizontal: true, borderRadius: 5, barHeight: '55%' } },
    colors: ['#0EA5E9']
  });

  renderApex('apex-assignees', {
    chart: { type: 'bar', height: 250, toolbar: { show: false } },
    series: [{ name: 'Assigned Units', data: (d.charts.top_assignees || []).map(x => x[1]) }],
    xaxis: { categories: (d.charts.top_assignees || []).map(x => x[0]) },
    plotOptions: { bar: { horizontal: true, borderRadius: 5, barHeight: '55%' } },
    colors: ['#8B5CF6']
  });

  const attEl = document.getElementById('dash-attention-tbody');
  if (attEl) {
    const att = d.tables.attention_items || [];
    attEl.innerHTML = att.map(it => `
      <tr>
        <td><span class="badge ${it.severity === 'high' ? 'b-red' : 'b-amber'}">${it.kind}</span></td>
        <td><strong>${it.label}</strong></td>
        <td>${it.meta}</td>
        <td style="text-align:right;"><button class="btn btn-outline btn-sm" onclick="${it.tab === 'storage' ? `openAccDetailModal(${it.id})` : `openTimeline(${it.id})`}">Inspect</button></td>
      </tr>`).join('') || '<tr><td colspan="4" style="text-align:center; color:#059669; font-weight:600;">All systems healthy — no immediate attention items</td></tr>';
  }

  document.getElementById('dash-standby-tbody').innerHTML = d.tables.standby_loans.map(a => {
    const dueCol = a.due_days_left !== null && a.due_days_left < 0 ? 'b-red' : (a.due_days_left !== null && a.due_days_left <= 2 ? 'b-amber' : 'b-green');
    return `<tr><td><a href="javascript:void(0)" onclick="openTimeline(${a.id})" style="color:var(--brand); font-weight:700; text-decoration:none;">${a.asset_id}</a></td><td>${a.category}</td><td>${a.assigned_to || ''}</td><td><span class="badge ${dueCol}">${a.expected_return || '—'}</span></td><td>${statusBadge(a.status)}</td></tr>`;
  }).join('') || '<tr><td colspan="5" style="text-align:center;color:var(--muted)">No active loans</td></tr>';

  document.getElementById('dash-handover-tbody').innerHTML = d.tables.latest_handovers.map(h => {
    const done = h.done_count ?? 0;
    const pct = Math.round((done / 4) * 100);
    const barCol = pct < 50 ? '#EF4444' : (pct < 100 ? '#F59E0B' : '#10B981');
    return `
    <tr>
      <td style="white-space:nowrap;"><strong>${h.handover_date}</strong></td>
      <td>${h.outgoing_person || '—'}</td>
      <td>${h.incoming_person || '—'}</td>
      <td style="min-width:130px;">
        <div style="display:flex; align-items:center; gap:7px;">
          <div class="progress-track" style="flex:1; min-width:56px;"><div class="progress-fill" style="width:${pct}%; background:${barCol};"></div></div>
          <span style="font-size:11.5px; font-weight:700; color:${barCol}; white-space:nowrap;">${done}/4</span>
        </div>
      </td>
      <td>${statusBadge(h.audit_status === 'Pending Audit' ? 'Pending' : 'OK')}</td>
    </tr>`;
  }).join('') || '<tr><td colspan="5" style="text-align:center;color:var(--muted)">No handovers logged</td></tr>';

  document.getElementById('dash-movements-tbody').innerHTML = (d.tables.recent_movements || []).map(m => `
    <tr><td>${m.movement_date || ''}</td><td><strong>${m.asset_id}</strong></td><td>${m.from_location || '—'} &rarr; ${m.to_location || '—'}</td><td>${m.dc_number || '—'}</td><td>${statusBadge(m.status)}</td></tr>
  `).join('') || '<tr><td colspan="5" style="text-align:center;color:var(--muted)">No movements yet</td></tr>';

  document.getElementById('dash-activity-tbody').innerHTML = (d.tables.recent_activity || []).map(l => `
    <tr><td style="white-space:nowrap; font-size:11.5px;">${(l.timestamp || '').slice(5, 16)}</td><td>${l.staff_name || ''}</td><td><span class="badge b-blue">${l.action || ''}</span></td><td style="font-size:12px;">${l.summary || ''}</td></tr>
  `).join('') || '<tr><td colspan="4" style="text-align:center;color:var(--muted)">No recent activity</td></tr>';
}

let kpiModalState = { cols: [], rows: [] };

async function openKpiModal(kind) {
  if (!kind) return;
  if (!state.assets?.length && hasPerm('assets', 'read')) state.assets = await api('/api/assets');
  if (!state.storage?.length && hasPerm('storage', 'read')) state.storage = await api('/api/storage');
  if (!state.handovers?.length && hasPerm('handover', 'read')) state.handovers = await api('/api/handovers');
  const assets = state.assets || [];
  const storage = state.storage || [];
  const handovers = state.handovers || [];

  let title = 'Details', sub = '', cols = [], rows = [];
  const assetCols = ['Source', 'ID', 'Category', 'Description', 'Serial No.', 'Qty', 'Status', 'Location', 'Assigned To'];
  const mapAsset = (a) => ['IT Asset', `<a href="javascript:void(0)" onclick="closeModal('kpi-detail-modal'); openTimeline(${a.id})" style="color:var(--brand);font-weight:700;">${a.asset_id}</a>`, a.category || '', a.item_description || '', a.serial_number || '—', a.quantity || 1, statusBadge(a.status), a.location || '—', a.assigned_to || '—'];
  const accCols = ['Storage ID', 'Asset ID', 'Site', 'Location', 'Category', 'Description', 'Total', 'Issued', 'Available', 'Min', 'Status'];
  const mapAccDetail = (s) => [
    `<a href="javascript:void(0)" onclick="closeModal('kpi-detail-modal'); openAccDetailModal(${s.id}, { readOnly: true })" style="color:var(--brand);font-weight:700;">${s.storage_id}</a>`,
    s.asset_id || '—', s.site || '—', s.location || '—', s.category || '', s.item_description || '',
    s.quantity || 0, s.issued_allocated || 0, `<strong>${s.available_stock ?? 0}</strong>`, s.minimum_stock || 0, statusBadge(s.stock_status || 'OK')
  ];
  const mapAcc = (s, qtyVal, stLbl) => ['Accessory', `<a href="javascript:void(0)" onclick="closeModal('kpi-detail-modal'); openAccDetailModal(${s.id}, { readOnly: true })" style="color:var(--brand);font-weight:700;">${s.storage_id}</a>`, s.category || '', s.item_description || '', s.serial_number || '—', qtyVal, statusBadge(stLbl), s.location || '—', s.asset_id || '—'];

  if (kind === 'it_total' || kind === 'total') {
    title = kind === 'it_total' ? 'All Active IT Assets' : 'Total Assets & Accessories';
    cols = assetCols;
    rows = assets.filter(a => a.status !== 'Scrap').map(mapAsset);
    if (kind === 'total') rows = [...rows, ...storage.map(s => mapAcc(s, s.quantity || 0, s.stock_status || 'OK'))];
    sub = `${rows.length} active records`;
  } else if (kind === 'it_in_use' || kind === 'in_use') {
    title = kind === 'it_in_use' ? 'IT Assets In Use' : 'In Use & Issued Items';
    cols = assetCols;
    rows = assets.filter(a => a.status === 'In Use').map(mapAsset);
    if (kind === 'in_use') rows = [...rows, ...storage.filter(s => (s.issued_allocated || 0) > 0).map(s => mapAcc(s, s.issued_allocated, 'In Use'))];
    sub = `${rows.length} in-use records`;
  } else if (kind === 'it_in_stock' || kind === 'in_stock') {
    title = kind === 'it_in_stock' ? 'IT Assets In Stock' : 'In Stock & Available Units';
    cols = assetCols;
    rows = assets.filter(a => a.status === 'In Stock').map(mapAsset);
    if (kind === 'in_stock') rows = [...rows, ...storage.filter(s => (s.available_stock || 0) > 0).map(s => mapAcc(s, s.available_stock, 'In Stock'))];
    sub = `${rows.length} available stock records`;
  } else if (kind === 'acc_total') {
    title = 'All Accessories Stock';
    cols = accCols;
    rows = storage.map(mapAccDetail);
    sub = `${rows.length} accessory locker items`;
  } else if (kind === 'acc_avail') {
    title = 'Accessories Available in Lockers';
    cols = accCols;
    rows = storage.filter(s => (s.available_stock || 0) > 0).map(mapAccDetail);
    sub = `${rows.length} items with available stock`;
  } else if (kind === 'acc_issued') {
    title = 'Issued / Allocated Accessories';
    cols = accCols;
    rows = storage.filter(s => (s.issued_allocated || 0) > 0).map(mapAccDetail);
    sub = `${rows.length} items with issued units`;
  } else if (kind === 'low_stock') {
    title = 'Low Stock Accessories';
    cols = accCols;
    rows = storage.filter(s => s.stock_status === 'LOW').map(mapAccDetail);
    sub = `${rows.length} items below minimum threshold`;
  } else if (kind === 'standby') {
    title = 'Active Standby Loans';
    cols = ['Asset ID', 'Category', 'Item', 'Serial No.', 'Assign Type', 'Issued To', 'Issued Date', 'Return Due'];
    rows = assets.filter(a => a.listed_in === 'Standby').map(a => [`<a href="javascript:void(0)" onclick="closeModal('kpi-detail-modal'); openTimeline(${a.id})" style="color:var(--brand);font-weight:700;">${a.asset_id}</a>`, a.category || '', a.item_description || '', a.serial_number || '—', statusBadge(a.status), a.assigned_to || '—', a.issued_date || '—', a.expected_return || '—']);
    sub = `${rows.length} active standby items`;
  } else if (kind === 'it_faulty' || kind === 'faulty') {
    title = 'Faulty / Under Repair Items';
    cols = assetCols;
    rows = assets.filter(a => ['Faulty', 'Under Repair'].includes(a.status)).map(mapAsset);
    if (kind === 'faulty') rows = [...rows, ...storage.filter(s => ['Faulty', 'Damaged'].includes(s.condition)).map(s => mapAcc(s, s.quantity || 0, s.condition))];
    sub = `${rows.length} items requiring service`;
  } else if (kind === 'scrapped') {
    title = 'Scrapped Assets';
    cols = ['Asset ID', 'Category', 'Item', 'Serial No.', 'Qty', 'Scrap Date', 'Reason', 'Approved By', 'Method'];
    rows = assets.filter(a => a.status === 'Scrap').map(a => [`<a href="javascript:void(0)" onclick="closeModal('kpi-detail-modal'); openTimeline(${a.id})" style="color:var(--brand);font-weight:700;">${a.asset_id}</a>`, a.category || '', a.item_description || '', a.serial_number || '—', a.quantity || 1, a.scrap_date || '—', a.scrap_reason || '—', a.approved_by || '—', a.disposal_method || '—']);
    sub = `${rows.length} decommissioned assets`;
  } else if (kind === 'age') {
    title = 'Asset Age Breakdown';
    cols = ['Asset ID', 'Category', 'Item', 'Serial No.', 'Purchase Date', 'Status', 'Location'];
    rows = assets.filter(a => a.status !== 'Scrap').map(a => [a.asset_id, a.category || '', a.item_description || '', a.serial_number || '—', a.purchase_date || 'Not Set', statusBadge(a.status), a.location || '—']);
    sub = `${rows.length} active assets`;
  } else if (kind === 'ver_due') {
    title = 'Audit & Verification Due (IT Assets + Accessories)';
    cols = ['Type', 'ID', 'Category', 'Item', 'Last Verified', 'Verification'];
    rows = [
      ...assets.filter(a => a.status !== 'Scrap' && ['Overdue', 'Never', 'Pending'].includes(a.verification)).map(a => ['IT Asset', a.asset_id, a.category || '', a.item_description || '', a.last_verified || 'Never', statusBadge(a.verification)]),
      ...storage.filter(s => ['Overdue', 'Never', 'Pending'].includes(s.verification)).map(s => ['Accessory', `${s.storage_id}${s.asset_id ? ' / ' + s.asset_id : ''}`, s.category || '', s.item_description || '', s.last_checked || 'Never', statusBadge(s.verification)])
    ];
    sub = `${rows.length} items needing audit`;
  } else if (kind === 'handover') {
    title = 'Shift Handover Log';
    cols = ['Date', 'Outgoing', 'Incoming', 'Checklist', 'Audit Status', 'Notes'];
    rows = handovers.map(h => [h.handover_date, h.outgoing_person || '—', h.incoming_person || '—', `${h.completion_pct ?? 0}%`, statusBadge(h.audit_status === 'Pending Audit' ? 'Pending' : 'OK'), h.key_notes || '—']);
    sub = `${rows.length} handover records`;
  } else if (kind === 'incidents') {
    title = 'Missing / Damaged Handover Incidents';
    cols = ['Date', 'Outgoing', 'Missing Items', 'Damaged Items', 'Pending Actions'];
    rows = handovers.filter(h => (h.missing_items || '').trim() || (h.damaged_items || '').trim()).map(h => [h.handover_date, h.outgoing_person || '—', h.missing_items || '—', h.damaged_items || '—', h.pending_actions || '—']);
    sub = `${rows.length} incident handovers`;
  }

  kpiModalState = { cols, rows };
  document.getElementById('kpi-modal-title').textContent = title;
  document.getElementById('kpi-modal-sub').textContent = sub;
  document.getElementById('kpi-modal-search').value = '';
  document.getElementById('kpi-modal-head').innerHTML = `<tr>${cols.map(c => `<th>${c}</th>`).join('')}</tr>`;
  renderKpiModalRows();
  openModal('kpi-detail-modal');
}

function renderKpiModalRows() {
  const q = (document.getElementById('kpi-modal-search')?.value || '').toLowerCase();
  const filtered = kpiModalState.rows.filter(r => !q || r.join(' ').toLowerCase().includes(q));
  const colspan = kpiModalState.cols.length || 1;
  document.getElementById('kpi-modal-body').innerHTML = filtered.map(r => `<tr>${r.map(c => `<td>${c}</td>`).join('')}</tr>`).join('') || `<tr><td colspan="${colspan}" style="text-align:center; color:var(--muted);">No matching records</td></tr>`;
}
