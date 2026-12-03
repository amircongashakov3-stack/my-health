/* MY HEALTH — signed-in area behaviour. */
(function () {
  'use strict';

  // ----- Mobile sidebar -----
  var sidebar = document.querySelector('[data-sidebar]');
  var openBtn = document.querySelector('[data-sidebar-open]');
  if (sidebar && openBtn) {
    var setOpen = function (open) {
      sidebar.classList.toggle('is-open', open);
      openBtn.setAttribute('aria-expanded', String(open));
      document.body.style.overflow = open ? 'hidden' : '';
    };
    openBtn.addEventListener('click', function () { setOpen(true); });
    document.querySelectorAll('[data-sidebar-close]').forEach(function (el) {
      el.addEventListener('click', function () { setOpen(false); });
    });
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') setOpen(false);
    });
  }

  // ----- Profile form: filter cities by country, suggest time zone -----
  var form = document.querySelector('[data-profile-form]');
  if (form) {
    var country = form.querySelector('#id_country');
    var city = form.querySelector('#id_city');
    var tz = form.querySelector('#id_timezone');

    var filterCities = function () {
      if (!country || !city) return;
      var selectedCountry = country.value;
      Array.prototype.forEach.call(city.options, function (opt) {
        if (!opt.value) return; // keep the empty option
        var match = opt.dataset.country === selectedCountry;
        opt.hidden = !match;
        opt.disabled = !match;
      });
      var current = city.options[city.selectedIndex];
      if (current && current.value && current.disabled) city.value = '';
      city.disabled = !selectedCountry;
    };

    if (country && city) {
      country.addEventListener('change', filterCities);
      filterCities();
      city.addEventListener('change', function () {
        var opt = city.options[city.selectedIndex];
        if (tz && opt && opt.dataset.tz) {
          var exists = Array.prototype.some.call(tz.options, function (o) { return o.value === opt.dataset.tz; });
          if (exists) tz.value = opt.dataset.tz;
        }
      });
      // A disabled <select> is not submitted; re-enable before sending.
      form.addEventListener('submit', function () { city.disabled = false; });
    }

    // Avatar preview
    var input = form.querySelector('[data-avatar-input]');
    var preview = form.querySelector('[data-avatar-preview]');
    var nameEl = form.querySelector('[data-avatar-name]');
    if (input && preview) {
      input.addEventListener('change', function () {
        var file = input.files && input.files[0];
        if (!file) return;
        if (nameEl) nameEl.textContent = file.name;
        if (!/^image\/(jpeg|png|webp)$/.test(file.type)) return;
        var img = document.createElement('img');
        img.className = 'avatar avatar--lg';
        img.alt = '';
        img.src = URL.createObjectURL(file);
        preview.innerHTML = '';
        preview.appendChild(img);
      });
    }
  }
})();

/* Stage 9 — medical profile context.
 * Every POST form carries the profile it was shown for; the server refuses to
 * save it into another profile (e.g. after switching in another tab). API calls
 * from a family member's page name that profile explicitly. */
(function () {
  'use strict';
  var holder = document.querySelector('[data-profile-context]');
  var profile = holder ? holder.getAttribute('data-profile-context') : 'self';
  function mark(form) {
    if ((form.getAttribute('method') || '').toLowerCase() !== 'post') return;
    if (form.querySelector('input[name="_profile"]')) return;
    var input = document.createElement('input');
    input.type = 'hidden'; input.name = '_profile'; input.value = profile || 'self';
    form.appendChild(input);
  }
  document.querySelectorAll('form').forEach(mark);
  document.addEventListener('submit', function (e) { if (e.target && e.target.tagName === 'FORM') mark(e.target); }, true);
  if (window.fetch && profile && profile !== 'self') {
    var original = window.fetch.bind(window);
    window.fetch = function (input, init) {
      var url = typeof input === 'string' ? input : (input && input.url) || '';
      var sameOrigin = url.charAt(0) === '/' || url.indexOf(window.location.origin) === 0;
      if (sameOrigin && url.indexOf('/api/') !== -1) {
        init = init || {};
        var headers = new Headers(init.headers || (typeof input !== 'string' && input.headers) || {});
        headers.set('X-Profile-Id', profile);
        init.headers = headers;
      }
      return original(input, init);
    };
  }
})();
