/* MY HEALTH — pharmacy map (Leaflet + OpenStreetMap tiles) and optional
 * distance sorting. The device location is requested only when the user
 * presses "Sort by distance", is used only in this page, and is never sent
 * to the MY HEALTH server.
 */
(function () {
  'use strict';
  var t = window.gettext || function (s) { return s; };
  var fmt = window.interpolate || function (s, o) { return s.replace(/%\((\w+)\)s/g, function (m, k) { return o[k]; }); };

  var dataEl = document.getElementById('pharmacy-map-data');
  var mapEl = document.querySelector('[data-map]');
  var cfg = dataEl ? JSON.parse(dataEl.textContent) : null;
  var map = null;
  var markers = {};

  function initMap() {
    if (!mapEl || !cfg) return;
    if (!window.L) {
      var fb = document.querySelector('[data-map-fallback]');
      if (fb) fb.hidden = false;
      mapEl.hidden = true;
      return;
    }
    var points = cfg.points || [];
    var centre = cfg.center || (points.length ? [points[0].lat, points[0].lng] : null);
    if (!centre) { mapEl.hidden = true; return; }
    map = L.map(mapEl, { scrollWheelZoom: false }).setView(centre, points.length === 1 ? 16 : 13);
    L.tileLayer(cfg.tile_url, {
      maxZoom: 19,
      attribution: cfg.attribution,
      // The OSM tile policy requires a Referer; the site default would suppress it.
      referrerPolicy: 'strict-origin-when-cross-origin'
    }).addTo(map);
    var bounds = [];
    points.forEach(function (p) {
      var marker = L.circleMarker([p.lat, p.lng], {
        radius: 9, weight: 3, color: '#fff',
        fillColor: p.demo ? '#d98a12' : '#1f6fd1', fillOpacity: 1
      }).addTo(map);
      var box = document.createElement('div');
      var link = document.createElement('a');
      link.href = (cfg.link_prefix || '/app/pharmacies/') + p.id + '/';
      link.textContent = p.name;
      box.appendChild(link);
      if (p.address) { box.appendChild(document.createElement('br')); box.appendChild(document.createTextNode(p.address)); }
      if (p.demo) { box.appendChild(document.createElement('br')); var d = document.createElement('strong'); d.textContent = cfg.demo_label || t('DEMO — not a real pharmacy'); box.appendChild(d); }
      marker.bindPopup(box);
      markers[p.id] = marker;
      bounds.push([p.lat, p.lng]);
    });
    if (bounds.length > 1) map.fitBounds(bounds, { padding: [30, 30], maxZoom: 15 });
  }

  // ----- distance sorting (client side only) -----
  function distanceKm(a, b) {
    var R = 6371, toRad = Math.PI / 180;
    var dLat = (b[0] - a[0]) * toRad, dLng = (b[1] - a[1]) * toRad;
    var h = Math.sin(dLat / 2) * Math.sin(dLat / 2) +
      Math.cos(a[0] * toRad) * Math.cos(b[0] * toRad) * Math.sin(dLng / 2) * Math.sin(dLng / 2);
    return 2 * R * Math.asin(Math.sqrt(h));
  }

  function sortByDistance(here) {
    document.querySelectorAll('[data-place-list]').forEach(function (list) {
      var items = Array.prototype.slice.call(list.querySelectorAll(':scope > [data-place]'));
      items.forEach(function (item) {
        var lat = parseFloat(item.getAttribute('data-lat'));
        var lng = parseFloat(item.getAttribute('data-lng'));
        var out = item.querySelector('[data-distance]');
        if (isNaN(lat) || isNaN(lng)) { item._d = Infinity; if (out) out.textContent = ' · ' + t('distance unknown'); return; }
        item._d = distanceKm(here, [lat, lng]);
        if (out) out.textContent = ' · ' + fmt(t('%(distance)s away'), { distance: (item._d < 1 ? Math.round(item._d * 1000) + ' m' : item._d.toFixed(1) + ' km') }, true);
      });
      items.sort(function (a, b) { return a._d - b._d; }).forEach(function (item) { list.appendChild(item); });
    });
    if (map && window.L) {
      L.circleMarker(here, { radius: 7, weight: 2, color: '#fff', fillColor: '#2fbf8f', fillOpacity: 1 })
        .addTo(map).bindPopup(t('You (only shown in your browser)'));
    }
  }

  document.querySelectorAll('[data-locate]').forEach(function (button) {
    var note = document.querySelector('[data-locate-note]');
    if (!('geolocation' in navigator)) { button.hidden = true; return; }
    button.addEventListener('click', function () {
      button.disabled = true;
      if (note) note.textContent = t('Asking your browser for your location…');
      navigator.geolocation.getCurrentPosition(function (pos) {
        sortByDistance([pos.coords.latitude, pos.coords.longitude]);
        if (note) note.textContent = t('Sorted by straight-line distance from you. Your location was not sent anywhere.');
        button.disabled = false;
      }, function () {
        if (note) note.textContent = t('Location not available or not allowed. The list stays as it is.');
        button.disabled = false;
      }, { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 });
    });
  });

  if (document.readyState === 'complete') initMap();
  else window.addEventListener('load', initMap);
})();
