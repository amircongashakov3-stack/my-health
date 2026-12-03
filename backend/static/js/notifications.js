/* MY HEALTH — in-app notifications and optional browser notifications.
 *
 * Honest limits: this runs only while a MY HEALTH page is open. It asks the
 * server every 60 seconds; there is no service worker and no push service,
 * so nothing is shown when the tab or browser is closed.
 */
(function () {
  'use strict';
  var t = window.gettext || function (s) { return s; };
  var fmt = window.interpolate || function (s, o) { return s.replace(/%\((\w+)\)s/g, function (m, k) { return o[k]; }); };

  var script = document.currentScript;
  if (!script || !window.fetch) return;
  var pollUrl = script.getAttribute('data-poll-url');
  var shownUrl = script.getAttribute('data-shown-url'); // contains "/0/" placeholder
  var centerUrl = script.getAttribute('data-center-url');   // Stage 12 notification center
  var countUrl = script.getAttribute('data-count-url');
  var POLL_MS = 60000;
  var supported = 'Notification' in window;

  function updateBadges(count) {
    document.querySelectorAll('[data-bell-count]').forEach(function (el) {
      el.textContent = count > 99 ? '99+' : String(count);
      el.hidden = !count;
    });
  }

  function markShown(id) {
    return window.MyHealth.api(shownUrl.replace('/0/', '/' + id + '/'), { method: 'POST' });
  }

  function showBrowser(items) {
    if (!supported || Notification.permission !== 'granted') return;
    items.forEach(function (item) {
      // Mark first so another open tab does not show the same notification.
      markShown(item.id).then(function (res) { return res.json(); }).then(function (data) {
        if (!data.shown) return;
        var n = new Notification(item.title, { body: item.body || '', tag: 'myhealth-' + item.id });
        n.onclick = function () { window.focus(); if (item.url) window.location.href = item.url; n.close(); };
      }).catch(function () {});
    });
  }

  function poll() {
    if (document.hidden && !(supported && Notification.permission === 'granted')) return;
    window.MyHealth.api(pollUrl).then(function (res) {
      if (!res.ok) throw new Error('poll failed');
      return res.json();
    }).then(function (data) {
      showBrowser(data.to_show || []);
      refreshCount();
    }).catch(function () { refreshCount(); });
  }

  // ----- Stage 12: the bell shows the notification center (all categories) -----
  function refreshCount() {
    if (!countUrl) return;
    window.MyHealth.api(countUrl).then(function (res) { return res.ok ? res.json() : null; })
      .then(function (data) { if (data) updateBadges(data.unread); }).catch(function () {});
  }

  var menu = document.querySelector('[data-bell-menu]');
  if (menu && centerUrl) {
    var toggle = menu.querySelector('[data-bell-toggle]');
    var panel = menu.querySelector('[data-bell-panel]');
    var list = menu.querySelector('[data-bell-list]');
    var close = function () { panel.hidden = true; toggle.setAttribute('aria-expanded', 'false'); };
    var renderItems = function (items) {
      list.textContent = '';
      if (!items.length) {
        var empty = document.createElement('li');
        empty.className = 'muted small';
        empty.textContent = t('No notifications yet.');
        list.appendChild(empty);
        return;
      }
      items.forEach(function (n) {
        var li = document.createElement('li');
        var a = document.createElement('a');
        a.className = 'bell-item' + (n.read ? '' : ' is-unread');
        // Only the server-generated "open" URL of the center is used — never a stored link.
        a.href = /^\/app\/notifications\/\d+\/open\/$/.test(n.url) ? n.url : '/app/notifications/';
        var title = document.createElement('strong');
        title.textContent = n.title;
        var meta = document.createElement('span');
        meta.className = 'muted small';
        meta.textContent = n.category_label + (n.profile && !n.profile.own ? ' · ' + n.profile.name : '') +
          (n.is_demo ? ' · DEMO' : '');
        a.appendChild(title); a.appendChild(meta); li.appendChild(a); list.appendChild(li);
      });
    };
    toggle.addEventListener('click', function (event) {
      if (window.matchMedia('(max-width: 700px)').matches) return;   // phones: open the full page
      event.preventDefault();
      if (!panel.hidden) { close(); return; }
      panel.hidden = false;
      toggle.setAttribute('aria-expanded', 'true');
      window.MyHealth.api(centerUrl + '?page=1').then(function (res) {
        if (!res.ok) throw new Error('failed');
        return res.json();
      }).then(function (data) { renderItems((data.results || []).slice(0, 6)); updateBadges(data.unread); })
        .catch(function () { list.textContent = ''; var li = document.createElement('li');
          li.className = 'muted small'; li.textContent = t('Could not load notifications. Open the center instead.');
          list.appendChild(li); });
    });
    document.addEventListener('click', function (event) { if (!menu.contains(event.target)) close(); });
    document.addEventListener('keydown', function (event) { if (event.key === 'Escape') close(); });
  }

  // ----- Permission UI (Reminders page) -----
  var card = document.querySelector('[data-notify-card]');
  if (card) {
    var statusEl = card.querySelector('[data-notify-status]');
    var button = card.querySelector('[data-notify-enable]');
    var render = function () {
      if (!supported) {
        statusEl.textContent = t('This browser does not support notifications. Reminders are shown on this page.');
        button.hidden = true;
        return;
      }
      var state = Notification.permission;
      if (state === 'granted') {
        statusEl.textContent = t('Allowed in this browser.');
        button.hidden = true;
      } else if (state === 'denied') {
        statusEl.textContent = t('Blocked in this browser. You can allow them in the browser site settings.');
        button.hidden = true;
      } else {
        statusEl.textContent = t('Not allowed yet. MY HEALTH only asks when you press the button.');
        button.hidden = false;
      }
    };
    if (button) {
      button.addEventListener('click', function () {
        Notification.requestPermission().then(function () { render(); poll(); });
      });
    }
    render();
  }

  poll();
  setInterval(poll, POLL_MS);
  document.addEventListener('visibilitychange', function () { if (!document.hidden) poll(); });
})();
