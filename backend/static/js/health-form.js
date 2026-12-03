/* MY HEALTH — measurement form: adapt label, unit and fields to the type. */
(function () {
  'use strict';
  var form = document.querySelector('[data-measurement-form]');
  var metaEl = document.getElementById('kind-meta');
  if (!form || !metaEl) return;
  var meta = JSON.parse(metaEl.textContent);
  var kindInput = form.querySelector('#id_kind');
  var value = form.querySelector('#id_value');
  var label = form.querySelector('[data-value-label]');
  var unit = form.querySelector('[data-unit]');

  function apply() {
    var kind = kindInput ? kindInput.value : '';
    var m = meta[kind];
    form.querySelectorAll('[data-only]').forEach(function (el) {
      var show = el.getAttribute('data-only') === kind;
      el.hidden = !show;
      el.querySelectorAll('input, select, textarea').forEach(function (i) { i.disabled = !show; });
    });
    if (!m) {
      if (label) label.textContent = (window.gettext || function (s) { return s; })('Value');
      if (unit) unit.textContent = '';
      return;
    }
    if (label) label.textContent = m.value_label;
    if (unit) unit.textContent = m.unit;
    value.min = m.min;
    value.max = m.max;
    value.step = m.step;
  }

  if (kindInput) kindInput.addEventListener('change', apply);
  apply();
})();
