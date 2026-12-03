/* AI Assistant: loading state while a message is being processed.
   Text from the server is already escaped in the template; nothing from the
   AI is inserted with innerHTML here. */
(function () {
  'use strict';
  var t = window.gettext || function (s) { return s; };
  var fmt = window.interpolate || function (s, o) { return s.replace(/%\((\w+)\)s/g, function (m, k) { return o[k]; }); };
  var form = document.querySelector('[data-assist-form]');
  if (!form) return;
  form.addEventListener('submit', function (event) {
    var submitter = event.submitter;
    if (submitter && submitter.value === 'preview') return;
    var text = form.querySelector('[data-assist-text]');
    if (text && !text.value.trim()) { event.preventDefault(); text.focus(); return; }
    var button = form.querySelector('[data-assist-send]');
    var loading = form.querySelector('[data-assist-loading]');
    if (button) { button.setAttribute('aria-disabled', 'true'); button.classList.add('is-busy'); button.textContent = t('Sending…'); }
    if (loading) loading.hidden = false;
    form.addEventListener('submit', function (e) { e.preventDefault(); }, { once: true });   // no double send
  });
  var list = document.querySelector('.amsgs');
  if (list && list.lastElementChild) list.lastElementChild.scrollIntoView({ block: 'nearest' });
})();
