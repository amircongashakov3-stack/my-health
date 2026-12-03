/* MY HEALTH — interactive line charts (vanilla SVG, no libraries).
 *
 * One y-axis per chart, 2px lines, crosshair + tooltip on hover/focus,
 * keyboard navigation (← →), legend + direct labels for two series, and a
 * data-table view so no value depends on colour or hover alone.
 */
(function () {
  'use strict';
  var t = window.gettext || function (s) { return s; };
  var fmt = window.interpolate || function (s, o) { return s.replace(/%\((\w+)\)s/g, function (m, k) { return o[k]; }); };

  var dataEl = document.getElementById('health-chart-data');
  if (!dataEl) return;
  var payload = JSON.parse(dataEl.textContent);
  var tz = payload.timezone || undefined;
  var SVG = 'http://www.w3.org/2000/svg';

  // Categorical slots 1 and 3 of the validated reference palette.
  var SERIES = {
    single: [{ key: 'v', name: null, color: 'var(--series-1)' }],
    blood_pressure: [
      { key: 'v', name: t('Systolic'), color: 'var(--series-1)' },
      { key: 'v2', name: t('Diastolic'), color: 'var(--series-3)' }
    ]
  };
  var PLACES = { weight: 1, blood_pressure: 0, pulse: 0, sleep: 1, systolic: 0, diastolic: 0 };
  var MIN_SPAN = { weight: 2, blood_pressure: 20, pulse: 10, sleep: 2, systolic: 20, diastolic: 20 };

  function fmtDate(d, withTime) {
    var opts = { day: 'numeric', month: 'short', timeZone: tz };
    if (withTime) { opts.year = 'numeric'; opts.hour = '2-digit'; opts.minute = '2-digit'; }
    try { return new Intl.DateTimeFormat(document.documentElement.lang || 'en-GB', opts).format(d); }
    catch (e) { return d.toLocaleDateString(); }
  }

  function el(tag, attrs, parent) {
    var node = document.createElementNS(SVG, tag);
    Object.keys(attrs || {}).forEach(function (k) { node.setAttribute(k, attrs[k]); });
    if (parent) parent.appendChild(node);
    return node;
  }

  function niceTicks(min, max, count) {
    if (min === max) { min -= 1; max += 1; }
    var span = max - min;
    var step = Math.pow(10, Math.floor(Math.log10(span / count)));
    var err = (span / count) / step;
    if (err >= 7.5) step *= 10; else if (err >= 3.5) step *= 5; else if (err >= 1.5) step *= 2;
    var lo = Math.floor(min / step) * step;
    var hi = Math.ceil(max / step) * step;
    var ticks = [];
    for (var v = lo; v <= hi + step / 2; v += step) ticks.push(Number(v.toFixed(6)));
    return ticks;
  }

  function emptyState(body, kind, label) {
    body.innerHTML = '';
    var wrap = document.createElement('div');
    wrap.className = 'chart-empty';
    var p = document.createElement('p');
    p.textContent = fmt(t('No records of this kind in this period: %(label)s.'), { label: label }, true);
    var a = document.createElement('a');
    a.href = payload.add_url + '?kind=' + encodeURIComponent(kind);
    a.textContent = t('Add a record');
    wrap.appendChild(p);
    wrap.appendChild(a);
    body.appendChild(wrap);
  }

  function buildTable(card, data, series, unit, places) {
    var details = card.querySelector('.chart-table');
    if (details) details.remove();
    details = document.createElement('details');
    details.className = 'chart-table';
    var summary = document.createElement('summary');
    summary.textContent = t('Show data table');
    details.appendChild(summary);
    var wrap = document.createElement('div');
    wrap.className = 'table-wrap';
    var table = document.createElement('table');
    table.className = 'data-table data-table--compact';
    var thead = table.createTHead().insertRow();
    var th = document.createElement('th');
    th.textContent = t('Date');
    thead.appendChild(th);
    series.forEach(function (s) {
      var h = document.createElement('th');
      h.className = 'num';
      h.textContent = (s.name || t('Value')) + ' (' + unit + ')';
      thead.appendChild(h);
    });
    var tbody = table.createTBody();
    data.slice().reverse().forEach(function (pt) {
      var row = tbody.insertRow();
      row.insertCell().textContent = fmtDate(pt.date, true);
      series.forEach(function (s) {
        var c = row.insertCell();
        c.className = 'num';
        c.textContent = pt[s.key] == null ? '—' : pt[s.key].toFixed(places);
      });
    });
    wrap.appendChild(table);
    details.appendChild(wrap);
    card.appendChild(details);
  }

  function render(card) {
    var kind = card.getAttribute('data-chart');
    var body = card.querySelector('[data-chart-body]');
    var info = payload.series[kind];
    if (!info) return;
    var series = kind === 'blood_pressure' ? SERIES.blood_pressure : SERIES.single;
    var places = PLACES[kind];
    var data = info.points.map(function (p) {
      return { date: new Date(p.t), v: p.v, v2: p.v2 == null ? null : p.v2 };
    });
    if (!data.length) {
      var oldTable = card.querySelector('.chart-table');
      if (oldTable) oldTable.remove();
      emptyState(body, kind, info.label);
      return;
    }

    body.innerHTML = '';
    if (series.length > 1) {
      var legend = document.createElement('div');
      legend.className = 'chart-legend';
      series.forEach(function (s) {
        var item = document.createElement('span');
        item.className = 'chart-legend__item';
        var key = document.createElement('span');
        key.className = 'chart-legend__key';
        key.style.background = s.color;
        item.appendChild(key);
        item.appendChild(document.createTextNode(s.name));
        legend.appendChild(item);
      });
      body.appendChild(legend);
    }

    var width = Math.max(body.clientWidth, 260);
    var height = 220;
    var m = { top: 12, right: series.length > 1 ? 70 : 16, bottom: 28, left: 44 };
    var iw = width - m.left - m.right;
    var ih = height - m.top - m.bottom;

    var values = [];
    data.forEach(function (d) { series.forEach(function (s) { if (d[s.key] != null) values.push(d[s.key]); }); });
    var lo = Math.min.apply(null, values), hi = Math.max.apply(null, values);
    // A minimum visible span keeps small day-to-day variation from looking dramatic.
    var minSpan = MIN_SPAN[kind] || 1;
    if (hi - lo < minSpan) {
      var mid = (hi + lo) / 2;
      lo = Math.max(0, mid - minSpan / 2);
      hi = lo + minSpan;
    }
    var ticks = niceTicks(lo, hi, 4);
    var yMin = ticks[0], yMax = ticks[ticks.length - 1];
    var t0 = data[0].date.getTime(), t1 = data[data.length - 1].date.getTime();
    if (t0 === t1) { t0 -= 43200000; t1 += 43200000; }

    var x = function (d) { return m.left + (d.getTime() - t0) / (t1 - t0) * iw; };
    var y = function (v) { return m.top + ih - (v - yMin) / (yMax - yMin) * ih; };

    var svg = el('svg', {
      width: width, height: height, viewBox: '0 0 ' + width + ' ' + height,
      role: 'img', 'aria-label': fmt(t('%(label)s chart, %(count)s records, %(period)s'), { label: info.label, count: data.length, period: payload.period_label }, true)
    });
    svg.classList.add('chart-svg');

    // Grid + y labels (recessive)
    ticks.forEach(function (t) {
      el('line', { x1: m.left, x2: m.left + iw, y1: y(t), y2: y(t), class: 'chart-gridline' }, svg);
      var label = el('text', { x: m.left - 8, y: y(t) + 4, 'text-anchor': 'end', class: 'chart-axis' }, svg);
      label.textContent = t.toFixed(places > 0 && (yMax - yMin) < 10 ? 1 : 0);
    });
    // X labels: first, middle, last
    var xTicks = data.length > 2 ? [data[0], data[Math.floor((data.length - 1) / 2)], data[data.length - 1]] : data;
    xTicks.forEach(function (d, i) {
      var anchor = xTicks.length === 1 ? 'middle' : (i === 0 ? 'start' : (i === xTicks.length - 1 ? 'end' : 'middle'));
      var lbl = el('text', { x: x(d.date), y: height - 8, 'text-anchor': anchor, class: 'chart-axis' }, svg);
      lbl.textContent = fmtDate(d.date, false);
    });

    // Lines + points
    series.forEach(function (s) {
      var pts = data.filter(function (d) { return d[s.key] != null; });
      if (pts.length > 1) {
        var dAttr = pts.map(function (d, i) { return (i ? 'L' : 'M') + x(d.date).toFixed(1) + ' ' + y(d[s.key]).toFixed(1); }).join(' ');
        el('path', { d: dAttr, class: 'chart-line', style: 'stroke:' + s.color }, svg);
      }
      if (pts.length <= 60) {
        pts.forEach(function (d) {
          el('circle', { cx: x(d.date), cy: y(d[s.key]), r: 3, class: 'chart-dot', style: 'fill:' + s.color }, svg);
        });
      }
      if (s.name) { // direct label at the line end
        var last = pts[pts.length - 1];
        var tl = el('text', { x: x(last.date) + 8, y: y(last[s.key]) + 4, class: 'chart-direct' }, svg);
        tl.textContent = s.name;
      }
    });

    // Hover layer
    var cross = el('line', { y1: m.top, y2: m.top + ih, class: 'chart-cross', visibility: 'hidden' }, svg);
    var markers = series.map(function (s) {
      return el('circle', { r: 5, class: 'chart-marker', style: 'fill:' + s.color, visibility: 'hidden' }, svg);
    });
    var hit = el('rect', { x: m.left, y: m.top, width: iw, height: ih, fill: 'transparent', tabindex: 0,
      'aria-label': t('Use left and right arrow keys to read values') }, svg);
    hit.classList.add('chart-hit');
    body.appendChild(svg);

    var tip = document.createElement('div');
    tip.className = 'chart-tip';
    tip.hidden = true;
    body.appendChild(tip);

    var index = data.length - 1;
    function show(i) {
      index = Math.max(0, Math.min(data.length - 1, i));
      var d = data[index];
      var px = x(d.date);
      cross.setAttribute('x1', px); cross.setAttribute('x2', px);
      cross.setAttribute('visibility', 'visible');
      series.forEach(function (s, k) {
        if (d[s.key] == null) { markers[k].setAttribute('visibility', 'hidden'); return; }
        markers[k].setAttribute('cx', px);
        markers[k].setAttribute('cy', y(d[s.key]));
        markers[k].setAttribute('visibility', 'visible');
      });
      tip.textContent = '';
      var when = document.createElement('div');
      when.className = 'chart-tip__date';
      when.textContent = fmtDate(d.date, true);
      tip.appendChild(when);
      series.forEach(function (s) {
        var row = document.createElement('div');
        row.className = 'chart-tip__row';
        if (s.name) {
          var key = document.createElement('span');
          key.className = 'chart-tip__key';
          key.style.background = s.color;
          row.appendChild(key);
        }
        var val = document.createElement('strong');
        val.textContent = d[s.key] == null ? '—' : d[s.key].toFixed(places) + ' ' + info.unit;
        row.appendChild(val);
        if (s.name) row.appendChild(document.createTextNode(' ' + s.name));
        tip.appendChild(row);
      });
      tip.hidden = false;
      var tipW = tip.offsetWidth;
      var left = px + 12;
      if (left + tipW > width) left = px - tipW - 12;
      tip.style.left = Math.max(0, left) + 'px';
      tip.style.top = (m.top + (body.querySelector('.chart-legend') ? 30 : 0)) + 'px';
    }
    function hide() {
      cross.setAttribute('visibility', 'hidden');
      markers.forEach(function (mk) { mk.setAttribute('visibility', 'hidden'); });
      tip.hidden = true;
    }
    function nearest(clientX) {
      var rect = svg.getBoundingClientRect();
      var px = (clientX - rect.left) * (width / rect.width);
      var best = 0, bestDist = Infinity;
      data.forEach(function (d, i) {
        var dist = Math.abs(x(d.date) - px);
        if (dist < bestDist) { bestDist = dist; best = i; }
      });
      return best;
    }
    hit.addEventListener('pointermove', function (e) { show(nearest(e.clientX)); });
    hit.addEventListener('pointerleave', hide);
    hit.addEventListener('focus', function () { show(index); });
    hit.addEventListener('blur', hide);
    hit.addEventListener('keydown', function (e) {
      if (e.key === 'ArrowLeft') { show(index - 1); e.preventDefault(); }
      if (e.key === 'ArrowRight') { show(index + 1); e.preventDefault(); }
      if (e.key === 'Escape') hide();
    });

    buildTable(card, data, series, info.unit, places);
  }

  var cards = document.querySelectorAll('[data-chart]');
  function renderAll() { cards.forEach(render); }
  renderAll();

  var lastWidth = null;
  var timer;
  window.addEventListener('resize', function () {
    clearTimeout(timer);
    timer = setTimeout(function () {
      var w = cards.length ? cards[0].clientWidth : 0;
      if (w !== lastWidth) { lastWidth = w; renderAll(); }
    }, 150);
  });
})();
