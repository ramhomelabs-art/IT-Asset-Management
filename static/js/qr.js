// ── QR / Barcode Labels & Scanner Audit ────────────────────────────────────
let qrModalItems = [];
let auditCamStream = null;
let auditCamTimer = null;

function _code39Svg(text) {
  const map = {
    '0':'nnnwwnwnn','1':'wnnwnnnnw','2':'nnwwnnnnw','3':'wnwwnnnnn','4':'nnnwwnnnw','5':'wnnwwnnnn',
    '6':'nnwwwnnnn','7':'nnnwnnwnw','8':'wnnwnnwnn','9':'nnwwnnwnn','A':'wnnnnwnnw','B':'nnwnnwnnw',
    'C':'wnwnnwnnn','D':'nnnnwwnnw','E':'wnnnwwnnn','F':'nnwnwwnnn','G':'nnnnnwwnw','H':'wnnnnwwnn',
    'I':'nnwnnwwnn','J':'nnnnwwwnn','K':'wnnnnnnww','L':'nnwnnnnww','M':'wnwnnnnwn','N':'nnnnwnnww',
    'O':'wnnnwnnwn','P':'nnwnwnnwn','Q':'nnnnnnwww','R':'wnnnnnwwn','S':'nnwnnnwwn','T':'nnnnwnwwn',
    'U':'wwnnnnnnw','V':'nwwnnnnnw','W':'wwwnnnnnn','X':'nwnnwnnnw','Y':'wwnnwnnnn','Z':'nwwnwnnnn',
    '-':'nwnnnnwnw','.':'wwnnnnwnn',' ':'nwwnnnwnn','*':'nwnnwnwnn','$':'nwnwnwnnn','/':'nwnwnnnwn','+':'nwnnnwnwn','%':'nnnwnwnwn'
  };
  const clean = ('*' + String(text || 'ASSET').toUpperCase().replace(/[^0-9A-Z\-. $/+%]/g, '-') + '*');
  let x = 0;
  const rects = [];
  for (const ch of clean) {
    const pat = map[ch] || map['-'];
    for (let i = 0; i < 9; i++) {
      const w = pat[i] === 'w' ? 3 : 1;
      if (i % 2 === 0) rects.push(`<rect x="${x}" y="0" width="${w}" height="32" fill="#0F172A"/>`);
      x += w;
    }
    x += 1;
  }
  return `<svg viewBox="0 0 ${x} 32" style="width:100%; max-width:190px; height:32px;" xmlns="http://www.w3.org/2000/svg">${rects.join('')}</svg>`;
}

function openQrLabelModal(items) {
  qrModalItems = items || [];
  const grid = document.getElementById('qr-labels-grid');
  if (!grid) return;
  const esc = v => String(v || '').replace(/&/g, '&amp;').replace(/</g, '&lt;');
  grid.innerHTML = qrModalItems.map((it, idx) => `
    <div class="qr-sticker" style="border:1.5px dashed #94A3B8; border-radius:10px; padding:12px; background:#fff; color:#0F172A; display:flex; gap:12px; align-items:center;">
      <div id="qr-box-${idx}" style="width:88px; height:88px; flex-shrink:0; display:grid; place-items:center;"></div>
      <div style="min-width:0; flex:1; font-size:11.5px; line-height:1.45;">
        <div style="font-size:14px; font-weight:800; color:#0F172A;">${esc(it.code)}</div>
        <div style="font-weight:600;">${esc(it.title)}</div>
        <div style="color:#475569;">SN: ${esc(it.serial || '—')}</div>
        <div style="color:#475569;">Loc: ${esc(it.location || '—')}</div>
        <div style="margin-top:4px;">${_code39Svg(it.code)}</div>
      </div>
    </div>`).join('') || '<div style="color:var(--muted);">No items selected</div>';

  openModal('qr-label-modal');

  qrModalItems.forEach((it, idx) => {
    const box = document.getElementById(`qr-box-${idx}`);
    if (!box) return;
    box.innerHTML = '';
    if (typeof QRCode !== 'undefined') {
      new QRCode(box, { text: it.qrValue || it.code, width: 86, height: 86, correctLevel: QRCode.CorrectLevel.M });
    } else {
      box.innerHTML = `<div style="font-size:10px; text-align:center; color:#64748B;">Barcode Only<br><strong>${esc(it.code)}</strong></div>`;
    }
  });
}

function openAssetQr(assetId) {
  const a = (state.assets || []).find(x => x.id === assetId);
  if (!a) return;
  openQrLabelModal([{
    code: a.asset_id,
    qrValue: `ASSET:${a.asset_id}`,
    title: `${a.category || ''} - ${a.item_description || a.make_model || ''}`.trim(),
    serial: a.serial_number,
    location: `${a.site || ''} ${a.location || ''}`.trim()
  }]);
}

function bulkPrintAssetQr() {
  const selected = typeof getSelectedAssetRows === 'function' ? getSelectedAssetRows() : [];
  if (!selected.length) return uiAlert('Select at least 1 IT Asset first.', { title: 'No Selection', tone: 'warn' });
  openQrLabelModal(selected.map(a => ({
    code: a.asset_id,
    qrValue: `ASSET:${a.asset_id}`,
    title: `${a.category || ''} - ${a.item_description || a.make_model || ''}`.trim(),
    serial: a.serial_number,
    location: `${a.site || ''} ${a.location || ''}`.trim()
  })));
}

