const $ = (s, r = document) => r.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
let timers = [];
const every = (fn, ms) => { fn(); timers.push(setInterval(fn, ms)); };

async function api(url, opts) {
  const r = await fetch(url, opts);
  let j = null; try { j = await r.json(); } catch (e) {}
  if (!r.ok) throw new Error((j && (typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail))) || r.statusText);
  return j;
}
const jsonOpts = (method, body) => ({ method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body) });
function toast(msg, bad) { const t = $('#toast'); t.textContent = msg; t.className = 'toast' + (bad ? ' bad' : ''); clearTimeout(t._h); t._h = setTimeout(() => t.classList.add('hide'), 3500); }

const fmt = t => t ? new Date(t).toLocaleString('en-IN', {timeZone: 'Asia/Kolkata', day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', hour12: true}) : '—';
const fmtT = t => t ? new Date(t).toLocaleTimeString('en-IN', {timeZone: 'Asia/Kolkata', hour: '2-digit', minute: '2-digit', hour12: true}) : '—';
const mins = (a, b) => (a && b) ? Math.round((new Date(b) - new Date(a)) / 60000) : null;
const dur = m => m == null ? '—' : m < 60 ? m + ' min' : Math.floor(m / 60) + ' h ' + (m % 60) + ' m';
const plateChip = (p, big) => p ? `<span class="plate${big ? ' big' : ''}">${esc(p)}</span>` : '<span class="tag bad">unread</span>';
const statusTag = v => { const m = {open: ['Inside', 'blue'], closed: ['Left', 'ok'], stale: ['Stale', 'warn'], orphan_exit: ['Exit only', 'warn']}[v.status] || [v.status, '']; return `<span class="tag ${m[1]}">${m[0]}</span>` + (v.needs_review ? ' <span class="tag warn">review</span>' : '') + (v.source === 'upload' ? ' <span class="tag">test</span>' : ''); };
const snapOf = v => v.entry_snapshot || v.exit_snapshot;
const thumb = v => snapOf(v) ? `<img class="th" loading="lazy" src="${snapOf(v)}">` : '<div class="th" style="width:64px"></div>';

function vehiclesTable(rows, {inside} = {}) {
  if (!rows.length) return '<div class="empty">No vehicles yet.</div>';
  return `<table><tr><th></th><th>Plate</th><th>Entry</th><th>Exit</th><th>${inside ? 'Inside for' : 'Duration'}</th><th>Status</th></tr>` +
    rows.map(v => `<tr class="click" data-id="${v.id}"><td>${thumb(v)}</td><td>${plateChip(v.plate)} <span class="mut">${esc(v.vehicle_type || '')}</span></td>
      <td>${fmt(v.entry_time)}</td><td>${fmt(v.exit_time)}</td>
      <td>${inside ? dur(mins(v.entry_time, new Date().toISOString())) : dur(mins(v.entry_time, v.exit_time))}</td><td>${statusTag(v)}</td></tr>`).join('') + '</table>';
}
function wireRows(root) { root.querySelectorAll('tr.click').forEach(tr => tr.onclick = () => openDrawer(+tr.dataset.id)); }

/* ---------------- drawer ---------------- */
async function openDrawer(id) {
  const {visit: v, events} = await api('/api/visits/' + id);
  const d = $('#drawer');
  d.innerHTML = `<div class="row" style="align-items:center"><h2 style="margin:0">Vehicle #${v.id}</h2><button class="right" id="dx">Close</button></div>
    <p>${plateChip(v.plate, true)} ${statusTag(v)}</p>
    <div class="kv"><div>Entry</div><div>${fmt(v.entry_time)}</div><div>Exit</div><div>${fmt(v.exit_time)}</div>
      <div>Time inside</div><div>${dur(mins(v.entry_time, v.exit_time || (v.status === 'open' ? new Date().toISOString() : null)))}</div>
      <div>Type</div><div>${esc(v.vehicle_type || '—')}</div><div>Confidence</div><div>${v.confidence ?? '—'}</div><div>Source</div><div>${v.source === 'upload' ? 'Test upload' : 'Camera'}</div></div>
    <label>Correct the plate</label><div class="row" style="margin-bottom:14px"><input id="fixIn" value="${esc(v.plate || '')}" placeholder="MH12AB1234"><button class="pri" id="fixBtn">Save</button></div>
    ${v.entry_snapshot ? `<label>Entry snapshot</label><img src="${v.entry_snapshot}">` : ''}${v.entry_plate_crop ? `<img src="${v.entry_plate_crop}" style="max-width:260px">` : ''}
    ${v.exit_snapshot ? `<label>Exit snapshot</label><img src="${v.exit_snapshot}">` : ''}${v.exit_plate_crop ? `<img src="${v.exit_plate_crop}" style="max-width:260px">` : ''}
    <label>Events</label>${events.map(e => `<div class="mut">${fmt(e.ts)} · ${e.direction} · ${esc(e.plate || 'unread')}${e.camera_id ? ' · camera ' + e.camera_id : ''}</div>`).join('')}`;
  $('#drawerBg').classList.remove('hide'); d.classList.remove('hide');
  const close = () => { d.classList.add('hide'); $('#drawerBg').classList.add('hide'); };
  $('#dx').onclick = close; $('#drawerBg').onclick = close;
  $('#fixBtn').onclick = async () => {
    try { await api('/api/visits/' + id, jsonOpts('PATCH', {plate: $('#fixIn').value})); toast('Plate saved'); close(); route(); refreshBadge(); }
    catch (e) { toast(e.message, true); }
  };
}

/* ---------------- dashboard ---------------- */
function hourlyChart(h) {
  const W = 640, H = 190, pl = 24, pb = 20, max = Math.max(3, ...h.map(x => Math.max(x.entry, x.exit)));
  const bw = (W - pl) / 24, y = v => H - pb - (v / max) * (H - pb - 10);
  let s = `<svg class="chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none">`;
  for (let i = 0; i <= 3; i++) { const v = Math.round(max * i / 3), yy = y(v); s += `<line x1="${pl}" x2="${W}" y1="${yy}" y2="${yy}" stroke="#E6DDCB"/><text x="0" y="${yy + 3}">${v}</text>`; }
  h.forEach((x, i) => {
    const x0 = pl + i * bw + 2, w = (bw - 4) / 2;
    s += `<rect x="${x0}" y="${y(x.entry)}" width="${w}" height="${H - pb - y(x.entry)}" rx="2" fill="#2F6F5E"><title>${i}:00 entries ${x.entry}</title></rect>`;
    s += `<rect x="${x0 + w}" y="${y(x.exit)}" width="${w}" height="${H - pb - y(x.exit)}" rx="2" fill="#C9A24A"><title>${i}:00 exits ${x.exit}</title></rect>`;
    if (i % 3 === 0) s += `<text x="${x0}" y="${H - 5}">${i}h</text>`;
  });
  return s + '</svg><div class="legend"><span><i style="background:#2F6F5E"></i>Entries</span><span><i style="background:#C9A24A"></i>Exits</span></div>';
}
function pageDashboard(el) {
  el.innerHTML = `<div class="row" style="align-items:center"><div><h1>Dashboard</h1><p class="sub" id="today"></p></div>
    <select id="src" class="right"><option value="all">All data</option><option value="camera">Live cameras only</option><option value="upload">Test uploads only</option></select></div>
    <div class="grid g5" id="kpis"></div><div class="grid g2" style="margin-top:18px">
    <div><div class="card"><h2>Vehicles inside now</h2><div id="inside"></div></div><div class="card"><h2>Entries and exits today, by hour</h2><div id="chart"></div></div></div>
    <div><div class="card"><h2>Recent activity</h2><div id="feed" class="feed"></div></div><div class="card"><h2>Cameras</h2><div id="camchips"></div></div></div></div>`;
  $('#today').textContent = new Date().toLocaleDateString('en-IN', {timeZone: 'Asia/Kolkata', weekday: 'long', day: 'numeric', month: 'long', year: 'numeric'});
  const load = async () => {
    const d = await api('/api/dashboard?source=' + $('#src').value);
    $('#kpis').innerHTML = [['Inside now', d.inside_now.length, 'acc'], ['Entries today', d.entries_today, ''], ['Exits today', d.exits_today, ''],
      ['Avg time in service', d.avg_minutes == null ? '—' : dur(d.avg_minutes), ''], ['Needs review', d.needs_review, d.needs_review ? 'warn' : '']]
      .map(k => `<div class="card kpi ${k[2]}"><div class="n">${k[1]}</div><div class="l">${k[0]}</div></div>`).join('');
    $('#inside').innerHTML = vehiclesTable(d.inside_now, {inside: true}); wireRows($('#inside'));
    $('#chart').innerHTML = hourlyChart(d.hourly);
    $('#feed').innerHTML = d.recent.length ? d.recent.map(e => `<div class="it">${e.snapshot_path ? `<img src="${e.snapshot_path}">` : ''}<div>${plateChip(e.plate)}
      <div class="mut">${e.direction === 'entry' ? '↘ Entered' : '↗ Left'} · ${fmtT(e.ts)}${e.source === 'upload' ? ' · test' : ''}</div></div></div>`).join('') : '<div class="empty">No activity yet.</div>';
    $('#camchips').innerHTML = d.cameras.length ? d.cameras.map(c => `<div style="margin:6px 0"><span class="dot ${c.runtime.status}"></span><b>${esc(c.name)}</b> <span class="mut">${c.direction} · ${c.detect ? c.runtime.status : 'detection off'}</span></div>`).join('')
      : '<div class="empty">No cameras yet. <a href="#/cameras">Add one</a></div>';
  };
  $('#src').onchange = load; every(load, 8000);
}

/* ---------------- vehicles ---------------- */
function pageVehicles(el) {
  el.innerHTML = `<h1>Vehicles</h1><p class="sub">Every vehicle that entered or left. Click a row for details and to correct a plate.</p>
    <div class="card"><div class="row"><div><label>Search plate</label><input id="q" placeholder="MH12"></div>
    <div><label>From</label><input type="date" id="df"></div><div><label>To</label><input type="date" id="dt"></div>
    <div><label>Status</label><select id="st"><option value="">All</option><option value="open">Inside</option><option value="closed">Left</option><option value="stale">Stale</option><option value="orphan_exit">Exit only</option></select></div>
    <div><label>Source</label><select id="so"><option value="all">All</option><option value="camera">Cameras</option><option value="upload">Test uploads</option></select></div>
    <a class="right" id="csv"><button>Export CSV</button></a></div></div><div class="card" id="tbl"></div>`;
  const qs = () => new URLSearchParams({q: $('#q').value, status: $('#st').value, source: $('#so').value, date_from: $('#df').value, date_to: $('#dt').value}).toString();
  const load = async () => { $('#csv').href = '/api/visits.csv?' + qs(); const v = await api('/api/visits?limit=500&' + qs()); $('#tbl').innerHTML = vehiclesTable(v); wireRows($('#tbl')); };
  ['q', 'df', 'dt', 'st', 'so'].forEach(i => $('#' + i).oninput = load); load();
}

/* ---------------- upload & test ---------------- */
function pageUpload(el) {
  let picked = [];
  el.innerHTML = `<h1>Upload &amp; Test</h1><p class="sub">Test the plate reader with photos. Several photos of one vehicle are read together.</p>
    <div class="card"><div id="drop">Drop vehicle photos <b>or one video</b> here, or click to choose<br><small>Photos in one batch are treated as one vehicle. A video is scanned for the clearest plate frames.</small></div>
    <input type="file" id="files" accept="image/*,video/*" multiple class="hide"><div id="thumbs"></div>
    <div class="row" style="margin-top:14px"><div><label>Direction</label><select id="dir"><option value="entry">Entry</option><option value="exit">Exit</option></select></div>
    <div><label>Time (blank = photo time, else now)</label><input type="datetime-local" id="ts"></div>
    <div><label>Vehicle type</label><select id="vt"><option value="">Not set</option><option>car</option><option>bike</option><option>bus</option><option>truck</option></select></div>
    <button class="pri" id="go" disabled>Process</button><button class="danger right" id="clr">Clear test data</button></div></div>
    <div id="out"></div><div class="card"><h2>Recent vehicles</h2><div id="recent"></div></div>`;
  const recent = async () => { const v = await api('/api/visits?limit=20'); $('#recent').innerHTML = vehiclesTable(v); wireRows($('#recent')); };
  const isVideo = f => f.type.startsWith('video/') || /\.(mp4|avi|mov|mkv|webm|m4v|wmv|mpe?g)$/i.test(f.name);
  const setFiles = fl => {
    const all = [...fl], vid = all.find(isVideo);
    picked = vid ? [vid] : all.filter(f => f.type.startsWith('image/'));     // one video, or any number of photos
    $('#go').disabled = !picked.length; $('#go').textContent = vid ? 'Process video' : 'Process'; $('#thumbs').innerHTML = '';
    picked.forEach(f => { if (isVideo(f)) { const v = document.createElement('video'); v.src = URL.createObjectURL(f); v.muted = true; v.controls = true; v.style.height = '120px'; v.style.borderRadius = '8px'; $('#thumbs').append(v); }
      else { const i = new Image(); i.src = URL.createObjectURL(f); $('#thumbs').append(i); } });
    if (all.length > 1 && vid) toast('Only one video is processed at a time');
  };
  const drop = $('#drop'), fi = $('#files');
  drop.onclick = () => fi.click(); fi.onchange = () => setFiles(fi.files);
  ['dragover', 'dragenter'].forEach(e => drop.addEventListener(e, ev => { ev.preventDefault(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach(e => drop.addEventListener(e, ev => { ev.preventDefault(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', ev => setFiles(ev.dataTransfer.files));
  $('#clr').onclick = async () => { if (!confirm('Delete all records created from uploads?')) return; const j = await api('/api/test-data', {method: 'DELETE'}); toast('Deleted ' + j.deleted_visits + ' test records'); recent(); refreshBadge(); };
  $('#go').onclick = async () => {
    const video = isVideo(picked[0]), fd = new FormData();
    if (video) fd.append('file', picked[0]); else picked.forEach(f => fd.append('files', f));
    fd.append('direction', $('#dir').value); fd.append('timestamp', $('#ts').value); fd.append('vehicle_type', $('#vt').value);
    $('#go').disabled = true; $('#go').textContent = video ? 'Uploading…' : 'Reading…'; $('#out').innerHTML = '';
    try {
      if (!video) show(await api('/api/upload', {method: 'POST', body: fd}));
      else {
        const {job_id} = await api('/api/upload-video', {method: 'POST', body: fd});
        for (;;) {
          const j = await api('/api/jobs/' + job_id);
          if (j.status === 'error') throw new Error(j.error);
          if (j.status === 'done') { showVideo(j.result); break; }
          const pct = j.total ? Math.min(99, Math.round(100 * j.done / j.total)) : 0;
          $('#go').textContent = pct + '%';
          $('#out').innerHTML = `<div class="card"><b>${esc(j.stage)}</b> <span class="mut">${j.done}/${j.total} frames</span>
            <div style="height:8px;background:var(--soft);border-radius:6px;margin-top:10px;overflow:hidden"><div style="height:100%;width:${pct}%;background:var(--acc)"></div></div>
            <p class="mut" style="margin-bottom:0">Long videos take a few minutes on CPU. You can leave this page open.</p></div>`;
          await new Promise(r => setTimeout(r, 1000));
        }
      }
      recent(); refreshBadge();
    } catch (e) { $('#out').innerHTML = `<div class="card"><span class="tag bad">Error</span> ${esc(e.message)}</div>`; }
    $('#go').textContent = picked.length && isVideo(picked[0]) ? 'Process video' : 'Process'; $('#go').disabled = !picked.length;
  };
  const notes = {duplicate_ignored: 'Same plate and direction was logged moments ago, so this was not logged again.', previous_visit_marked_stale: 'This vehicle was already inside. The earlier visit is now marked stale.', exit_without_entry: 'No matching entry was found, so this was saved as an exit-only record.'};
  function timelineSvg(tl) {
    if (!tl || !tl.length) return '';
    const W = 640, H = 70, max = Math.max(1, ...tl.map(x => x.score)), n = tl.length, bw = W / n, T = x => x.toFixed(1);
    return `<label style="margin-top:14px">Plates visible across the video (taller bar = clearer plate)</label><svg viewBox="0 0 ${W} ${H + 14}" style="width:100%;height:84px">` +
      tl.map((x, i) => { const h = x.score / max * H;
        return `<rect x="${i * bw}" y="${H - h}" width="${Math.max(1, bw - 1)}" height="${Math.max(h, x.score ? 2 : 0)}" fill="${x.n > 1 ? '#C9A24A' : '#2F6F5E'}"><title>${T(x.t)} s: ${x.n} plate(s)</title></rect>`; }).join('') +
      `<text x="0" y="${H + 12}" font-size="10" fill="#7A6F60">0 s</text><text x="${W}" y="${H + 12}" font-size="10" fill="#7A6F60" text-anchor="end">${T(tl[n - 1].t)} s</text></svg><div class="hint">Amber = more than one plate in view at the same time.</div>`;
  }
  function showVideo(r) {
    const head = `<div class="card"><h2>${r.vehicles.length ? r.vehicles.length + ' vehicle' + (r.vehicles.length > 1 ? 's' : '') + ' found' : 'No plate found'}</h2>
      <p class="mut" style="margin:0">Scanned ${r.frames_scanned} frames of a ${r.duration} s video.${r.message ? ' ' + esc(r.message) : ''}</p>${timelineSvg(r.timeline)}</div>`;
    $('#out').innerHTML = head + r.vehicles.map((v, i) => card(v, `Vehicle ${i + 1} · seen ${v.seen_label}`)).join('');
  }
  function show(j) { $('#out').innerHTML = card(j); }
  function card(j, title) {
    const note = notes[j.record.note] || '';
    return `<div class="card">${title ? `<div class="mut" style="margin-bottom:8px"><b>${esc(title)}</b></div>` : ''}<div class="res"><div>
      <h2>${j.plate ? plateChip(j.plate, true) : '<span class="tag bad">Unreadable</span>'} <span class="tag ${j.needs_review ? 'warn' : 'ok'}">${j.needs_review ? 'needs review' : 'confident'}</span></h2>
      <p>${j.direction === 'entry' ? 'Entry' : 'Exit'} · ${fmt(j.timestamp)} · confidence ${j.confidence}</p>${note ? `<p class="tag warn">${note}</p>` : ''}
      ${j.plate_crop ? `<label>Plate crop</label><img src="${j.plate_crop}" style="max-height:90px;width:auto">` : ''}</div><div><img src="${j.snapshot}"></div></div>

      <details><summary>Debug: what the reader saw in each photo</summary>${j.images.map(i => `<div style="margin-top:14px"><b>${esc(i.file)}</b> <span class="tag ${i.vehicle === 'ok' ? 'ok' : i.vehicle === 'check' ? 'warn' : 'bad'}">${i.vehicle}</span>
      <div class="res" style="margin-top:8px"><div><img src="${i.debug_image}"></div><pre>${i.all_readings.map(r => `${r.valid ? '✓' : '✗'} ${String(r.plate).padEnd(12)} ${String(r.conf).padEnd(6)} ${esc(r.text)}`).join('\n') || 'nothing read'}</pre></div></div>`).join('')}</details></div>`;
  }
  recent();
}

/* ---------------- review ---------------- */
function pageReview(el) {
  el.innerHTML = `<h1>Review Queue</h1><p class="sub">Unreadable, low-confidence or unmatched records. Type the right plate and save.</p><div class="card" id="rv"></div>`;
  const load = async () => {
    const v = await api('/api/review');
    $('#rv').innerHTML = v.length ? `<table><tr><th></th><th>Detected</th><th>Time</th><th>Status</th><th>Correct plate</th></tr>` + v.map(x => `<tr><td>${thumb(x)}</td><td>${plateChip(x.plate)}</td><td>${fmt(x.entry_time || x.exit_time)}</td><td>${statusTag(x)}</td>
      <td><input id="c${x.id}" value="${esc(x.plate || '')}" placeholder="MH12AB1234" size="14"> <button class="pri sm" data-fix="${x.id}">Save</button> <button class="sm" data-open="${x.id}">Open</button></td></tr>`).join('') + '</table>' : '<div class="empty">Nothing to review 🎉</div>';
    $('#rv').querySelectorAll('[data-fix]').forEach(b => b.onclick = async () => { try { await api('/api/visits/' + b.dataset.fix, jsonOpts('PATCH', {plate: $('#c' + b.dataset.fix).value})); toast('Saved'); load(); refreshBadge(); } catch (e) { toast(e.message, true); } });
    $('#rv').querySelectorAll('[data-open]').forEach(b => b.onclick = () => openDrawer(+b.dataset.open));
  };
  load();
}

/* ---------------- cameras ---------------- */
function pageCameras(el) {
  el.innerHTML = `<h1>Cameras</h1><p class="sub">Add RTSP streams, then switch on <b>Run detection</b> for the cameras that should log vehicles.</p>
    <div class="card" id="addcard"><h2 id="formTitle">Add a camera</h2><div class="form-grid">
    <div><label>Name</label><input id="cn" placeholder="Main gate – entry" style="width:100%"></div>
    <div><label>Direction this camera watches</label><select id="cd" style="width:100%"><option value="entry">Entry (vehicles coming in)</option><option value="exit">Exit (vehicles going out)</option></select></div>
    <div><label>Run detection</label><label class="switch"><input type="checkbox" id="cdet"><s></s><span id="cdetl">Off</span></label></div>
    <div class="wide"><label>Stream URL</label><input id="cu" placeholder="rtsp://user:password@192.168.1.10:554/stream1" style="width:100%">
    <div class="hint">NVR tip: use the channel's RTSP address, usually with <code>/Streaming/Channels/101</code> (Hikvision) or <code>cam/realmonitor?channel=1&amp;subtype=0</code> (Dahua). Enter <code>0</code> to use this laptop's webcam.</div></div></div>
    <div class="row" style="margin-top:14px"><button id="ctest">Test connection</button><button class="pri" id="csave">Save camera</button><button id="ccancel" class="hide">Cancel edit</button><span id="cmsg" class="mut"></span></div>
    <div id="cpv" class="pv" style="margin-top:14px;max-width:480px"></div></div><div id="camlist"></div>`;
  let editing = null;
  $('#cdet').onchange = () => $('#cdetl').textContent = $('#cdet').checked ? 'On' : 'Off';
  const body = () => ({name: $('#cn').value, rtsp_url: $('#cu').value, direction: $('#cd').value, detect: $('#cdet').checked});
  const reset = () => { editing = null; $('#formTitle').textContent = 'Add a camera'; $('#ccancel').classList.add('hide'); ['cn', 'cu'].forEach(i => $('#' + i).value = ''); $('#cu').placeholder = 'rtsp://user:password@192.168.1.10:554/stream1'; $('#cdet').checked = false; $('#cdetl').textContent = 'Off'; $('#cpv').innerHTML = ''; $('#cmsg').textContent = ''; };
  $('#ccancel').onclick = reset;
  $('#ctest').onclick = async () => {
    $('#cmsg').textContent = 'Connecting… (up to 15 s)'; $('#cpv').innerHTML = '';
    try { const r = await api('/api/cameras/test', jsonOpts('POST', {rtsp_url: $('#cu').value, camera_id: editing}));
      if (r.ok) { $('#cmsg').innerHTML = `<span class="tag ok">Connected</span> ${r.width}×${r.height}`; $('#cpv').innerHTML = `<img src="${r.image}">`; }
      else $('#cmsg').innerHTML = `<span class="tag bad">Failed</span> ${esc(r.error)}`;
    } catch (e) { $('#cmsg').innerHTML = `<span class="tag bad">Failed</span> ${esc(e.message)}`; }
  };
  $('#csave').onclick = async () => {
    try { await api(editing ? '/api/cameras/' + editing : '/api/cameras', jsonOpts(editing ? 'PUT' : 'POST', body())); toast('Camera saved'); reset(); load(); }
    catch (e) { toast(e.message, true); }
  };
  const label = {online: 'Online', connecting: 'Connecting…', reconnecting: 'Reconnecting…', starting: 'Starting…', stopped: 'Detection off'};
  async function load() {
    const list = await api('/api/cameras');
    $('#camlist').innerHTML = list.length ? list.map(c => { const r = c.runtime; return `<div class="card cam" data-id="${c.id}">
      <div class="pv">${c.detect && r.status === 'online' ? `<img src="/api/cameras/${c.id}/stream.mjpg">` : (c.detect ? 'Waiting for video…' : 'Live preview appears when detection is on')}</div>
      <div><div class="row" style="align-items:center"><h3>${esc(c.name)}</h3><span class="tag blue">${c.direction === 'entry' ? 'Entry' : 'Exit'}</span>
        <span class="right"><span class="dot ${r.status}"></span>${label[r.status] || r.status}</span></div>
      <div class="mut" style="margin:4px 0 12px;word-break:break-all">${esc(c.url_masked)}</div>
      ${r.message ? `<div class="tag warn">${esc(r.message)}</div>` : ''}
      <div class="kv"><div>Frames seen</div><div>${r.frames}</div><div>Motion events</div><div>${r.bursts}</div><div>Vehicles logged</div><div>${r.events}</div><div>Last result</div><div>${esc(r.last_result || '—')}</div></div>
      <div class="row" style="align-items:center"><label class="switch"><input type="checkbox" data-det="${c.id}" ${c.detect ? 'checked' : ''}><s></s><span>Run detection</span></label>
        <button class="sm right" data-edit="${c.id}">Edit</button><button class="sm" data-grab="${c.id}">Grab frame</button><button class="sm danger" data-del="${c.id}">Delete</button></div>
      <div class="grabbed"></div></div></div>`; }).join('') : '<div class="card empty">No cameras yet. Add your first one above.</div>';
    const byId = id => list.find(c => c.id == id);
    document.querySelectorAll('[data-det]').forEach(i => i.onchange = async () => { const c = byId(i.dataset.det);
      try { await api('/api/cameras/' + c.id, jsonOpts('PUT', {name: c.name, rtsp_url: '', direction: c.direction, detect: i.checked})); toast(i.checked ? 'Detection started' : 'Detection stopped'); setTimeout(load, 600); } catch (e) { toast(e.message, true); i.checked = !i.checked; } });
    document.querySelectorAll('[data-edit]').forEach(b => b.onclick = () => { const c = byId(b.dataset.edit); editing = c.id; $('#formTitle').textContent = 'Edit camera: ' + c.name; $('#ccancel').classList.remove('hide');
      $('#cn').value = c.name; $('#cd').value = c.direction; $('#cu').value = ''; $('#cu').placeholder = 'Leave blank to keep the current URL (' + c.url_masked + ')'; $('#cdet').checked = c.detect; $('#cdetl').textContent = c.detect ? 'On' : 'Off'; scrollTo({top: 0, behavior: 'smooth'}); });
    document.querySelectorAll('[data-del]').forEach(b => b.onclick = async () => { if (!confirm('Delete this camera?')) return; await api('/api/cameras/' + b.dataset.del, {method: 'DELETE'}); toast('Camera deleted'); load(); });
    document.querySelectorAll('[data-grab]').forEach(b => b.onclick = async () => { const box = b.closest('.cam').querySelector('.grabbed'); box.innerHTML = '<span class="mut">Grabbing…</span>';
      try { const r = await api('/api/cameras/test', jsonOpts('POST', {camera_id: +b.dataset.grab})); box.innerHTML = r.ok ? `<img src="${r.image}" style="width:100%;border-radius:10px;margin-top:10px">` : `<span class="tag bad">${esc(r.error)}</span>`; } catch (e) { box.innerHTML = `<span class="tag bad">${esc(e.message)}</span>`; } });
  }
  // refresh status text without rebuilding (keeps the live video playing)
  load(); timers.push(setInterval(async () => {
    if (document.activeElement && document.activeElement.closest('#addcard')) return;
    const list = await api('/api/cameras'); const same = [...document.querySelectorAll('.cam')].map(e => e.dataset.id).join() === list.map(c => c.id).join();
    const now = JSON.stringify(list.map(c => [c.runtime.status, c.runtime.events, c.runtime.bursts, c.detect]));
    if (!same || now !== pageCameras._last) { pageCameras._last = now; if (!document.querySelector('.grabbed img')) load(); }
  }, 4000));
}

/* ---------------- router ---------------- */
const pages = {dashboard: pageDashboard, vehicles: pageVehicles, upload: pageUpload, review: pageReview, cameras: pageCameras};
function route() {
  timers.forEach(clearInterval); timers = [];
  const p = (location.hash.replace('#/', '') || 'dashboard'); const name = pages[p] ? p : 'dashboard';
  document.querySelectorAll('#nav a').forEach(a => a.classList.toggle('on', a.dataset.p === name));
  const el = $('#page'); el.innerHTML = ''; pages[name](el);
}
async function refreshBadge() { try { const v = await api('/api/review'); const b = $('#rvBadge'); b.textContent = v.length; b.classList.toggle('hide', !v.length); } catch (e) {} }
window.addEventListener('hashchange', route);
api('/api/status').then(s => $('#engine').textContent = s.engine).catch(() => {});
refreshBadge(); setInterval(refreshBadge, 15000); route();
