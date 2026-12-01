// Mapa en vivo del panel: pedidos, repartidores y locales; se refresca cada 10 s.
(function () {
  var root = document.getElementById('lm'), el = document.getElementById('lm-map');
  if (!root || !el || !window.L) return;
  var COLORS = { ok: '#16a34a', slow: '#e0a100', late: '#dc3a24', wait: '#8b93a3' };
  var LABEL = { ok: 'A tiempo', slow: 'Demorado', late: 'Atrasado', wait: 'Sin cadete' };
  var center = (root.dataset.center || '-38.7183,-62.2663').split(',').map(Number);
  var map = L.map(el, { zoomControl: true }).setView(center, 13);
  L.tileLayer(root.dataset.tiles, { maxZoom: 19, attribution: root.dataset.attr }).addTo(map);
  var layers = { stores: L.layerGroup().addTo(map), paths: L.layerGroup().addTo(map), orders: L.layerGroup().addTo(map), couriers: L.layerGroup().addTo(map) };
  var filter = 'all', data = null, fitted = false, lateSeen = {}, firstLoad = true, sound = false;
  var csrf = function () { return (document.querySelector('meta[name=csrf-token]') || {}).content || ''; };
  try { sound = localStorage.getItem('lm-sound') === '1'; } catch (e) {}

  function esc(t) { var d = document.createElement('div'); d.textContent = t == null ? '' : String(t); return d.innerHTML; }
  function money(v) { return '$' + Math.round(v || 0).toLocaleString('es-AR'); }
  function pin(o) {
    var c = COLORS[o.state], pulse = o.state === 'late' ? '<span class="lm-pulse" style="background:' + c + '"></span>' : '';
    return L.divIcon({ className: 'lm-pin-wrap', iconSize: [32, 42], iconAnchor: [16, 42], popupAnchor: [0, -38],
      html: pulse + '<div class="lm-pin" style="background:' + c + '"><b>' + String(o.id).slice(-4) + '</b></div>' });
  }
  function bubble(html, bg, label) {
    return L.divIcon({ className: '', iconSize: [38, 38], iconAnchor: [19, 19], popupAnchor: [0, -18],
      html: '<div class="lm-bub" style="background:' + bg + '">' + html + '</div>' + (label ? '<div class="lm-lbl">' + esc(label) + '</div>' : '') });
  }
  function storeIcon(s) {
    return L.divIcon({ className: '', iconSize: [34, 34], iconAnchor: [17, 17], popupAnchor: [0, -16],
      html: '<div class="lm-store">🏪' + (s.kitchen ? '<i>' + s.kitchen + '</i>' : '') + '</div><div class="lm-lbl">' + esc(s.name) + '</div>' });
  }

  function popupFor(o) {
    var box = document.createElement('div'); box.className = 'lm-pop';
    box.innerHTML = '<h4>#' + o.id + ' · ' + esc(o.store) + ' <span class="lm-pill ' + o.state + '">' + LABEL[o.state] + '</span></h4>' +
      '<p>' + esc(o.address || 'Sin dirección') + '<br>' + esc(o.note) + ' · prometido ' + o.promise + ' · ' + money(o.total) + '</p>' +
      (o.courier ? '<p>' + o.courier.vehicle + ' <b>' + esc(o.courier.name) + '</b></p>' : '') +
      '<a class="lm-link" href="/admin/orders/' + o.id + '">Ver pedido →</a>';
    if (o.can_assign) {
      var list = document.createElement('div'); list.className = 'lm-cands'; list.innerHTML = '<small>Buscando cadetes libres cerca…</small>';
      box.appendChild(list);
      fetch('/admin/mapa/candidatos/' + o.id, { credentials: 'same-origin' }).then(function (r) { return r.json(); }).then(function (d) {
        var cs = (d && d.couriers) || [];
        list.innerHTML = cs.length ? '<small>CADETES LIBRES MÁS CERCA</small>' : '<small>No hay cadetes libres conectados ahora.</small>';
        cs.forEach(function (c, i) {
          var row = document.createElement('div'); row.className = 'lm-cand';
          row.innerHTML = '<span>' + esc(c.name) + (c.own ? ' <em>propio</em>' : '') + (c.km != null ? ' · ' + String(c.km).replace('.', ',') + ' km' : '') + '</span>';
          var b = document.createElement('button'); b.type = 'button'; b.className = 'btn small' + (i ? ' secondary' : ''); b.textContent = 'Asignar';
          b.onclick = function () { assign(o.id, c.id, b, list); };
          row.appendChild(b); list.appendChild(row);
        });
      }).catch(function () { list.innerHTML = '<small>No pudimos cargar los cadetes.</small>'; });
    }
    return box;
  }
  function assign(orderId, courierId, btn, box) {
    btn.disabled = true; btn.textContent = 'Asignando…';
    var fd = new FormData(); fd.append('courier_id', courierId);
    fetch('/admin/orders/' + orderId + '/courier', { method: 'POST', body: fd, credentials: 'same-origin', headers: { 'X-CSRF-Token': csrf(), 'x-requested-with': 'fetch' } })
      .then(function (r) { return r.json(); }).then(function (d) {
        if (d.ok) { box.innerHTML = '<small style="color:#16804F">✓ Asignado. Le avisamos al cadete.</small>'; setTimeout(function () { map.closePopup(); load(); }, 900); }
        else { btn.disabled = false; btn.textContent = 'Asignar'; box.insertAdjacentHTML('beforeend', '<small style="color:#C6402C">' + esc(d.error || 'No se pudo asignar.') + '</small>'); }
      }).catch(function () { btn.disabled = false; btn.textContent = 'Asignar'; });
  }

  function beep() {
    try {
      var A = window.AudioContext || window.webkitAudioContext, ctx = new A(), t = ctx.currentTime;
      [0, 0.25].forEach(function (d) { var o = ctx.createOscillator(), g = ctx.createGain(); o.frequency.value = 880; o.connect(g); g.connect(ctx.destination);
        g.gain.setValueAtTime(0.0001, t + d); g.gain.exponentialRampToValueAtTime(0.3, t + d + 0.02); g.gain.exponentialRampToValueAtTime(0.0001, t + d + 0.2); o.start(t + d); o.stop(t + d + 0.22); });
    } catch (e) {}
  }

  function renderList() {
    var box = document.getElementById('lm-orders'), rows = data.orders.filter(function (o) { return filter === 'all' || o.state === filter; });
    box.innerHTML = rows.length ? '' : '<p class="lm-empty">' + (filter === 'all' ? 'No hay pedidos con envío en curso.' : 'Nada por acá 🎉') + '</p>';
    rows.forEach(function (o) {
      var b = document.createElement('button'); b.type = 'button'; b.className = 'lm-o';
      b.innerHTML = '<i style="background:' + COLORS[o.state] + '"></i><div><b>#' + o.id + ' · ' + esc(o.store) + '</b><p>' + esc(o.address || 'Sin dirección') +
        (o.courier ? ' · ' + esc(o.courier.name) + ' ' + o.courier.vehicle : '') + '<br>' + esc(o.note) + ' · prometido ' + o.promise + '</p></div>' +
        '<span class="lm-pill ' + o.state + '">' + (o.state === 'late' ? esc(o.note) : LABEL[o.state]) + '</span>';
      b.onclick = function () { focus(o); };
      box.appendChild(b);
    });
    ['all', 'late', 'wait'].forEach(function (k) { var n = k === 'all' ? data.orders.length : data.orders.filter(function (o) { return o.state === k; }).length; var s = root.querySelector('[data-c="' + k + '"]'); if (s) s.textContent = n; });
  }
  function focus(o) {
    var at = o.at || o.from;
    if (!at) { window.location.href = '/admin/orders/' + o.id; return; }
    map.setView(at, Math.max(map.getZoom(), 15));
    L.popup({ maxWidth: 290 }).setLatLng(at).setContent(popupFor(o)).openOn(map);
  }

  function render() {
    var k = data.kpis;
    Object.keys(k).forEach(function (key) { var b = root.querySelector('[data-k="' + key + '"]'); if (b) b.textContent = key === 'median' ? (k.median != null ? k.median + ' min' : '–') : k[key]; });
    root.querySelector('[data-alert="late"]').classList.toggle('on', k.late > 0);
    layers.stores.clearLayers(); layers.paths.clearLayers(); layers.orders.clearLayers(); layers.couriers.clearLayers();
    var pts = [];
    data.stores.forEach(function (s) { L.marker(s.at, { icon: storeIcon(s), title: s.name, zIndexOffset: -100 }).addTo(layers.stores); pts.push(s.at); });
    data.couriers.forEach(function (c) {
      if (c.path.length > 1) L.polyline(c.path, { color: '#6C2BD9', weight: 3.5, opacity: 0.85, dashArray: '8 7' }).addTo(layers.paths);
      var bg = c.free ? '#c4b5fd' : (c.own ? '#16a34a' : '#7C3AED');
      L.marker(c.at, { icon: bubble(c.vehicle, bg, c.name), zIndexOffset: 500 })
        .bindPopup('<b>' + esc(c.name) + '</b><br>' + (c.orders.length ? 'Lleva ' + c.orders.map(function (i) { return '#' + i; }).join(', ') : 'Libre, esperando viajes') +
          (c.seconds_ago != null ? '<br><small>ubicación de hace ' + c.seconds_ago + ' s</small>' : '')).addTo(layers.couriers);
      pts.push(c.at);
    });
    data.orders.forEach(function (o) {
      if (!o.at) return;
      var m = L.marker(o.at, { icon: pin(o), title: '#' + o.id, zIndexOffset: o.state === 'late' ? 900 : (o.state === 'wait' ? 800 : 300) }).addTo(layers.orders);
      m.on('click', function () { focus(o); });
      pts.push(o.at);
    });
    if (!fitted && pts.length) { if (pts.length > 1) map.fitBounds(pts, { padding: [40, 40], maxZoom: 15 }); else map.setView(pts[0], 15); fitted = true; }
    renderList();
    var newLate = data.orders.some(function (o) { return o.state === 'late' && !lateSeen[o.id]; });
    data.orders.forEach(function (o) { if (o.state === 'late') lateSeen[o.id] = 1; });
    if (newLate && !firstLoad && sound) beep();
    firstLoad = false;
    var live = document.getElementById('lm-live'); live.classList.remove('off'); live.title = 'Actualizado ' + data.now;
  }

  function load() {
    fetch('/admin/mapa.json', { credentials: 'same-origin', headers: { 'x-requested-with': 'fetch' } })
      .then(function (r) { if (r.status === 401) { window.location.href = '/admin/login?next=/admin/mapa'; return null; } return r.json(); })
      .then(function (d) { if (!d || !d.orders) return; data = d; render(); })
      .catch(function () { document.getElementById('lm-live').classList.add('off'); });
  }

  root.querySelectorAll('.lm-tabs button').forEach(function (b) {
    b.onclick = function () { filter = b.dataset.f; root.querySelectorAll('.lm-tabs button').forEach(function (x) { x.classList.toggle('on', x === b); }); if (data) renderList(); };
  });
  var sb = document.getElementById('lm-sound');
  function paintSound() { sb.textContent = sound ? '🔊 Avisar atrasos: sí' : '🔈 Avisar atrasos'; sb.setAttribute('aria-pressed', sound ? 'true' : 'false'); sb.classList.toggle('secondary', !sound); }
  sb.onclick = function () { sound = !sound; try { localStorage.setItem('lm-sound', sound ? '1' : '0'); } catch (e) {} if (sound) beep(); paintSound(); };
  paintSound();
  document.getElementById('lm-full').onclick = function () {
    var t = document.documentElement;
    if (document.fullscreenElement) document.exitFullscreen(); else if (t.requestFullscreen) t.requestFullscreen().catch(function () {});
  };
  document.addEventListener('fullscreenchange', function () { document.body.classList.toggle('lm-fullscreen', !!document.fullscreenElement); setTimeout(function () { map.invalidateSize(); }, 200); });
  load(); setInterval(function () { if (!document.hidden) load(); }, 10000);
})();
