// ── Dashboard, Charts & KPI Drill-Down Modals ────────────────────────────────
function renderApex(elId, opts) {
  const el = document.getElementById(elId);
  if (!el) return;
  const nextType = opts.chart?.type || '';
  if (!state.apexType) state.apexType = {};
  const merged = {
    ...opts,
    chart: { background: 'transparent', animations: { enabled: !state.apex[elId] }, ...(opts.chart || {}) },
    grid: { borderColor: '#F1F5F9', strokeDashArray: 4, ...(opts.grid || {}) }
  };
  if (state.apex[elId] && state.apexType[elId] === nextType) {
    try {
      state.apex[elId].updateOptions(merged, false, false);
      return;
    } catch (_) {
      state.apex[elId].destroy();
    }
  } else if (state.apex[elId]) {
    state.apex[elId].destroy();
  }
  state.apexType[elId] = nextType;
  state.apex[elId] = new ApexCharts(el, merged);
  state.apex[elId].render();
}

const SVG_RING_R = 23;
const SVG_RING_CIRC = +(2 * Math.PI * SVG_RING_R).toFixed(2);

function buildHeroRing(ringKey, pct, color, textColor = 'inherit') {
  const clamped = Math.max(0, Math.min(100, Number(pct) || 0));
  const targetOffset = +(SVG_RING_CIRC * (1 - clamped / 100)).toFixed(2);
  if (!state._heroPrevRings) state._heroPrevRings = {};
  const prevOffset = state._heroPrevRings[ringKey];
  const initialOffset = prevOffset !== undefined ? prevOffset : SVG_RING_CIRC;
  state._heroPrevRings[ringKey] = targetOffset;
  return `
    <div class="hero-ring-wrap">
      <svg viewBox="0 0 58 58" aria-hidden="true">
        <circle class="hero-ring-bg" cx="29" cy="29" r="${SVG_RING_R}" />
        <circle class="hero-ring-fg" cx="29" cy="29" r="${SVG_RING_R}"
          stroke="${color}" stroke-dasharray="${SVG_RING_CIRC}"
          stroke-dashoffset="${initialOffset}" data-target-offset="${targetOffset}" />
      </svg>
      <div class="hero-ring-txt" style="color:${textColor};">${Math.round(clamped)}%</div>
    </div>`;
}

function buildHeroFillStyle(barKey, widthStr, extraStyle) {
  if (!state._heroPrevWidths) state._heroPrevWidths = {};
  const prev = state._heroPrevWidths[barKey];
  const initial = prev !== undefined ? prev : '0%';
  state._heroPrevWidths[barKey] = widthStr;
  return `style="width:${initial}; ${extraStyle}" data-target-width="${widthStr}"`;
}

