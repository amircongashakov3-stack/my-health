/* MY HEALTH — Health Analytics bar chart (vanilla SVG, no libraries, no CDN).
 * Values are percentages computed on the server; a bar with no past doses is
 * drawn as "—" (no data), never as 0. Text is set with textContent only.
 * Every bar has an accessible label; the data table is in the page.
 */
(function () {
  'use strict';
  var t = window.gettext || function (s) { return s; };
  var fmt = window.interpolate || function (s, o) { return s.replace(/%\((\w+)\)s/g, function (m, k) { return o[k]; }); };
  var dataEl = document.getElementById('analytics-bars');
  var card = document.querySelector('[data-bar-chart]');
  if (!dataEl || !card) return;
  var cfg = JSON.parse(dataEl.textContent);
  var body = card.querySelector('[data-chart-body]');
  var SVG = 'http://www.w3.org/2000/svg';

  function el(tag, attrs, parent) {
    var n = document.createElementNS(SVG, tag);
    Object.keys(attrs).forEach(function (k) { n.setAttribute(k, attrs[k]); });
    if (parent) parent.appendChild(n);
    return n;
  }

  function render() {
    body.textContent = '';
    var bars = cfg.bars || [];
    if (!bars.length) {
      var p = document.createElement('p');
      p.className = 'muted small';
      p.textContent = t('No doses in this period.');
      body.appendChild(p);
      return;
    }
    var width = Math.max(body.clientWidth || 320, 280), height = 220;
    var pad = { l: 36, r: 8, t: 10, b: 34 };
    var plotW = width - pad.l - pad.r, plotH = height - pad.t - pad.b;
    var svg = el('svg', { viewBox: '0 0 ' + width + ' ' + height, width: '100%', height: height, role: 'img',
                          class: 'chart-svg', 'aria-label': cfg.title }, body);
    [0, 25, 50, 75, 100].forEach(function (v) {
      var y = pad.t + plotH - plotH * v / 100;
      el('line', { x1: pad.l, x2: width - pad.r, y1: y, y2: y, class: 'chart-gridline' }, svg);
      var tx = el('text', { x: pad.l - 6, y: y + 4, 'text-anchor': 'end', class: 'chart-axis' }, svg);
      tx.textContent = v + '%';
    });
    var step = plotW / bars.length, barW = Math.max(3, Math.min(28, step * 0.7));
    var labelEvery = Math.ceil(bars.length / Math.max(1, Math.floor(plotW / 48)));
    bars.forEach(function (b, i) {
      var x = pad.l + i * step + (step - barW) / 2;
      var g = el('g', { tabindex: '0', role: 'img',
                        'aria-label': b.label + ': ' + (b.value === null ? t('no past doses') : b.value + '%') + '. ' + b.detail }, svg);
      if (b.value === null) {
        var dash = el('text', { x: x + barW / 2, y: pad.t + plotH - 4, 'text-anchor': 'middle', class: 'chart-axis' }, g);
        dash.textContent = '—';
      } else {
        var h = plotH * b.value / 100;
        el('rect', { x: x, y: pad.t + plotH - h, width: barW, height: Math.max(h, 1), rx: 3,
                     fill: 'var(--series-1, #1f6fd1)' }, g);
      }
      var title = el('title', {}, g);
      title.textContent = b.label + ': ' + (b.value === null ? '—' : b.value + '%') + ' — ' + b.detail;
      if (i % labelEvery === 0) {
        var lab = el('text', { x: x + barW / 2, y: height - 14, 'text-anchor': 'middle', class: 'chart-axis' }, svg);
        lab.textContent = b.label;
      }
    });
  }
  render();
  var timer;
  window.addEventListener('resize', function () { clearTimeout(timer); timer = setTimeout(render, 150); });
})();
