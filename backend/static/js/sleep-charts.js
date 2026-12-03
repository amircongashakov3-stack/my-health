/* MY HEALTH — Sleep & Recovery charts (vanilla SVG, no libraries, no CDN).
 * Data comes from the server (#sleep-chart-data). Days without a record are drawn as gaps —
 * never as 0. Bars below the recommended range are amber AND marked with "▼" in their label,
 * so meaning never depends on colour alone. Text is set with textContent only.
 */
(function () {
  'use strict';
  var dataEl = document.getElementById('sleep-chart-data');
  if (!dataEl) return;
  var t = window.gettext || function (s) { return s; };
  var fmt = window.interpolate || function (s, o) { return s.replace(/%\((\w+)\)s/g, function (m, k) { return o[k]; }); };
  var cfg = JSON.parse(dataEl.textContent);
  var SVG = 'http://www.w3.org/2000/svg';
  var W = 640, H = 220, L = 38, R = 10, T = 12, B = 30;   // W is set to the card's real width per render

  function el(tag, attrs, parent, text) {
    var n = document.createElementNS(SVG, tag);
    Object.keys(attrs || {}).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    if (text !== undefined) n.textContent = text;
    if (parent) parent.appendChild(n);
    return n;
  }
  function hm(min) { var h = Math.floor(min / 60), m = Math.round(min % 60); return h + ':' + (m < 10 ? '0' : '') + m; }
  function dur(min) { return fmt(t('%(h)s h %(m)s min'), {h: Math.floor(min / 60), m: Math.round(min % 60)}, true); }
  function shortDate(iso) { var d = new Date(iso + 'T12:00:00'); return d.toLocaleDateString(document.documentElement.lang || undefined, {day: 'numeric', month: 'short'}); }
  function svgRoot(body, label) {
    body.textContent = '';
    var s = el('svg', {viewBox: '0 0 ' + W + ' ' + H, class: 'sleep-chart-svg', role: 'img', 'aria-label': label}, body);
    return s;
  }
  function empty(body) {
    body.textContent = '';
    var p = document.createElement('p'); p.className = 'muted small'; p.textContent = t('No records in this period.'); body.appendChild(p);
  }
  function legend(body, items) {
    var d = document.createElement('div'); d.className = 'sleep-chart-legend';
    items.forEach(function (it) {
      var s = document.createElement('span'); var i = document.createElement('i'); i.style.background = it[0]; if (it[2] === 'circle') i.style.borderRadius = '50%';
      s.appendChild(i); s.appendChild(document.createTextNode(it[1])); d.appendChild(s);
    });
    body.appendChild(d);
  }
  function yAxis(svg, max, step, label) {
    var plotH = H - T - B;
    for (var v = 0; v <= max + 1e-9; v += step) {
      var y = T + plotH - v / max * plotH;
      el('line', {x1: L, x2: W - R, y1: y, y2: y, class: 'axis'}, svg);
      el('text', {x: L - 6, y: y + 4, 'text-anchor': 'end'}, svg, label(v));
    }
  }

  function bars(body, rows, band, title) {
    var withValue = rows.filter(function (r) { return r.v !== null && r.v !== undefined; });
    if (!withValue.length) return empty(body);
    var maxV = Math.max.apply(null, withValue.map(function (r) { return r.v; }).concat([band && band.max ? band.max : 0, band && band.min ? band.min + 60 : 0]));
    var maxH = Math.ceil(maxV / 60 / 2) * 2 || 2;
    var svg = svgRoot(body, title);
    var plotH = H - T - B, plotW = W - L - R, n = rows.length, slot = plotW / n;
    if (band && band.min) {
      var top = band.max ? band.max : maxH * 60;
      var yTop = T + plotH - top / 60 / maxH * plotH, yBot = T + plotH - band.min / 60 / maxH * plotH;
      el('rect', {x: L, y: yTop, width: plotW, height: yBot - yTop, class: 'band'}, svg);
    }
    yAxis(svg, maxH, maxH > 10 ? 4 : 2, function (v) { return v + t('h'); });
    var every = Math.max(1, Math.ceil(n / Math.max(3, Math.floor(W / 70))));
    rows.forEach(function (r, i) {
      var x = L + i * slot;
      if (r.v !== null && r.v !== undefined) {
        var h = r.v / 60 / maxH * plotH;
        var below = r.c === 'below';
        var g = el('g', {}, svg);
        el('rect', {x: x + slot * 0.15, y: T + plotH - h, width: Math.max(1, slot * 0.7), height: h, rx: Math.min(3, slot * 0.2), class: 'bar' + (below ? ' bar--below' : '')}, g);
        el('title', {}, g, shortDate(r.x) + ': ' + dur(r.v) + (below ? ' ▼ ' + t('below the recommended range') : '') + (r.n ? ' (' + fmt(t('%(n)s recorded days'), {n: r.n}, true) + ')' : ''));
      }
      if (i % every === 0) el('text', {x: x + slot / 2, y: H - 10, 'text-anchor': 'middle'}, svg, shortDate(r.x));
    });
    legend(body, [['var(--blue-500)', t('Recorded sleep')], ['var(--amber-500)', '▼ ' + t('Below the recommended range')]].concat(
      band && band.min ? [['var(--green-100)', t('Recommended range')]] : []));
  }

  function quality(body, rows, title) {
    if (!rows.length) return empty(body);
    var svg = svgRoot(body, title), plotH = H - T - B, plotW = W - L - R;
    yAxis(svg, 5, 1, function (v) { return v ? String(v) : ''; });
    var first = new Date(rows[0].x).getTime(), last = new Date(rows[rows.length - 1].x).getTime(), span = Math.max(1, last - first);
    var pts = rows.map(function (r) { return [L + (new Date(r.x).getTime() - first) / span * (plotW - 10) + 5, T + plotH - r.v / 5 * plotH, r]; });
    el('polyline', {points: pts.map(function (p) { return p[0] + ',' + p[1]; }).join(' '), class: 'line'}, svg);
    pts.forEach(function (p) { var g = el('g', {}, svg); el('circle', {cx: p[0], cy: p[1], r: 4, class: 'dot'}, g); el('title', {}, g, shortDate(p[2].x) + ': ' + p[2].v + '/5'); });
    el('text', {x: L, y: H - 10}, svg, shortDate(rows[0].x));
    el('text', {x: W - R, y: H - 10, 'text-anchor': 'end'}, svg, shortDate(rows[rows.length - 1].x));
  }

  function times(body, bed, wake, title) {
    if (!bed.length && !wake.length) return empty(body);
    // Axis from 12:00 to 12:00 next day, so evening bedtimes and morning wake-ups sit on one scale.
    function pos(hhmm) { var p = hhmm.split(':'); var m = (+p[0]) * 60 + (+p[1]); return (m - 720 + 1440) % 1440; }
    var svg = svgRoot(body, title), plotH = H - T - B, plotW = W - L - R;
    for (var k = 0; k <= 4; k++) {
      var y = T + k / 4 * plotH;
      el('line', {x1: L, x2: W - R, y1: y, y2: y, class: 'axis'}, svg);
      el('text', {x: L - 6, y: y + 4, 'text-anchor': 'end'}, svg, hm((720 + k * 360) % 1440));
    }
    var all = bed.concat(wake).map(function (r) { return new Date(r.x).getTime(); });
    var first = Math.min.apply(null, all), last = Math.max.apply(null, all), span = Math.max(1, last - first);
    function draw(rows, cls, label) {
      rows.forEach(function (r) {
        var x = L + (new Date(r.x).getTime() - first) / span * (plotW - 10) + 5, y = T + pos(r.t) / 1440 * plotH;
        var g = el('g', {}, svg);
        if (cls === 'dot--wake') el('rect', {x: x - 4, y: y - 4, width: 8, height: 8, class: 'dot ' + cls}, g);
        else el('circle', {cx: x, cy: y, r: 4, class: 'dot'}, g);
        el('title', {}, g, shortDate(r.x) + ' — ' + label + ' ' + r.t);
      });
    }
    draw(bed, 'dot', t('Fell asleep'));
    draw(wake, 'dot--wake', t('Woke up'));
    legend(body, [['var(--blue-500)', t('Fell asleep'), 'circle'], ['var(--amber-500)', t('Woke up')]]);
  }

  function renderAll() {
  document.querySelectorAll('[data-sleep-chart]').forEach(function (card) {
    var body = card.querySelector('[data-chart-body]');
    W = Math.max(260, Math.round(body.clientWidth || 640));      // real pixels → legible labels on phones
    var kind = card.getAttribute('data-sleep-chart');
    var title = (card.querySelector('h3') || {}).textContent || '';
    if (kind === 'daily') bars(body, cfg.daily, cfg.band, title);
    else if (kind === 'weekly') bars(body, cfg.weekly, cfg.band, title);
    else if (kind === 'monthly') bars(body, cfg.monthly, cfg.band, title);
    else if (kind === 'quality') quality(body, cfg.quality, title);
    else if (kind === 'times') times(body, cfg.bedtime, cfg.wake, title);
  });
  }
  renderAll();
  var timer, lastWidth = window.innerWidth;
  window.addEventListener('resize', function () {
    if (window.innerWidth === lastWidth) return;
    lastWidth = window.innerWidth;
    clearTimeout(timer);
    timer = setTimeout(renderAll, 150);
  });
})();