function animateHeroVisuals(gridEl) {
  if (!gridEl) return;
  if (!state._heroPrev) state._heroPrev = {};
  gridEl.querySelectorAll('[data-count-key]').forEach(el => {
    const key = el.dataset.countKey;
    const target = parseFloat(el.dataset.countTo || '0') || 0;
    const decimals = parseInt(el.dataset.decimals || '0', 10) || 0;
    const prev = state._heroPrev[key];
    if (prev === target) {
      el.textContent = decimals ? target.toFixed(decimals) : Math.round(target).toLocaleString();
      return;
    }
    const startVal = typeof prev === 'number' ? prev : 0;
    state._heroPrev[key] = target;
    const dur = 520;
    const startTs = performance.now();
    const tick = (now) => {
      const p = Math.min(1, (now - startTs) / dur);
      const eased = 1 - Math.pow(1 - p, 3);
      const cur = startVal + (target - startVal) * eased;
      el.textContent = decimals ? cur.toFixed(decimals) : Math.round(cur).toLocaleString();
      if (p < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  });
  requestAnimationFrame(() => {
    gridEl.querySelectorAll('.hero-ring-fg[data-target-offset]').forEach(c => {
      if (c.getAttribute('stroke-dashoffset') !== c.dataset.targetOffset) {
        c.style.strokeDashoffset = c.dataset.targetOffset;
      }
    });
    gridEl.querySelectorAll('[data-target-width]').forEach(b => {
      if (b.style.width !== b.dataset.targetWidth) {
        b.style.width = b.dataset.targetWidth;
      }
    });
  });
}

async function loadDashboard() {
  const d = await api('/api/dashboard');
  const k = d.kpis;

  const pillsEl = document.getElementById('dash-quick-pills');
  if (pillsEl) {
    const auditWarn = k.audit_today_pct < 100 || k.audit_pending_count > 0;
    const quickItems = [
      { label: "Today's Audit", value: `${k.audit_today_count}/${k.audit_total_active} (${k.audit_today_pct}%)`, color: auditWarn ? '#F59E0B' : '#10B981', tone: auditWarn ? 'is-warn' : '', action: "switchTab('audit')" },
      { label: 'Approvals', value: k.pending_approvals, color: k.pending_approvals > 0 ? '#EF4444' : '#10B981', tone: k.pending_approvals > 0 ? 'is-alert' : '', action: "switchTab('approvals')" },
      { label: 'Overdue Standby', value: k.overdue_returns, color: k.overdue_returns > 0 ? '#EF4444' : '#10B981', tone: k.overdue_returns > 0 ? 'is-alert' : '', action: "openKpiModal('standby_overdue')" },
      { label: 'Low Stock', value: k.low_stock, color: k.low_stock > 0 ? '#F59E0B' : '#10B981', tone: k.low_stock > 0 ? 'is-warn' : '', action: "openKpiModal('low_stock')" },
      { label: 'In Service', value: k.maint_active || 0, color: k.maint_active > 0 ? '#F59E0B' : '#10B981', tone: k.maint_active > 0 ? 'is-warn' : '', action: "switchTab('maintenance')" },
      { label: 'Warranty Alerts', value: k.warranty_expiring || 0, color: k.warranty_expiring > 0 ? '#EF4444' : '#10B981', tone: k.warranty_expiring > 0 ? 'is-alert' : '', action: "openKpiModal('warranty')" },
      { label: 'DC Movements', value: k.movements_total, color: '#0EA5E9', tone: '', action: "switchTab('movement')" },
    ];
    pillsEl.innerHTML = quickItems.map((item, idx) => `
      ${idx > 0 ? '<span class="telemetry-sep" aria-hidden="true"></span>' : ''}
      <button type="button" class="telemetry-item ${item.tone}" onclick="${item.action}">
        <span class="telemetry-dot ${item.tone ? 'pulse' : ''}" style="background:${item.color};"></span>
        <span class="telemetry-lbl">${item.label}:</span>
        <span class="telemetry-val">${item.value}</span>
      </button>`).join('');
  }

  const heroEl = document.getElementById('dash-hero-grid');
  if (heroEl) {
    if (!heroEl.dataset.entered) {
      heroEl.classList.add('animate-in');
      heroEl.dataset.entered = '1';
      setTimeout(() => heroEl.classList.remove('animate-in'), 800);
    }

    const fleetDenom = Math.max(1, k.it_in_use + k.it_in_stock + k.standby_temp + k.it_faulty + k.scrapped);
    const pctOf = (n) => `${((n / fleetDenom) * 100).toFixed(1)}%`;

    const ageBuckets = d.charts.age_buckets || [];
    const ageDenom = Math.max(1, ageBuckets.reduce((s, b) => s + (b.count || 0), 0));
    const ageColors = { '< 1 Yr': '#10B981', '1-2 Yrs': '#0EA5E9', '2-3 Yrs': '#F59E0B', '3+ Yrs': '#EF4444', 'No Date': '#CBD5E1' };
    const ageHasRisk = (k.aging_3plus || 0) > 0 || (k.warranty_expired || 0) > 0 || (k.avg_age_yrs || 0) >= 3;
    const valStr = k.total_asset_value > 0 ? `Value: $${Number(k.total_asset_value).toLocaleString()}` : `${k.permanent_assigned} permanent`;

    const accDenom = Math.max(1, k.storage_qty || 0);
    const accAvailPct = `${Math.round(((k.store_avail || 0) / accDenom) * 100)}%`;
    const accIssuedPct = `${Math.round(((k.store_issued || 0) / accDenom) * 100)}%`;

    const hoMatch = String(k.handover_checklist || '0/4').match(/(\d+)/);
    const hoDone = hoMatch ? parseInt(hoMatch[1], 10) : 0;
    const hoDots = [0, 1, 2, 3].map(i => `<span class="ho-dot ${i < hoDone ? 'done' : ''}"></span>`).join('');

    heroEl.innerHTML = `
      <div class="hero-card hero-fleet">
        <div class="hero-head">
          <div>
            <div class="hero-kicker">IT Assets Fleet</div>
            <div class="hero-main-row">
              <div class="hero-big-num" data-count-key="it_qty" data-count-to="${k.it_assets_qty}">${k.it_assets_qty}</div>
              <span class="hero-badge">${k.it_assets_records} records</span>
            </div>
            <div class="hero-sub">${valStr} · Total units: ${k.total_assets}</div>
          </div>
          ${buildHeroRing('fleet', k.utilization_pct, '#38BDF8', '#F8FAFC')}
        </div>
        <div class="seg-bar" title="Fleet Status Distribution">
          <div class="seg-fill" ${buildHeroFillStyle('fl_use', pctOf(k.it_in_use), 'background:#10B981;')}></div>
          <div class="seg-fill" ${buildHeroFillStyle('fl_stk', pctOf(k.it_in_stock), 'background:#38BDF8;')}></div>
          <div class="seg-fill" ${buildHeroFillStyle('fl_stb', pctOf(k.standby_temp), 'background:#A78BFA;')}></div>
          <div class="seg-fill" ${buildHeroFillStyle('fl_flt', pctOf(k.it_faulty), 'background:#FBBF24;')}></div>
          <div class="seg-fill" ${buildHeroFillStyle('fl_scr', pctOf(k.scrapped), 'background:#94A3B8;')}></div>
        </div>
        <div class="hero-chips">
          <button type="button" class="hero-chip" onclick="openKpiModal('it_in_use')"><span class="hero-chip-dot" style="background:#10B981;"></span>In Use ${k.it_in_use}</button>
          <button type="button" class="hero-chip" onclick="openKpiModal('it_in_stock')"><span class="hero-chip-dot" style="background:#38BDF8;"></span>Stock ${k.it_in_stock}</button>
          <button type="button" class="hero-chip" onclick="openKpiModal('standby')"><span class="hero-chip-dot" style="background:#A78BFA;"></span>Standby ${k.standby_temp}</button>
          <button type="button" class="hero-chip" onclick="openKpiModal('it_faulty')"><span class="hero-chip-dot" style="background:#FBBF24;"></span>Faulty ${k.it_faulty}</button>
          <button type="button" class="hero-chip" onclick="openKpiModal('scrapped')"><span class="hero-chip-dot" style="background:#94A3B8;"></span>Scrap ${k.scrapped}</button>
        </div>
      </div>

      <div class="hero-card ${ageHasRisk ? 'hero-age-warn' : 'hero-age-ok'}">
        <div class="hero-head">
          <div>
            <div class="hero-kicker" style="color:${ageHasRisk ? '#B45309' : '#047857'};">Asset Age &amp; Warranty</div>
            <div class="hero-main-row">
              <div class="hero-big-num" style="color:var(--navy-dark);"><span data-count-key="avg_age" data-count-to="${k.avg_age_yrs}" data-decimals="1">${k.avg_age_yrs}</span><span style="font-size:15px; font-weight:700; margin-left:3px;">yrs</span></div>
              <span class="hero-badge" style="background:${ageHasRisk ? '#FEF3C7' : '#D1FAE5'}; color:${ageHasRisk ? '#B45309' : '#047857'};">Oldest: ${k.oldest_age_yrs || 0}y</span>
            </div>
            <div class="hero-sub">3+ yrs refresh due: <strong>${k.aging_3plus || 0}</strong> · Scrap rate: ${k.scrap_rate_pct}%</div>
          </div>
          <button type="button" class="hero-chip" onclick="openKpiModal('age')" style="padding:6px 10px;">Age Matrix &rarr;</button>
        </div>
        <div>
          <div class="mini-meter-top" style="margin-bottom:5px;">
            <span style="color:var(--muted);">Hardware Age Split</span>
            <span style="color:var(--navy-dark);">${ageBuckets.filter(b => b.label !== 'No Date').reduce((s, b) => s + b.count, 0)} dated</span>
          </div>
          <div class="seg-bar" title="Age Distribution">
            ${ageBuckets.map((b, i) => `<div class="seg-fill" ${buildHeroFillStyle('age_' + i, `${((b.count / ageDenom) * 100).toFixed(1)}%`, `background:${ageColors[b.label] || '#94A3B8'};`)} title="${b.label}: ${b.count}"></div>`).join('')}
          </div>
        </div>
        <div class="hero-chips">
          <button type="button" class="hero-chip" onclick="openKpiModal('age_3plus')"><span class="hero-chip-dot" style="background:#EF4444;"></span>3+ Yrs ${k.aging_3plus || 0}</button>
          <button type="button" class="hero-chip" onclick="openKpiModal('warranty_valid')"><span class="hero-chip-dot" style="background:#10B981;"></span>Valid ${k.warranty_valid || 0}</button>
          <button type="button" class="hero-chip" onclick="openKpiModal('warranty_soon')"><span class="hero-chip-dot" style="background:#F59E0B;"></span>Soon ${k.warranty_soon || 0}</button>
          <button type="button" class="hero-chip" onclick="openKpiModal('warranty_expired')"><span class="hero-chip-dot" style="background:#EF4444;"></span>Expired ${k.warranty_expired || 0}</button>
        </div>
      </div>

      <div class="hero-card hero-acc">
        <div class="hero-head">
          <div>
            <div class="hero-kicker" style="color:#0369A1;">Accessories &amp; Lockers</div>
            <div class="hero-main-row">
              <div class="hero-big-num" style="color:var(--navy-dark);" data-count-key="acc_qty" data-count-to="${k.storage_qty}">${k.storage_qty}</div>
              <span class="hero-badge" style="background:#E0F2FE; color:#0369A1;">${k.storage_skus} SKUs</span>
            </div>
            <div class="hero-sub">Stock health: <strong>${k.stock_health_pct}%</strong> · Low stock: <strong style="color:${k.low_stock > 0 ? '#DC2626' : '#047857'};">${k.low_stock}</strong></div>
          </div>
          ${buildHeroRing('acc', k.stock_health_pct, k.low_stock > 0 ? '#F59E0B' : '#0EA5E9', '#0C4A6E')}
        </div>
        <div style="display:flex; flex-direction:column; gap:7px;">
          <div class="mini-meter">
            <div class="mini-meter-top"><span>Available in Lockers</span><span style="color:#047857;">${k.store_avail}</span></div>
            <div class="mini-meter-track"><div class="mini-meter-fill" ${buildHeroFillStyle('acc_av', accAvailPct, 'background:linear-gradient(90deg,#10B981,#0EA5E9);')}></div></div>
          </div>
          <div class="mini-meter">
            <div class="mini-meter-top"><span>Issued / Allocated</span><span style="color:#0284C7;">${k.store_issued}</span></div>
            <div class="mini-meter-track"><div class="mini-meter-fill" ${buildHeroFillStyle('acc_is', accIssuedPct, 'background:linear-gradient(90deg,#38BDF8,#6366F1);')}></div></div>
          </div>
        </div>
        <div class="hero-chips">
          <button type="button" class="hero-chip" onclick="openKpiModal('acc_total')"><span class="hero-chip-dot" style="background:#0284C7;"></span>All ${k.storage_qty}</button>
          <button type="button" class="hero-chip" onclick="openKpiModal('acc_avail')"><span class="hero-chip-dot" style="background:#10B981;"></span>Avail ${k.store_avail}</button>
          <button type="button" class="hero-chip" onclick="openKpiModal('acc_issued')"><span class="hero-chip-dot" style="background:#6366F1;"></span>Issued ${k.store_issued}</button>
          <button type="button" class="hero-chip" onclick="openKpiModal('low_stock')"><span class="hero-chip-dot" style="background:${k.low_stock > 0 ? '#EF4444' : '#10B981'};"></span>Low ${k.low_stock}</button>
        </div>
      </div>

      <div class="hero-card hero-gov">
        <div class="hero-head">
          <div>
            <div class="hero-kicker" style="color:#6D28D9;">Audit &amp; Governance</div>
            <div class="hero-main-row">
              <div class="hero-big-num" style="color:var(--navy-dark);"><span data-count-key="audit_due" data-count-to="${k.combined_ver_due}">${k.combined_ver_due}</span><span style="font-size:13.5px; font-weight:700; color:var(--muted); margin-left:4px;">due</span></div>
              <span class="hero-badge" style="background:#EDE9FE; color:#6D28D9;">Today ${k.audit_today_pct}%</span>
            </div>
            <div class="hero-sub">IT due: ${k.verification_due} · Acc due: ${k.acc_ver_due}</div>
          </div>
          ${buildHeroRing('gov', k.verified_pct, '#8B5CF6', '#4C1D95')}
        </div>
        <div style="display:flex; align-items:center; justify-content:space-between; gap:8px; padding:7px 10px; border-radius:10px; background:rgba(255,255,255,0.68); border:1px solid rgba(109,40,217,0.12); position:relative; z-index:1;">
          <div>
            <div style="font-size:10.5px; font-weight:700; color:var(--muted); text-transform:uppercase;">Last Handover</div>
            <div style="font-size:12.5px; font-weight:800; color:var(--navy-dark);">${k.last_handover_date}</div>
          </div>
          <div style="display:flex; flex-direction:column; align-items:flex-end; gap:4px;">
            <div class="ho-dots" title="Handover checklist ${k.handover_checklist}">${hoDots}</div>
            <span style="font-size:10.5px; font-weight:700; color:${k.missing_damaged > 0 ? '#DC2626' : '#6D28D9'};">${k.handover_checklist} · Inc: ${k.missing_damaged}</span>
          </div>
        </div>
        <div class="hero-chips">
          <button type="button" class="hero-chip" onclick="openKpiModal('ver_due')"><span class="hero-chip-dot" style="background:${k.combined_ver_due > 0 ? '#F59E0B' : '#10B981'};"></span>Audit Due ${k.combined_ver_due}</button>
          <button type="button" class="hero-chip" onclick="switchTab('approvals')"><span class="hero-chip-dot" style="background:${k.pending_approvals > 0 ? '#EF4444' : '#10B981'};"></span>Approvals ${k.pending_approvals}</button>
          <button type="button" class="hero-chip" onclick="openKpiModal('handover')"><span class="hero-chip-dot" style="background:#8B5CF6;"></span>Handovers</button>
          <button type="button" class="hero-chip" onclick="openKpiModal('incidents')"><span class="hero-chip-dot" style="background:${k.missing_damaged > 0 ? '#EF4444' : '#10B981'};"></span>Incidents ${k.missing_damaged}</button>
        </div>
      </div>
    `;
    animateHeroVisuals(heroEl);
  }

  const utilPct = Math.round(Number(k.utilization_pct) || 0);
  const verPct = Math.round(Number(k.verified_pct) || 0);
  const stkPct = Math.round(Number(k.stock_health_pct) || 0);
  const healthAvg = Math.round((utilPct + verPct + stkPct) / 3);
  renderApex('apex-radial', {
    chart: { type: 'radialBar', height: 275 },
    series: [utilPct, verPct, stkPct],
    labels: ['Utilization', 'Verified', 'Stock Health'],
    colors: ['#2563EB', '#10B981', '#8B5CF6'],
    stroke: { lineCap: 'round' },
    grid: { padding: { top: -8, bottom: -4, left: -8, right: -8 } },
    plotOptions: {
      radialBar: {
        offsetY: -8,
        hollow: { size: '45%', background: '#F8FAFC' },
        track: { background: '#EEF2F6', strokeWidth: '94%', margin: 6 },
        dataLabels: {
          name: { show: true, fontSize: '12px', fontWeight: 700, color: '#64748B', offsetY: -6 },
          value: { show: true, fontSize: '20px', fontWeight: 800, color: '#0F172A', offsetY: 4, formatter: (val) => `${Math.round(val)}%` },
          total: {
            show: true,
            label: 'Health Avg',
            fontSize: '11px',
            fontWeight: 700,
            color: '#64748B',
            formatter: () => `${healthAvg}%`
          }
        }
      }
    },
    legend: {
      show: true,
      position: 'bottom',
      fontSize: '11.5px',
      fontWeight: 600,
      offsetY: -4,
      markers: { size: 6 },
      formatter: (seriesName, opts) => {
        const vals = [utilPct, verPct, stkPct];
        return `${seriesName}: ${vals[opts.seriesIndex] ?? 0}%`;
      }
    }
  });

  const ivDays = k.audit_interval_days || 7;
  const ivLabel = k.audit_interval_label || `${ivDays} Day${ivDays === 1 ? '' : 's'}`;
  const actTitle = document.getElementById('apex-activity-title');
  const actSub = document.getElementById('apex-activity-sub');
  if (actTitle) actTitle.textContent = `${ivDays}-Day Activity & Audit Trend`;
  if (actSub) actSub.textContent = `Audit interval: ${ivLabel} · Logged activity & audit trend`;

  const trendPts = d.charts.activity_trend || [];
  const brandCol = state.brand.brand_color || '#2563EB';
  renderApex('apex-activity', {
    chart: {
      type: 'area',
      height: 275,
      toolbar: { show: false },
      dropShadow: { enabled: true, top: 5, left: 0, blur: 7, color: brandCol, opacity: 0.2 }
    },
    series: [{ name: 'Events', data: trendPts.map(x => x.count) }],
    xaxis: {
      categories: trendPts.map(x => x.date),
      tickAmount: trendPts.length > 14 ? 10 : undefined,
      axisBorder: { show: false },
      axisTicks: { show: false },
      labels: { rotate: 0, style: { fontSize: '11px', colors: '#64748B' } }
    },
    yaxis: { min: 0, forceNiceScale: true, labels: { formatter: (v) => Math.round(v), style: { colors: '#64748B', fontSize: '11px' } } },
    stroke: { curve: 'smooth', width: 3 },
    colors: [brandCol],
    markers: { size: trendPts.length <= 14 ? 4 : 3, colors: [brandCol], strokeColors: '#ffffff', strokeWidth: 2, hover: { size: 6 } },
    fill: {
      type: 'gradient',
      gradient: { shadeIntensity: 1, opacityFrom: 0.48, opacityTo: 0.04, stops: [0, 90, 100] }
    },
    tooltip: { theme: 'light' },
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

  const ageBuckets = d.charts.age_buckets || [];
  renderApex('apex-age', {
    chart: { type: 'bar', height: 250, toolbar: { show: false } },
    series: [{ name: 'Units', data: ageBuckets.map(b => b.count) }],
    xaxis: { categories: ageBuckets.map(b => b.label) },
    plotOptions: { bar: { distributed: true, borderRadius: 6, columnWidth: '52%' } },
    colors: ['#10B981', '#0EA5E9', '#F59E0B', '#EF4444', '#94A3B8'],
    legend: { show: false },
    dataLabels: { enabled: true }
  });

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
  }).join('') || '<tr><td colspan="5" style="text-align:center;color:var(--muted)">No active standby assets</td></tr>';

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
  } else if (kind === 'standby' || kind === 'standby_overdue') {
    const isOver = kind === 'standby_overdue';
    title = isOver ? 'Overdue Standby Assets' : 'Active Standby Assets';
    cols = ['Asset ID', 'Category', 'Item', 'Serial No.', 'Assign Type', 'Issued To', 'Issued Date', 'Return Due'];
    rows = assets
      .filter(a => a.listed_in === 'Standby' && (!isOver || (a.due_days_left !== null && a.due_days_left < 0)))
      .map(a => [`<a href="javascript:void(0)" onclick="closeModal('kpi-detail-modal'); openTimeline(${a.id})" style="color:var(--brand);font-weight:700;">${a.asset_id}</a>`, a.category || '', a.item_description || '', a.serial_number || '—', statusBadge(a.status), a.assigned_to || '—', a.issued_date || '—', a.expected_return || '—']);
    sub = `${rows.length} ${isOver ? 'overdue' : 'active'} standby asset(s)`;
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
  } else if (kind === 'age' || kind === 'age_3plus') {
    const only3Plus = kind === 'age_3plus';
    title = only3Plus ? 'Assets Aged 3+ Years (Refresh Candidates)' : 'Asset Age & Lifecycle Breakdown';
    cols = ['Asset ID', 'Category', 'Item', 'Purchase Date', 'Age', 'Warranty', 'Status', 'Location'];
    const nowMs = Date.now();
    const calcAgeYrs = (a) => {
      if (!a.purchase_date) return null;
      const dt = new Date(a.purchase_date.slice(0, 10));
      return isNaN(dt.getTime()) ? null : Math.max(0, (nowMs - dt.getTime()) / (365.25 * 86400000));
    };
    rows = assets
      .filter(a => a.status !== 'Scrap' && (!only3Plus || ((calcAgeYrs(a) ?? -1) >= 3.0)))
      .map(a => {
        const yrs = calcAgeYrs(a);
        let ageBadge = '<span class="badge b-gray">Not Set</span>';
        if (yrs !== null) {
          const lbl = yrs < 1 ? `${Math.max(1, Math.round(yrs * 12))} mos` : `${yrs.toFixed(1)} yrs`;
          const cls = yrs >= 3 ? 'b-red' : (yrs >= 2 ? 'b-amber' : (yrs >= 1 ? 'b-blue' : 'b-green'));
          ageBadge = `<span class="badge ${cls}">${lbl}</span>`;
        }
        const wBadge = a.warranty_status ? statusBadge(a.warranty_status) : '<span class="badge b-gray">Unset</span>';
        return [`<a href="javascript:void(0)" onclick="closeModal('kpi-detail-modal'); openTimeline(${a.id})" style="color:var(--brand);font-weight:700;">${a.asset_id}</a>`, a.category || '', a.item_description || '', a.purchase_date || 'Not Set', ageBadge, wBadge, statusBadge(a.status), a.location || '—'];
      });
    sub = `${rows.length} ${only3Plus ? 'assets aged 3+ years' : 'active assets'}`;
  } else if (kind === 'warranty' || kind === 'warranty_valid' || kind === 'warranty_soon' || kind === 'warranty_expired') {
    const wTitles = {
      warranty: 'Warranty Alerts (Expiring Soon & Expired)',
      warranty_valid: 'Valid Warranty Assets',
      warranty_soon: 'Warranty Expiring Soon (Within 30 Days)',
      warranty_expired: 'Expired Warranty Assets',
    };
    title = wTitles[kind];
    cols = ['Asset ID', 'Category', 'Item', 'Vendor', 'Warranty End', 'Warranty Status', 'Location'];
    const matchWarranty = (a) => {
      if (kind === 'warranty_valid') return a.warranty_status === 'Valid';
      if (kind === 'warranty_soon') return a.warranty_status === 'Expiring Soon';
      if (kind === 'warranty_expired') return a.warranty_status === 'Expired';
      return a.warranty_status === 'Expiring Soon' || a.warranty_status === 'Expired';
    };
    rows = assets.filter(a => a.status !== 'Scrap' && matchWarranty(a)).map(a => [
      `<a href="javascript:void(0)" onclick="closeModal('kpi-detail-modal'); openTimeline(${a.id})" style="color:var(--brand);font-weight:700;">${a.asset_id}</a>`,
      a.category || '', a.item_description || '', a.amc_vendor || '—', a.warranty_end || 'Not Set',
      a.warranty_status ? statusBadge(a.warranty_status) : '<span class="badge b-gray">Unset</span>', a.location || '—'
    ]);
    sub = `${rows.length} matching asset(s)`;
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
