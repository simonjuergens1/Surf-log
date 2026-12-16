/* Surf-Log UI – vanilla JS, relative URLs (läuft hinter HA-Ingress). */
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = (t) => String(t ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

async function api(path, opts = {}) {
  const r = await fetch('api/' + path, {
    method: opts.method || 'GET',
    headers: opts.body ? { 'Content-Type': 'application/json' } : {},
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  if (!r.ok) {
    let m = await r.text();
    try { m = JSON.parse(m).detail; } catch {}
    throw new Error(typeof m === 'string' ? m : JSON.stringify(m));
  }
  return r.status === 204 ? null : r.json();
}
const toast = (m) => { const t = $('#toast'); t.textContent = m; t.style.display = 'block'; clearTimeout(t._h); t._h = setTimeout(() => (t.style.display = 'none'), 3200); };

/* ---------- formatting ---------- */
const DIRS = ['N', 'NNO', 'NO', 'ONO', 'O', 'OSO', 'SO', 'SSO', 'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW'];
const dir = (d) => (d == null ? '–' : DIRS[Math.round(d / 22.5) % 16]);
const arrow = (d) => (d == null ? '' : `<span class="arrow" style="transform:rotate(${d + 180}deg)">↑</span>`);
const n = (v, dg = 1) => (v == null ? '–' : Number(v).toLocaleString('de-DE', { minimumFractionDigits: dg, maximumFractionDigits: dg }));
const WD = ['So', 'Mo', 'Di', 'Mi', 'Do', 'Fr', 'Sa'];
const pd = (s) => new Date(s.length <= 10 ? s + 'T12:00' : s);
const dayLbl = (s) => { const d = pd(s), t = new Date(); const diff = Math.round((new Date(d.toDateString()) - new Date(t.toDateString())) / 864e5);
  return diff === 0 ? 'Heute' : diff === 1 ? 'Morgen' : WD[d.getDay()] + ' ' + d.getDate() + '.'; };
const dateLong = (s) => { const d = pd(s); return `${WD[d.getDay()]}, ${d.toLocaleDateString('de-DE', { day: 'numeric', month: 'short', year: 'numeric' })}`; };
const hm = (s) => s.slice(11, 16);
const starsTxt = (r) => r ? `<span class="stars-s">${'★'.repeat(r)}<span class="off">${'★'.repeat(5 - r)}</span></span>` : '<span class="muted">unbewertet</span>';
const flag = (c) => ({ DE: '🇩🇪', DK: '🇩🇰', NL: '🇳🇱', FR: '🇫🇷', ES: '🇪🇸', PT: '🇵🇹', GB: '🇬🇧', IE: '🇮🇪', NO: '🇳🇴', MA: '🇲🇦', IT: '🇮🇹' }[c] || '📍');
const RATING_TXT = ['', 'Schlecht', 'Mäßig', 'Okay', 'Gut', 'Episch'];
const potClass = (p) => (p >= 0.6 ? 'p3' : p >= 0.3 ? 'p2' : '');

/* ---------- state ---------- */
let spots = [];
let view = 'home';
const spotById = (id) => spots.find((s) => s.id == id);
async function loadSpots() { spots = await api('spots'); }

/* ---------- navigation ---------- */
const TITLES = { home: 'Übersicht', map: 'Karte', log: 'Logbuch', spots: 'Spots' };
function show(v) {
  view = v;
  $$('.tabbar [data-v]').forEach((b) => b.classList.toggle('on', b.dataset.v === v));
  $$('.view').forEach((s) => s.classList.toggle('hidden', s.id !== 'v-' + v));
  $('#title').textContent = TITLES[v];
  ({ home: renderHome, map: renderMap, log: renderLog, spots: renderSpots })[v]();
  window.scrollTo(0, 0);
}
$$('.tabbar [data-v]').forEach((b) => (b.onclick = () => show(b.dataset.v)));
$('#fab').onclick = () => openSessionForm();

/* ---------- sheet ---------- */
function openSheet(html, onMount) {
  $('#sheet-body').innerHTML = html;
  $('#sheet').classList.remove('hidden'); $('#scrim').classList.remove('hidden');
  $('#sheet').scrollTop = 0;
  document.body.style.overflow = 'hidden';
  onMount && onMount($('#sheet-body'));
}
function closeSheet() { $('#sheet').classList.add('hidden'); $('#scrim').classList.add('hidden'); document.body.style.overflow = ''; }
$('#sheet-x').onclick = closeSheet; $('#scrim').onclick = closeSheet;
$('#lightbox').onclick = () => $('#lightbox').classList.add('hidden');
const zoom = (id) => { $('#lb-img').src = `api/photos/${id}`; $('#lightbox').classList.remove('hidden'); };

/* ---------- photos (resize in browser) ---------- */
function pickFiles() {
  return new Promise((res) => { const f = $('#file'); f.value = ''; f.onchange = () => res([...f.files]); f.click(); });
}
function resize(file, max = 1600, q = 0.82) {
  return new Promise((res, rej) => {
    const img = new Image();
    img.onload = () => {
      const k = Math.min(1, max / Math.max(img.width, img.height));
      const c = document.createElement('canvas'); c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
      c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
      URL.revokeObjectURL(img.src); res(c.toDataURL('image/jpeg', q));
    };
    img.onerror = () => rej(new Error('Bild konnte nicht geöffnet werden'));
    img.src = URL.createObjectURL(file);
  });
}
const thumbs = (ids, { del = false, add = false } = {}) => `<div class="thumbs">${ids.map((id) => `<div class="th"><img loading="lazy" src="api/photos/${id}" data-zoom="${id}" alt="">${del ? `<button class="del" data-delphoto="${id}">✕</button>` : ''}</div>`).join('')}${add ? '<button class="add" data-addphoto>＋</button>' : ''}</div>`;
function wireThumbs(el, { onDelete, onAdd } = {}) {
  $$('[data-zoom]', el).forEach((i) => (i.onclick = () => zoom(i.dataset.zoom)));
  $$('[data-delphoto]', el).forEach((b) => (b.onclick = async (e) => { e.stopPropagation(); if (!confirm('Foto löschen?')) return; await api('photos/' + b.dataset.delphoto, { method: 'DELETE' }); onDelete && onDelete(); }));
  const a = $('[data-addphoto]', el); if (a && onAdd) a.onclick = onAdd;
}

/* =========================================================== HOME */
async function renderHome() {
  try {
    const o = await api('overview');
    const st = o.stats || {};
    $('#h-stats').innerHTML = `
      <div class="tile"><b>${st.sessions_year ?? 0}</b><span>Sessions ${new Date().getFullYear()}</span></div>
      <div class="tile"><b>${n(st.hours || 0, 0)} h</b><span>im Wasser</span></div>
      <div class="tile"><b>${st.avg_rating ? n(st.avg_rating) + '★' : '–'}</b><span>Ø Bewertung</span></div>`;
    $('#h-alerts').innerHTML = o.alerts.length
      ? o.alerts.slice(0, 6).map((a) => `<div class="card alert tap" data-spot="${a.spot_id}"><b>${esc(a.spot)}</b><div class="muted">${esc(a.text.split(': ').slice(1).join(': '))}</div></div>`).join('')
      : `<div class="empty">Noch nichts in Sicht.<br><span class="muted">Sobald du Sessions mit 4–5★ geloggt hast, findet die App ähnliche Bedingungen und schickt dir einen Push.</span></div>`;
    $('#h-favs').innerHTML = o.favorites.length ? o.favorites.map(favCard).join('') : '<div class="empty">Markiere Spots mit ☆ als Favoriten.</div>';
    $$('[data-spot]', $('#v-home')).forEach((c) => (c.onclick = () => openSpot(c.dataset.spot)));
  } catch (e) { $('#h-favs').innerHTML = `<div class="empty">Fehler: ${esc(e.message)}</div>`; }
}
function favCard(f) {
  const days = (f.days || []).map((d) => {
    const b = d.best || {};
    return `<div class="day ${potClass(d.potential)}">${d.score >= 0.65 ? '<span class="match">★</span>' : ''}
      <small>${dayLbl(d.date)}</small><b>${Math.round(d.potential * 100)}%</b>
      <div class="cond">${n(b.wave_height)} m · ${n(b.wave_period, 0)} s</div>
      <div class="cond">${n(b.wind_speed, 0)} kn ${dir(b.wind_direction)}</div></div>`;
  }).join('');
  return `<div class="card tap" data-spot="${f.id}">
    <div class="fav-head"><b>${flag(f.country)} ${esc(f.name)}</b><span class="muted">${f.sessions ?? ''}</span></div>
    <div class="days">${days || `<span class="muted">${esc(f.error || 'keine Daten')}</span>`}</div></div>`;
}

/* =========================================================== MAP */
let map, layer, onlyFav = false, addMode = false, moveSpot = null;
function markerIcon(s) {
  if (s.favorite) return L.divIcon({ className: '', html: '<div class="mk fav">★</div>', iconSize: [26, 26], iconAnchor: [13, 13] });
  return L.divIcon({ className: '', html: `<div class="mk ${s.slug ? '' : 'own'}"></div>`, iconSize: [16, 16], iconAnchor: [8, 8] });
}
function renderMap() {
  if (!map) {
    map = L.map('map', { zoomControl: false }).setView([55.2, 9.5], 6);
    setTimeout(() => { const f = spots.filter((s) => s.favorite); if (f.length) map.fitBounds(f.map((s) => [s.lat, s.lon]), { padding: [40, 40] }); }, 80);
    // CARTO-Basiskarten (OSM-Daten). tile.openstreetmap.org blockt Aufrufe aus dem HA-Ingress (kein Referer).
    const dark = matchMedia('(prefers-color-scheme: dark)').matches;
    L.tileLayer(`https://{s}.basemaps.cartocdn.com/${dark ? 'dark_all' : 'rastertiles/voyager'}/{z}/{x}/{y}{r}.png`, {
      maxZoom: 19, subdomains: 'abcd', referrerPolicy: 'strict-origin-when-cross-origin',
      attribution: '© <a href="https://www.openstreetmap.org/copyright" target="_blank">OpenStreetMap</a> · © <a href="https://carto.com/attributions" target="_blank">CARTO</a>',
    }).addTo(map);
    L.control.zoom({ position: 'bottomleft' }).addTo(map);
    layer = L.layerGroup().addTo(map);
    map.on('click', (e) => {
      if (!addMode) return;
      setAddMode(false);
      openSpotForm({ lat: +e.latlng.lat.toFixed(4), lon: +e.latlng.lng.toFixed(4) });
    });
    $('#m-filter').onclick = () => { onlyFav = !onlyFav; $('#m-filter').classList.toggle('on', onlyFav); drawMarkers(); };
    $('#m-add').onclick = () => setAddMode(!addMode);
  }
  setTimeout(() => map.invalidateSize(), 50);
  drawMarkers();
}
function setAddMode(on) {
  addMode = on; $('#m-add').classList.toggle('on', on);
  hint(on ? 'Tippe auf die Karte, wo der neue Spot liegt' : null);
}
function hint(t) { $('#m-hint').textContent = t || ''; $('#m-hint').classList.toggle('hidden', !t); }
function drawMarkers() {
  layer.clearLayers();
  const list = spots.filter((s) => s.active && (!onlyFav || s.favorite));
  list.forEach((s) => {
    const m = L.marker([s.lat, s.lon], { icon: markerIcon(s), draggable: moveSpot === s.id, zIndexOffset: s.favorite ? 1000 : 0 })
      .bindTooltip(s.name, { direction: 'top', offset: [0, -10] })
      .on('click', () => { if (moveSpot !== s.id) openSpot(s.id); })
      .on('dragend', async (e) => {
        const p = e.target.getLatLng();
        await api('spots/' + s.id, { method: 'PATCH', body: { lat: +p.lat.toFixed(4), lon: +p.lng.toFixed(4) } });
        moveSpot = null; hint(null); await loadSpots(); drawMarkers(); toast('Position gespeichert');
      });
    m.addTo(layer);
  });
}
function startMove(id) {
  closeSheet(); moveSpot = id; show('map');
  const s = spotById(id); map.setView([s.lat, s.lon], 14);
  hint('Marker an die richtige Stelle ziehen');
}

/* =========================================================== SPOT SHEET */
async function openSpot(id) {
  const s = await api('spots/' + id);
  const p = s.profile || {};
  const meta = [
    s.region && `${flag(s.country)} ${esc(s.region)}`,
    s.drive_min && `🚗 ~${n(s.drive_min / 60)} h`,
    p.swell_dir && `🌊 Swell ${dir(p.swell_dir[0])}–${dir(p.swell_dir[1])}`,
    p.wind_offshore && `💨 ablandig ${dir(p.wind_offshore[0])}–${dir(p.wind_offshore[1])}`,
    p.tide && p.tide !== 'none' && `🌙 Tide ${esc(p.tide)}`,
    p.min_wave_m && `ab ${n(p.min_wave_m)} m / ${p.min_period_s || '–'} s`,
    p.bottom && esc(p.bottom),
  ].filter(Boolean).map((c) => `<span class="chip">${c}</span>`).join('');
  openSheet(`
    <h2>${esc(s.name)}</h2>
    <div class="row" style="margin-bottom:10px">
      <div class="grow muted">${s.sessions_list.length} Sessions${s.sessions_list.length ? ' · zuletzt ' + dateLong(s.sessions_list[0].start) : ''}</div>
      <button class="btn" id="sp-fav">${s.favorite ? '★ Favorit' : '☆ Favorit'}</button>
    </div>
    <div class="chips">${meta}</div>
    ${s.notes ? `<p>${esc(s.notes)}</p>` : ''}
    ${p.hazards ? `<p class="muted">⚠️ ${esc(p.hazards)}</p>` : ''}
    <button class="btn primary block" id="sp-log" style="margin-top:12px">＋ Session hier loggen</button>

    <h3>Vorhersage</h3><div id="sp-fc"><div class="muted">Lade…</div></div>

    <h3>Meine Erfahrungen</h3>
    <div id="sp-notes">${s.notes_list.map((x) => `<div class="note">${esc(x.text)}<div class="muted"><span>${dateLong(x.created_at)}</span><button class="btn ghost" data-delnote="${x.id}">Löschen</button></div></div>`).join('') || '<div class="muted" style="margin-bottom:8px">Noch nichts notiert – z. B. wo der Peak steht, welche Tide funktioniert, Parken, Strömung.</div>'}</div>
    <textarea id="sp-note" placeholder="Was solltest du dir zu diesem Spot merken?" style="min-height:70px"></textarea>
    <button class="btn" id="sp-note-add" style="margin-top:8px">Notiz speichern</button>

    <h3>Fotos</h3><div id="sp-photos">${thumbs([...s.photos, ...s.sessions_list.flatMap((x) => x.photos)], { add: true })}</div>

    ${s.sessions_list.length ? `<h3>Sessions hier</h3>${s.sessions_list.map(sessionRow).join('')}` : ''}

    <div class="actions">
      <button class="btn" id="sp-edit">✏️ Bearbeiten</button>
      <button class="btn" id="sp-move">📍 Verschieben</button>
    </div>`, (el) => {
    $('#sp-fav', el).onclick = async () => { await api('spots/' + id, { method: 'PATCH', body: { favorite: !s.favorite } }); await loadSpots(); openSpot(id); refresh(); };
    $('#sp-log', el).onclick = () => openSessionForm({ spot_id: s.id });
    $('#sp-edit', el).onclick = () => openSpotForm(s);
    $('#sp-move', el).onclick = () => startMove(s.id);
    $('#sp-note-add', el).onclick = async () => { const t = $('#sp-note', el).value.trim(); if (!t) return; await api(`spots/${id}/notes`, { method: 'POST', body: { text: t } }); openSpot(id); };
    $$('[data-delnote]', el).forEach((b) => (b.onclick = async () => { if (confirm('Notiz löschen?')) { await api('notes/' + b.dataset.delnote, { method: 'DELETE' }); openSpot(id); } }));
    $$('[data-session]', el).forEach((c) => (c.onclick = () => openSession(c.dataset.session)));
    wireThumbs($('#sp-photos', el), { onAdd: async () => { await uploadPhotos(`spots/${id}/photos`); openSpot(id); } });
    loadSpotForecast(id, $('#sp-fc', el));
  });
}
async function loadSpotForecast(id, el) {
  try {
    const f = await api('forecast/' + id);
    let day = '';
    const rows = f.hourly.filter((h) => { const H = +h.time.slice(11, 13); return H >= 6 && H <= 20 && H % 2 === 0; }).slice(0, 24).map((h) => {
      const d = h.time.slice(0, 10);
      const head = d !== day ? ((day = d), `<tr class="dh"><th colspan="6">${dayLbl(d)} · ${dateLong(d)}</th></tr>`) : '';
      const pot = Math.round((h.potential || 0) * 100), sc = Math.round((h.score || 0) * 100);
      return head + `<tr><td>${hm(h.time)}</td><td>${n(h.wave_height)} m</td><td>${n(h.wave_period, 0)} s ${arrow(h.wave_direction)}</td>
        <td>${n(h.wind_speed, 0)} kn ${dir(h.wind_direction)}</td>
        <td><span class="bar" style="width:${pot * 0.25}px;background:${pot >= 60 ? 'var(--good)' : pot >= 30 ? 'var(--mid)' : 'var(--low)'}"></span> ${pot}%</td>
        <td>${sc >= 65 ? '★ ' + sc + '%' : sc ? sc + '%' : '–'}</td></tr>`;
    }).join('');
    el.innerHTML = `<div class="scroll"><table class="fc"><tr><th>Zeit</th><th>Welle</th><th>Periode</th><th>Wind</th><th>Potenzial</th><th>Match</th></tr>${rows}</table></div>`;
  } catch (e) { el.innerHTML = `<div class="muted">Vorhersage nicht verfügbar: ${esc(e.message)}</div>`; }
}

/* spot form (new / edit) */
function openSpotForm(s = {}) {
  const p = s.profile || {};
  const isNew = !s.id;
  const pair = (a) => (a ? `${a[0]}–${a[1]}` : '');
  openSheet(`
    <h2>${isNew ? 'Neuer Spot' : 'Spot bearbeiten'}</h2>
    <div class="field"><label>Name</label><input id="f-name" value="${esc(s.name || '')}" placeholder="z. B. Ericeira – Ribeira d'Ilhas"></div>
    <div class="row field"><div class="grow"><label class="muted">Breite</label><input id="f-lat" inputmode="decimal" value="${s.lat ?? ''}"></div>
      <div class="grow"><label class="muted">Länge</label><input id="f-lon" inputmode="decimal" value="${s.lon ?? ''}"></div></div>
    <div class="row field"><div class="grow"><label class="muted">Region</label><input id="f-region" value="${esc(s.region || '')}" placeholder="Nordsee, Ostsee, Portugal…"></div>
      <div style="width:110px"><label class="muted">Land</label><input id="f-country" maxlength="2" value="${esc(s.country || 'DE')}"></div></div>
    <div class="row field"><div class="grow"><label class="muted">Swell-Richtung (Grad von–bis)</label><input id="f-swell" value="${pair(p.swell_dir)}" placeholder="250–340"></div>
      <div class="grow"><label class="muted">Ablandig (Grad von–bis)</label><input id="f-off" value="${pair(p.wind_offshore)}" placeholder="45–135"></div></div>
    <div class="row field"><div class="grow"><label class="muted">Min. Welle (m)</label><input id="f-minw" inputmode="decimal" value="${p.min_wave_m ?? ''}" placeholder="0,6"></div>
      <div class="grow"><label class="muted">Min. Periode (s)</label><input id="f-minp" inputmode="decimal" value="${p.min_period_s ?? ''}" placeholder="6"></div></div>
    <div class="field"><label>Beschreibung</label><textarea id="f-notes" style="min-height:70px">${esc(s.notes || '')}</textarea></div>
    <div class="field"><label><input type="checkbox" id="f-fav" style="width:auto" ${s.favorite ? 'checked' : ''}> Favorit</label></div>
    ${isNew ? '' : `<div class="field"><label><input type="checkbox" id="f-active" style="width:auto" ${s.active !== false ? 'checked' : ''}> Aktiv (Vorhersage & Push)</label></div>`}
    <button class="btn primary block" id="f-save" style="margin-top:16px">Speichern</button>
    ${isNew ? '<p class="fine">Tipp: Koordinate leicht vor dem Strand auf dem Wasser setzen, dann passen die Wellendaten besser.</p>' : ''}`, (el) => {
    const num = (v) => (v === '' ? null : parseFloat(String(v).replace(',', '.')));
    const rng = (v) => { const m = v.match(/(\d+)\D+(\d+)/); return m ? [+m[1], +m[2]] : null; };
    $('#f-save', el).onclick = async () => {
      const body = { name: $('#f-name', el).value.trim(), lat: num($('#f-lat', el).value), lon: num($('#f-lon', el).value),
        region: $('#f-region', el).value.trim() || null, country: $('#f-country', el).value.trim().toUpperCase() || null,
        notes: $('#f-notes', el).value.trim() || null, favorite: $('#f-fav', el).checked,
        profile: { swell_dir: rng($('#f-swell', el).value), wind_offshore: rng($('#f-off', el).value),
          min_wave_m: num($('#f-minw', el).value), min_period_s: num($('#f-minp', el).value) } };
      if (!isNew) body.active = $('#f-active', el).checked;
      if (!body.name || body.lat == null || body.lon == null) return toast('Name und Koordinaten fehlen');
      try {
        const r = await api(isNew ? 'spots' : 'spots/' + s.id, { method: isNew ? 'POST' : 'PATCH', body });
        await loadSpots(); toast('Spot gespeichert'); refresh(); openSpot(r.id);
      } catch (e) { toast('Fehler: ' + e.message); }
    };
  });
}

/* =========================================================== SESSION FORM */
function spotOptions(sel) {
  const act = spots.filter((s) => s.active);
  const fav = act.filter((s) => s.favorite);
  const groups = {};
  act.filter((s) => !s.favorite).forEach((s) => (groups[s.region || 'Sonstige'] ||= []).push(s));
  const o = (s) => `<option value="${s.id}" ${s.id == sel ? 'selected' : ''}>${esc(s.name)}</option>`;
  return (fav.length ? `<optgroup label="★ Favoriten">${fav.map(o).join('')}</optgroup>` : '') +
    Object.entries(groups).map(([g, l]) => `<optgroup label="${esc(g)}">${l.map(o).join('')}</optgroup>`).join('');
}
let pending = [];
async function openSessionForm(pre = {}) {
  const boards = [...new Set((await api('sessions?limit=200')).map((s) => s.board).filter(Boolean))];
  const now = new Date(Date.now() - 2 * 3600e3);
  const lastSpot = pre.spot_id || localStorage.getItem('surf-last-spot');
  let rating = 0, dur = 90; pending = [];
  openSheet(`
    <h2>Session loggen</h2>
    <div class="field"><label>Spot</label><select id="n-spot">${spotOptions(lastSpot)}</select></div>
    <div class="row field"><div class="grow"><label class="muted">Datum</label><input type="date" id="n-date" value="${now.toISOString().slice(0, 10)}"></div>
      <div class="grow"><label class="muted">Start</label><input type="time" id="n-time" step="900" value="${String(now.getHours()).padStart(2, '0')}:00"></div></div>
    <div class="field"><label>Dauer</label><div class="seg" id="n-dur">${[[60, '1 h'], [90, '1,5 h'], [120, '2 h'], [150, '2,5 h'], [180, '3 h'], [240, '4 h']].map(([v, t]) => `<button data-d="${v}" class="${v === 90 ? 'on' : ''}">${t}</button>`).join('')}</div></div>
    <div class="field"><label>Wie war's?</label><div class="stars" id="n-stars">${[1, 2, 3, 4, 5].map((i) => `<button data-r="${i}">★</button>`).join('')}</div><div class="stars-lbl" id="n-rl"></div></div>
    <div class="field"><label>Tagebuch</label><textarea id="n-notes" placeholder="Wellen, Peak, Crowd, was lief gut, was willst du nächstes Mal anders machen…"></textarea></div>
    <div class="field"><label>Board</label><input id="n-board" list="n-boards" value="${esc(localStorage.getItem('surf-last-board') || '')}" placeholder="z. B. 6'0 Shortboard"><datalist id="n-boards">${boards.map((b) => `<option value="${esc(b)}">`).join('')}</datalist></div>
    <div class="field"><label>Fotos</label><div id="n-photos"></div></div>
    <button class="btn primary block" id="n-save" style="margin-top:18px">Speichern</button>
    <p class="fine">Wellen, Swell, Wind und Wasserstand für Spot und Zeitfenster werden automatisch ergänzt.</p>`, (el) => {
    const drawPending = () => {
      $('#n-photos', el).innerHTML = `<div class="thumbs">${pending.map((d, i) => `<div class="th"><img src="${d}" alt=""><button class="del" data-i="${i}">✕</button></div>`).join('')}<button class="add" id="n-add">＋</button></div>`;
      $('#n-add', el).onclick = async () => { for (const f of await pickFiles()) { try { pending.push(await resize(f)); } catch (e) { toast(e.message); } } drawPending(); };
      $$('[data-i]', el).forEach((b) => (b.onclick = () => { pending.splice(+b.dataset.i, 1); drawPending(); }));
    };
    drawPending();
    $$('#n-dur button', el).forEach((b) => (b.onclick = () => { dur = +b.dataset.d; $$('#n-dur button', el).forEach((x) => x.classList.toggle('on', x === b)); }));
    $$('#n-stars button', el).forEach((b) => (b.onclick = () => { rating = +b.dataset.r; $$('#n-stars button', el).forEach((x) => x.classList.toggle('on', +x.dataset.r <= rating)); $('#n-rl', el).textContent = RATING_TXT[rating]; }));
    $('#n-save', el).onclick = async () => {
      const btn = $('#n-save', el); btn.disabled = true; btn.textContent = 'Speichere & hole Bedingungen…';
      try {
        const spot_id = +$('#n-spot', el).value;
        const s = await api('sessions', { method: 'POST', body: { spot_id, start: `${$('#n-date', el).value}T${$('#n-time', el).value}`, duration_min: dur,
          rating: rating || null, board: $('#n-board', el).value.trim() || null, notes: $('#n-notes', el).value.trim() || null } });
        for (const d of pending) await api(`sessions/${s.id}/photos`, { method: 'POST', body: { data: d } });
        localStorage.setItem('surf-last-spot', spot_id); localStorage.setItem('surf-last-board', $('#n-board', el).value.trim());
        await loadSpots();
        toast(s.warning || `Gespeichert · ${n(s.wave_height)} m @ ${n(s.wave_period, 0)} s, ${n(s.wind_speed, 0)} kn ${dir(s.wind_direction)}`);
        openSession(s.id); refresh();
      } catch (e) { toast('Fehler: ' + e.message); btn.disabled = false; btn.textContent = 'Speichern'; }
    };
  });
}
async function uploadPhotos(path) {
  const files = await pickFiles();
  if (!files.length) return;
  toast(`Lade ${files.length} Foto(s) hoch…`);
  for (const f of files) { try { await api(path, { method: 'POST', body: { data: await resize(f) } }); } catch (e) { toast('Fehler: ' + e.message); } }
}

/* =========================================================== SESSION DETAIL */
const condChips = (s) => `<div class="chips">
  <span class="chip acc">🌊 ${n(s.wave_height)} m · ${n(s.wave_period, 0)} s ${dir(s.wave_direction)}</span>
  <span class="chip">💨 ${n(s.wind_speed, 0)} kn ${dir(s.wind_direction)}</span>
  ${s.board ? `<span class="chip">🏄 ${esc(s.board)}</span>` : ''}</div>`;
const sessionRow = (s) => `<div class="card tap" data-session="${s.id}"><div class="row"><div class="grow"><b>${dateLong(s.start)}</b> <span class="muted">${hm(s.start)}–${hm(s.end)}</span></div>${starsTxt(s.rating)}</div><div style="margin-top:6px">${condChips(s)}</div></div>`;

async function openSession(id) {
  const s = await api('sessions/' + id);
  openSheet(`
    <h2>${esc(s.spot)}</h2>
    <div class="muted">${dateLong(s.start)} · ${hm(s.start)}–${hm(s.end)}</div>
    <div class="field"><div class="stars" id="d-stars">${[1, 2, 3, 4, 5].map((i) => `<button data-r="${i}" class="${i <= (s.rating || 0) ? 'on' : ''}">★</button>`).join('')}</div><div class="stars-lbl">${RATING_TXT[s.rating || 0] || 'Tippe zum Bewerten'}</div></div>
    <div id="d-photos" class="field">${thumbs(s.photos, { del: true, add: true })}</div>
    <h3>Tagebuch</h3>
    <textarea id="d-notes" placeholder="Wie war's?">${esc(s.notes || '')}</textarea>
    <div class="row field"><div class="grow"><input id="d-board" value="${esc(s.board || '')}" placeholder="Board"></div><button class="btn primary" id="d-save">Speichern</button></div>
    <h3>Bedingungen</h3>
    <div class="cond-grid">
      <div><small>Welle</small><b>${n(s.wave_height)} m</b></div>
      <div><small>Periode</small><b>${n(s.wave_period, 0)} s</b></div>
      <div><small>Richtung</small><b>${dir(s.wave_direction)} ${arrow(s.wave_direction)}</b></div>
      <div><small>Swell</small><b>${n(s.swell_height)} m · ${n(s.swell_period, 0)} s</b></div>
      <div><small>Windsee</small><b>${n(s.wind_wave_height)} m</b></div>
      <div><small>Swell-Richtung</small><b>${dir(s.swell_direction)}</b></div>
      <div><small>Wind</small><b>${n(s.wind_speed, 0)} kn ${dir(s.wind_direction)}</b></div>
      <div><small>Böen</small><b>${n(s.wind_gusts, 0)} kn</b></div>
      <div><small>Wasserstand</small><b>${n(s.sea_level, 2)} m ${s.sea_level_trend ? (s.sea_level_trend === 'steigend' ? '↗' : s.sea_level_trend === 'fallend' ? '↘' : '→') : ''}</b></div>
      <div><small>Wasser</small><b>${n(s.water_temp, 0)} °C</b></div>
      <div><small>Luft</small><b>${n(s.air_temp, 0)} °C</b></div>
    </div>
    <div class="actions">
      <button class="btn" id="d-spot">📍 Spot öffnen</button>
      <button class="btn" id="d-refresh">↻ Bedingungen</button>
      <button class="btn danger" id="d-del">Löschen</button>
    </div>`, (el) => {
    $$('#d-stars button', el).forEach((b) => (b.onclick = async () => { await api('sessions/' + id, { method: 'PATCH', body: { rating: +b.dataset.r } }); openSession(id); refresh(); }));
    $('#d-save', el).onclick = async () => { await api('sessions/' + id, { method: 'PATCH', body: { notes: $('#d-notes', el).value.trim() || null, board: $('#d-board', el).value.trim() || null } }); toast('Gespeichert'); refresh(); };
    $('#d-spot', el).onclick = () => openSpot(s.spot_id);
    $('#d-refresh', el).onclick = async () => { try { await api(`sessions/${id}/refresh`, { method: 'POST' }); openSession(id); } catch (e) { toast('Fehler: ' + e.message); } };
    $('#d-del', el).onclick = async () => { if (!confirm('Session wirklich löschen?')) return; await api('sessions/' + id, { method: 'DELETE' }); closeSheet(); await loadSpots(); refresh(); };
    wireThumbs($('#d-photos', el), { onDelete: () => openSession(id), onAdd: async () => { await uploadPhotos(`sessions/${id}/photos`); openSession(id); refresh(); } });
  });
}

/* =========================================================== LOGBOOK */
async function renderLog() {
  const sel = $('#l-spot');
  const cur = sel.value;
  sel.innerHTML = '<option value="">Alle Spots</option>' + spots.filter((s) => s.sessions).map((s) => `<option value="${s.id}">${esc(s.name)}</option>`).join('');
  sel.value = cur;
  const list = await api('sessions' + (cur ? '?spot_id=' + cur : ''));
  const q = $('#l-search').value.trim().toLowerCase();
  const f = q ? list.filter((s) => [s.spot, s.board, s.notes].join(' ').toLowerCase().includes(q)) : list;
  $('#l-list').innerHTML = f.length ? f.map((s) => `
    <div class="card log-card tap" data-session="${s.id}">
      ${s.photos.length ? `<img class="cover" loading="lazy" src="api/photos/${s.photos[0]}" alt="">` : ''}
      <div class="inner">
        <div class="row"><div class="grow"><b>${esc(s.spot)}</b><div class="muted">${dateLong(s.start)} · ${hm(s.start)}–${hm(s.end)}${s.photos.length > 1 ? ` · 📷 ${s.photos.length}` : ''}</div></div>${starsTxt(s.rating)}</div>
        <div style="margin-top:8px">${condChips(s)}</div>
        ${s.notes ? `<p class="txt">${esc(s.notes)}</p>` : ''}
      </div></div>`).join('')
    : `<div class="empty">${list.length ? 'Nichts gefunden.' : 'Noch keine Sessions.<br>Tippe unten auf ＋, um die erste zu loggen.'}</div>`;
  $$('[data-session]', $('#l-list')).forEach((c) => (c.onclick = () => openSession(c.dataset.session)));
}
$('#l-spot').onchange = renderLog;
$('#l-search').oninput = () => { clearTimeout(renderLog._t); renderLog._t = setTimeout(renderLog, 250); };

/* =========================================================== SPOTS LIST */
function renderSpots() {
  const q = $('#s-search').value.trim().toLowerCase();
  const list = spots.filter((s) => !q || [s.name, s.region, s.country].join(' ').toLowerCase().includes(q));
  const groups = { '★ Favoriten': list.filter((s) => s.favorite) };
  list.filter((s) => !s.favorite).forEach((s) => (groups[s.region || 'Sonstige'] ||= []).push(s));
  $('#s-list').innerHTML = Object.entries(groups).filter(([, l]) => l.length).map(([g, l]) => `<div class="group">${esc(g)}</div>` + l.map((s) => `
    <div class="card tap spot-row" data-spot="${s.id}">
      <div class="ic ${s.favorite ? 'fav' : ''}">${s.favorite ? '★' : flag(s.country)}</div>
      <div class="grow"><b>${esc(s.name)}</b><div class="muted">${[s.sessions ? `${s.sessions} Sessions · Ø ${n(s.avg_rating)}★` : 'noch keine Session', s.note_count ? `${s.note_count} Notizen` : '', s.active ? '' : 'inaktiv'].filter(Boolean).join(' · ')}</div></div>
      <span class="muted">›</span></div>`).join('')).join('') || '<div class="empty">Kein Spot gefunden.</div>';
  $$('[data-spot]', $('#s-list')).forEach((c) => (c.onclick = () => openSpot(c.dataset.spot)));
}
$('#s-search').oninput = renderSpots;
$('#s-new').onclick = () => openSpotForm();

/* ---------- refresh current view after changes ---------- */
function refresh() { if (view === 'map') drawMarkers(); else ({ home: renderHome, log: renderLog, spots: renderSpots })[view](); }

loadSpots().then(() => show('home')).catch((e) => toast('Fehler: ' + e.message));
