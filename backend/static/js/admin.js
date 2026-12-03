/* Stage 15 — administration: confirmation dialogs and loading states (no external libraries).
   Forms with data-confirm ask before submitting; the server still validates everything. */
(function () {
  'use strict';
  var t = window.gettext || function (s) { return s; };
  var dialog = document.getElementById('confirm-dialog');
  document.addEventListener('submit', function (event) {
    var form = event.target;
    if (!(form instanceof HTMLFormElement)) return;
    if (form.dataset.confirm && !form.dataset.confirmed && dialog && dialog.showModal) {
      event.preventDefault();
      dialog.querySelector('[data-confirm-text]').textContent = form.dataset.confirm;
      dialog.showModal();
      dialog.querySelector('[data-confirm-ok]').onclick = function () {
        dialog.close();
        form.dataset.confirmed = '1';
        if (form.requestSubmit) { form.requestSubmit(); } else { form.submit(); }
      };
      return;
    }
    var button = form.querySelector('button[type=submit], button:not([type])');
    if (button) { button.classList.add('is-loading'); button.setAttribute('aria-busy', 'true'); }
  });
  if (dialog) {
    dialog.querySelector('[data-confirm-cancel]').addEventListener('click', function () { dialog.close(); });
  }
  window.MyHealthAdmin = { t: t };
})();
