/* MY HEALTH — prescription scanner and review form. */
(function () {
  'use strict';

  // ----- Scan page -----
  var scanForm = document.querySelector('[data-scan-form]');
  if (scanForm) {
    var consent = scanForm.querySelector('[data-consent]');
    var methods = scanForm.querySelectorAll('[data-method]');
    var syncConsent = function () {
      var chosen = scanForm.querySelector('[data-method]:checked');
      if (consent) consent.hidden = !(chosen && chosen.value === 'ai');
    };
    methods.forEach(function (m) { m.addEventListener('change', syncConsent); });
    syncConsent();

    var input = scanForm.querySelector('[data-file-input]');
    var zone = scanForm.querySelector('[data-dropzone]');
    var title = scanForm.querySelector('[data-dropzone-title]');
    var showName = function () {
      if (input.files && input.files[0]) {
        title.textContent = input.files[0].name;
        zone.classList.add('has-file');
      }
    };
    if (input && zone) {
      input.addEventListener('change', showName);
      ['dragenter', 'dragover'].forEach(function (ev) {
        zone.addEventListener(ev, function (e) { e.preventDefault(); zone.classList.add('is-over'); });
      });
      ['dragleave', 'drop'].forEach(function (ev) {
        zone.addEventListener(ev, function (e) { e.preventDefault(); zone.classList.remove('is-over'); });
      });
      zone.addEventListener('drop', function (e) {
        if (e.dataTransfer && e.dataTransfer.files.length) {
          input.files = e.dataTransfer.files;
          showName();
        }
      });
    }

    var submit = scanForm.querySelector('[data-submit]');
    scanForm.addEventListener('submit', function () {
      if (submit) {
        submit.disabled = true;
        submit.textContent = (window.gettext || function (s) { return s; })('Reading the document…');
      }
    });
  }

  // ----- Review page -----
  var reviewForm = document.querySelector('[data-review-form]');
  if (reviewForm) {
    var list = reviewForm.querySelector('[data-items]');
    var template = reviewForm.querySelector('[data-item-template]');
    var total = reviewForm.querySelector('input[name="items-TOTAL_FORMS"]');
    var addBtn = reviewForm.querySelector('[data-add-item]');

    var renumber = function () {
      var n = 0;
      list.querySelectorAll('[data-item]').forEach(function (item) {
        if (item.classList.contains('is-removed')) return;
        n += 1;
        var num = item.querySelector('[data-item-number]');
        if (num) num.textContent = n;
      });
      var empty = list.querySelector('[data-items-empty]');
      if (empty) empty.hidden = n > 0;
    };

    var bindRemove = function (item) {
      var box = item.querySelector('input[name$="-DELETE"]');
      if (!box) return;
      box.addEventListener('change', function () {
        item.classList.toggle('is-removed', box.checked);
        item.querySelectorAll('input:not([name$="-DELETE"]):not([type=hidden]), select, textarea')
          .forEach(function (el) { el.disabled = box.checked; });
        renumber();
      });
    };

    list.querySelectorAll('[data-item]').forEach(bindRemove);

    if (addBtn && template && total) {
      addBtn.addEventListener('click', function () {
        var index = parseInt(total.value, 10);
        var html = template.innerHTML.replace(/__prefix__/g, String(index));
        var wrapper = document.createElement('div');
        wrapper.innerHTML = html.trim();
        var item = wrapper.firstElementChild;
        list.appendChild(item);
        total.value = String(index + 1);
        bindRemove(item);
        renumber();
        var first = item.querySelector('input[type=text]');
        if (first) first.focus();
      });
    }

    // Disabled inputs are not submitted; re-enable removed rows so DELETE wins cleanly.
    reviewForm.addEventListener('submit', function () {
      reviewForm.querySelectorAll('[data-item].is-removed [disabled]').forEach(function (el) { el.disabled = false; });
    });
    renumber();
  }
})();
