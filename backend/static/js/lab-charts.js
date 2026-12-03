/* MY HEALTH — trend of one lab test (vanilla SVG).
 * Only numeric, exact values are plotted (values written with < or > are in
 * the table). Each point carries the range printed by ITS laboratory; there
 * is no general "normal" band. Hover/focus (← →) shows a tooltip.
 */
(function () {
  'use strict';
  var t = window.gettext || function (s) { return s; };
  var fmt = window.interpolate || function (s, o) { return s.replace(/%\((\w+)\)s/g, function (m, k) { return o[k]; }); };
  var dataEl = document.getElementById('lab-chart-data');
  var card = document.querySelector('[data-lab-chart]');
  if (!dataEl || !card) return;
  var cfg = JSON.parse(dataEl.textContent);
  var body = card.querySelector('[data-chart-body]');
  var SVG = 'http://www.w3.org/2000/svg';
  var FLAG = { above: t('Above lab range'), below: t('Below lab range'), within: t('Within lab range'),
               unknown: t('Range unknown'), not_numeric: t('Text result') };

  function el(tag, attrs, parent) {
    var n = document.createElementNS(SVG, tag);
    Object.keys(attrs).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    if (parent) parent.appendChild(n);
    return n;
  }
  function fmtDate(iso) {
    var d = new Date(iso + 'T00:00:00');
    return isNaN(d) ? iso : d.toLocaleDateString(document.documentElement.lang || 'en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
  }
  function ticks(min, max) {
    if (min === max) { min -= 1; max += 1; }
    var span = max - min, step = Math.pow(10, Math.floor(Math.log10(span / 4))), err = span / 4 / step;
    if (err >= 7.5) step *= 10; else if (err >= 3.5) step *= 5; else if (err >= 1.5) step *= 2;
    var out = [];
    for (var v = Math.floor(min / step) * step; v <= Math.ceil(max / step) * step + step / 2; v += step) out.push(+v.toFixed(6));
    return out;
  }

  function render() {
    var pts = (cfg.points || []).filter(function (p) { return p.value !== null && !p.qualifier && p.date; });
    body.innerHTML = '';
    if (pts.length === 0) {
      var p = document.createElement('p');
      p.className = 'chart-empty';
      p.textContent = t('No plain numeric results to draw. See the table below.');
      body.appendChild(p);
      return;
    }
    var width = Math.max(body.clientWidth, 260), height = 240;
    var m = { top: 14, right: 18, bottom: 30, left: 48 };
    var iw = width - m.left - m.right, ih = height - m.top - m.bottom;
    var vals = [];
    pts.forEach(function (p) { vals.push(p.value); if (p.range_low !== null) vals.push(p.range_low); if (p.range_high !== null) vals.push(p.range_high); });
    var tk = ticks(Math.min.apply(null, vals), Math.max.apply(null, vals));
    var yMin = tk[0], yMax = tk[tk.length - 1];
    var times = pts.map(function (p) { return new Date(p.date + 'T00:00:00').getTime(); });
    var t0 = Math.min.apply(null, times), t1 = Math.max.apply(null, times);
    if (t0 === t1) { t0 -= 86400000 * 15; t1 += 86400000 * 15; }
    var x = function (t) { return m.left + (t - t0) / (t1 - t0) * iw; };
    var y = function (v) { return m.top + ih - (v - yMin) / (yMax - yMin) * ih; };
    var svg = el('svg', { width: width, height: height, viewBox: '0 0 ' + width + ' ' + height, role: 'img',
      'aria-label': fmt(t('%(name)s: %(count)s results over time'), { name: cfg.name, count: pts.length }, true) });
    svg.classList.add('chart-svg');
    tk.forEach(function (t) {
      el('line', { x1: m.left, x2: m.left + iw, y1: y(t), y2: y(t), class: 'chart-gridline' }, svg);
      el('text', { x: m.left - 8, y: y(t) + 4, 'text-anchor': 'end', class: 'chart-axis' }, svg).textContent = String(t);
    });
    // Each laboratory's own range for that result, as a thin band behind the point.
    pts.forEach(function (p, i) {
      if (p.range_low === null && p.range_high === null) return;
      var top = y(p.range_high !== null ? p.range_high : yMax), bottom = y(p.range_low !== null ? p.range_low : yMin);
      el('rect', { x: x(times[i]) - 6, y: top, width: 12, height: Math.max(bottom - top, 1), rx: 3, class: 'lab-range' }, svg);
    });
    if (pts.length > 1) {
      el('path', { d: pts.map(function (p, i) { return (i ? 'L' : 'M') + x(times[i]).toFixed(1) + ' ' + y(p.value).toFixed(1); }).join(' '),
        class: 'chart-line', style: 'stroke:var(--series-1)' }, svg);
    }
    pts.forEach(function (p, i) {
      var c = el('circle', { cx: x(times[i]), cy: y(p.value), r: 5, class: 'chart-dot lab-dot lab-dot--' + p.flag, style: 'fill:var(--series-1)' }, svg);
      if (p.flag === 'above' || p.flag === 'below') c.setAttribute('r', 6);
    });
    [pts[0], pts[pts.length - 1]].forEach(function (p, k) {
      var t = new Date(p.date + 'T00:00:00').getTime();
      el('text', { x: x(t), y: height - 8, 'text-anchor': k ? 'end' : 'start', class: 'chart-axis' }, svg).textContent = fmtDate(p.date);
    });
    var cross = el('line', { y1: m.top, y2: m.top + ih, class: 'chart-cross', visibility: 'hidden' }, svg);
    var hit = el('rect', { x: m.left, y: m.top, width: iw, height: ih, fill: 'transparent', tabindex: 0,
      'aria-label': t('Use left and right arrow keys to read values') }, svg);
    hit.classList.add('chart-hit');
    body.appendChild(svg);
    var tip = document.createElement('div');
    tip.className = 'chart-tip'; tip.hidden = true; body.appendChild(tip);
    var idx = pts.length - 1;
    function show(i) {
      idx = Math.max(0, Math.min(pts.length - 1, i));
      var p = pts[idx], px = x(times[idx]);
      cross.setAttribute('x1', px); cross.setAttribute('x2', px); cross.setAttribute('visibility', 'visible');
      tip.textContent = '';
      [[fmtDate(p.date), 'chart-tip__date'], [p.value_text + ' ' + (p.unit || ''), 'chart-tip__row strong'],
       [t('Lab range:') + ' ' + (p.range_text || t('not printed')), 'chart-tip__row'], [FLAG[p.flag] || '', 'chart-tip__row']]
        .forEach(function (row) { var d = document.createElement('div'); d.className = row[1]; d.textContent = row[0]; tip.appendChild(d); });
      tip.hidden = false;
      var left = px + 12; if (left + tip.offsetWidth > width) left = px - tip.offsetWidth - 12;
      tip.style.left = Math.max(0, left) + 'px'; tip.style.top = m.top + 'px';
    }
    function hide() { cross.setAttribute('visibility', 'hidden'); tip.hidden = true; }
    hit.addEventListener('pointermove', function (e) {
      var r = svg.getBoundingClientRect(), px = (e.clientX - r.left) * (width / r.width), best = 0, bd = Infinity;
      times.forEach(function (t, i) { var d = Math.abs(x(t) - px); if (d < bd) { bd = d; best = i; } });
      show(best);
    });
    hit.addEventListener('pointerleave', hide);
    hit.addEventListener('focus', function () { show(idx); });
    hit.addEventListener('blur', hide);
    hit.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowLeft') { show(idx - 1); e.preventDefault(); }
      if (e.key === 'ArrowRight') { show(idx + 1); e.preventDefault(); }
    });
  }
  render();
  var last = body.clientWidth;
  window.addEventListener('resize', function () { if (body.clientWidth !== last) { last = body.clientWidth; render(); } });
})();
