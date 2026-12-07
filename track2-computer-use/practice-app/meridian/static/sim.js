/* Change-simulator behaviours (loaded only when a profile sets JS flags). No fetch/XHR. */
(function () {
  var meta = document.querySelector('meta[name="sim-flags"]');
  if (!meta) return;
  var flags;
  try { flags = JSON.parse(meta.getAttribute('content')); } catch (e) { return; }
  if (!flags) return;

  function overlay(title, body, buttons) {
    /* self-styled so the overlay works under every theme and class mapping */
    var back = document.createElement('div');
    back.setAttribute('data-sim-overlay', '1');
    back.style.cssText = 'position:fixed;left:0;top:0;right:0;bottom:0;background:#000;opacity:.4;z-index:200;';
    var box = document.createElement('div');
    box.setAttribute('data-sim-dialog', '1');
    box.setAttribute('role', 'alertdialog');
    box.style.cssText = 'position:fixed;left:50%;top:140px;width:420px;margin-left:-210px;background:#fff;border:2px solid #555;z-index:201;font:12px Tahoma,Verdana,sans-serif;box-shadow:3px 3px 8px rgba(0,0,0,.4);';
    var t = document.createElement('div'); t.style.cssText = 'background:#555;color:#fff;font-weight:bold;padding:6px 10px;'; t.appendChild(document.createTextNode(title));
    var b = document.createElement('div'); b.style.cssText = 'padding:12px;';
    var p = document.createElement('p'); p.appendChild(document.createTextNode(body)); b.appendChild(p);
    var row = document.createElement('div'); row.style.cssText = 'margin-top:10px;';
    buttons.forEach(function (spec) {
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.style.cssText = 'font:12px Tahoma,Verdana,sans-serif;padding:3px 12px;margin-right:6px;cursor:pointer;' + (spec.primary ? 'font-weight:bold;' : '');
      btn.appendChild(document.createTextNode(spec.label));
      btn.addEventListener('click', function () { document.body.removeChild(back); document.body.removeChild(box); spec.onClick && spec.onClick(); });
      row.appendChild(btn);
    });
    b.appendChild(row); box.appendChild(t); box.appendChild(b);
    document.body.appendChild(back); document.body.appendChild(box);
    try { row.querySelector('button').focus(); } catch (e) { }
  }

  /* inject_modal_notice: a notice that must be dismissed before anything else is clicked */
  if (flags.modal_notice) {
    overlay(flags.modal_notice.title || 'Notice',
      'The system will be unavailable on Sunday from 02:00 to 04:00 for scheduled maintenance. Save your work before then.',
      [{ label: 'OK', primary: true }]);
  }

  /* session_expiry_popup: appears after a delay; "Stay signed in" just dismisses it */
  if (flags.session_popup) {
    setTimeout(function () {
      overlay('Session expiring', 'Your session is about to expire due to inactivity. Do you want to stay signed in?',
        [{ label: 'Stay signed in', primary: true }, { label: 'Sign out', onClick: function () {
          var f = document.querySelector('form[action$="/logout"]'); if (f) f.submit();
        } }]);
    }, flags.session_popup.after_ms || 8000);
  }

  /* focus_steal: move focus to the header search box shortly after load */
  if (flags.focus_steal) {
    setTimeout(function () {
      var q = document.querySelector('[data-quick-search]');
      if (q) { try { q.focus(); } catch (e) { } }
    }, flags.focus_steal.after_ms || 700);
  }

  /* native_dialog_swap: confirm() forms use an in-page dialog instead; alert() becomes an overlay */
  if (flags.dialog_swap) {
    Array.prototype.slice.call(document.querySelectorAll('form[data-confirm]')).forEach(function (form) {
      form.addEventListener('submit', function (e) {
        if (form.getAttribute('data-confirmed') === '1') return;
        e.preventDefault(); e.stopImmediatePropagation();
        overlay('Please confirm', form.getAttribute('data-confirm'),
          [{ label: 'Yes', primary: true, onClick: function () { form.setAttribute('data-confirmed', '1'); form.submit(); } }, { label: 'No' }]);
      }, true);
    });
    window.alert = function (msg) { overlay('Attention', String(msg), [{ label: 'OK', primary: true }]); };
  }

  /* beforeunload_guard: leave-page prompt whenever a data-entry form is present */
  if (flags.beforeunload) {
    var hasForm = document.querySelector('form[method=post] input[type=text], form[method=post] textarea, form[method=post] select');
    if (hasForm) {
      window.addEventListener('beforeunload', function (e) {
        if (document.body.getAttribute('data-submitting') === '1') return undefined;
        e.preventDefault(); e.returnValue = 'You have unsaved changes.'; return e.returnValue;
      });
      Array.prototype.slice.call(document.querySelectorAll('form')).forEach(function (f) {
        f.addEventListener('submit', function () { document.body.setAttribute('data-submitting', '1'); });
      });
    }
  }
})();
