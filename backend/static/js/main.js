/* MY HEALTH — shared front-end behaviour (no frameworks). */
(function () {
  'use strict';

  // Sticky header shadow on scroll
  var header = document.querySelector('[data-header]');
  if (header) {
    var onScroll = function () {
      header.classList.toggle('is-scrolled', window.scrollY > 8);
    };
    window.addEventListener('scroll', onScroll, { passive: true });
    onScroll();
  }

  // Mobile navigation
  var toggle = document.querySelector('[data-nav-toggle]');
  var nav = document.querySelector('[data-nav]');
  if (toggle && nav) {
    var setOpen = function (open) {
      toggle.setAttribute('aria-expanded', String(open));
      nav.classList.toggle('is-open', open);
    };
    toggle.addEventListener('click', function () {
      setOpen(toggle.getAttribute('aria-expanded') !== 'true');
    });
    nav.addEventListener('click', function (event) {
      if (event.target.closest('a')) setOpen(false);
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') setOpen(false);
    });
  }

  // Reveal-on-scroll animations
  var revealed = document.querySelectorAll('.reveal');
  if ('IntersectionObserver' in window) {
    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) {
          entry.target.classList.add('is-visible');
          observer.unobserve(entry.target);
        }
      });
    }, { threshold: 0.12 });
    revealed.forEach(function (el) { observer.observe(el); });
  } else {
    revealed.forEach(function (el) { el.classList.add('is-visible'); });
  }

  // Toasts: click to dismiss; info/success fade after 6 s, errors stay until read.
  document.querySelectorAll('.toast').forEach(function (toast) {
    toast.title = (window.gettext || function (s) { return s; })('Click to dismiss');
    toast.addEventListener('click', function () { toast.remove(); });
    if (!toast.classList.contains('toast--error')) {
      setTimeout(function () { toast.remove(); }, 6000);
    }
  });

  // CSRF helper for fetch() calls to the API (used by later modules)
  window.MyHealth = {
    csrfToken: function () {
      var match = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
      return match ? decodeURIComponent(match[1]) : '';
    },
    api: function (url, options) {
      options = options || {};
      options.headers = Object.assign({
        'Accept': 'application/json',
        'X-CSRFToken': window.MyHealth.csrfToken()
      }, options.headers || {});
      options.credentials = 'same-origin';
      return fetch(url, options);
    }
  };
})();