async function openAccQr(itemId) {
  const s = (state.storage || []).find(x => x.id === itemId);
  if (!s) return;
  try {
    const d = (activeAccUnitsData && activeAccUnitsData.item?.id === itemId) ? activeAccUnitsData : await api(`/api/storage/${itemId}/units`);
    const units = d.units || [];
    if (units.length) {
      openQrLabelModal(units.map((u, idx) => ({
        code: u.asset_id || `${s.storage_id}-${idx + 1}`,
        qrValue: `ACC:${u.asset_id || s.storage_id}`,
        title: `${s.storage_id} - ${s.item_description || s.category || ''}${u.make_model ? ' (' + u.make_model + ')' : ''}`,
        serial: u.serial_number || s.serial_number,
        location: `${s.site || ''} ${s.location || ''}`.trim()
      })));
      return;
    }
  } catch (_) {}
  const code = s.asset_id || s.storage_id;
  openQrLabelModal([{
    code,
    qrValue: `ACC:${s.storage_id}`,
    title: `${s.storage_id} - ${s.item_description || s.category || ''}`,
    serial: s.serial_number,
    location: `${s.site || ''} ${s.location || ''}`.trim()
  }]);
}

function openUnitQr(itemId, unitId) {
  const d = activeAccUnitsData;
  const s = (d && d.item?.id === itemId) ? d.item : (state.storage || []).find(x => x.id === itemId);
  const u = (d?.units || []).find(x => x.id === unitId);
  if (!s || !u) return;
  const code = u.asset_id || `${s.storage_id}-${unitId}`;
  openQrLabelModal([{
    code,
    qrValue: `ACC:${code}`,
    title: `${s.storage_id} - ${s.item_description || s.category || ''}${u.make_model ? ' (' + u.make_model + ')' : ''}`,
    serial: u.serial_number,
    location: `${s.site || ''} ${s.location || ''}`.trim()
  }]);
}

function printQrLabels() {
  const grid = document.getElementById('qr-labels-grid');
  if (!grid) return;
  const w = window.open('', '_blank', 'width=900,height=700');
  if (!w) return uiAlert('Allow popups to print labels.', { title: 'Popup Blocked', tone: 'warn' });
  w.document.write(`<!doctype html><html><head><title>QR & Barcode Labels</title><style>
    body { font-family: 'Segoe UI', system-ui, sans-serif; margin: 16px; }
    .grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 12px; }
    .qr-sticker { break-inside: avoid; page-break-inside: avoid; }
    @media print { body { margin: 8px; } }
  </style></head><body><div class="grid">${grid.innerHTML}</div><script>window.onload=function(){setTimeout(function(){window.print();},250);};<\/script></body></html>`);
  w.document.close();
}

async function submitAuditScan(codeOverride = null) {
  const inp = document.getElementById('audit-scan-input');
  const resEl = document.getElementById('audit-scan-result');
  const code = (codeOverride !== null ? codeOverride : (inp ? inp.value : '')).trim();
  if (!code) return;
  try {
    const d = await api('/api/audit/scan', { method: 'POST', body: JSON.stringify({ code }) });
    if (resEl) {
      resEl.className = 'badge b-green';
      resEl.textContent = `Verified: ${d.label}`;
      resEl.classList.remove('hidden');
    }
    toast(`Scanned & Verified: ${d.code}`);
    if (inp && codeOverride === null) { inp.value = ''; inp.focus(); }
    await Promise.all([loadAudit(), loadAssets(), loadStorage(), loadDashboard(), loadAlerts()]);
  } catch (e) {
    if (resEl) {
      resEl.className = 'badge b-red';
      resEl.textContent = e.message;
      resEl.classList.remove('hidden');
    }
    toast(e.message);
  }
}

async function toggleAuditCamera() {
  const vid = document.getElementById('audit-cam-video');
  const btn = document.getElementById('audit-cam-btn');
  if (auditCamStream) {
    if (auditCamTimer) { clearInterval(auditCamTimer); auditCamTimer = null; }
    auditCamStream.getTracks().forEach(t => t.stop());
    auditCamStream = null;
    if (vid) { vid.srcObject = null; vid.classList.add('hidden'); }
    if (btn) btn.textContent = 'Camera Scan';
    return;
  }
  if (!('BarcodeDetector' in window)) {
    return uiAlert('Live camera barcode scanning requires Chrome/Edge with BarcodeDetector support. You can still use a USB barcode/QR scanner or type the ID in the Scan box.', { title: 'Camera Scanner Unsupported', tone: 'info' });
  }
  try {
    auditCamStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'environment' } });
    vid.srcObject = auditCamStream;
    await vid.play();
    vid.classList.remove('hidden');
    if (btn) btn.textContent = 'Stop Camera';
    const detector = new BarcodeDetector({ formats: ['qr_code', 'code_128', 'code_39', 'ean_13'] });
    let lastCode = '', lastAt = 0;
    auditCamTimer = setInterval(async () => {
      if (!vid || vid.readyState < 2) return;
      try {
        const codes = await detector.detect(vid);
        if (codes.length) {
          const val = (codes[0].rawValue || '').trim();
          const now = Date.now();
          if (val && (val !== lastCode || now - lastAt > 3000)) {
            lastCode = val; lastAt = now;
            await submitAuditScan(val);
          }
        }
      } catch (_) {}
    }, 500);
  } catch (e) {
    uiAlert('Could not access camera: ' + e.message, { title: 'Camera Error', tone: 'error' });
  }
}
