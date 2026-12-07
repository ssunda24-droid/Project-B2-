/* Meridian Parts Desk - legacy.js (vanilla, no fetch/XHR anywhere)
   menus, auto-submit dropdowns, confirms, modal close, dirty-form tracking, typed confirm,
   stock-adjust alert, print button. */
(function () {
  function $all(sel, root) { return Array.prototype.slice.call((root || document).querySelectorAll(sel)); }
  function closest(el, sel) {
    while (el && el.nodeType === 1) { if (el.matches(sel)) return el; el = el.parentNode; }
    return null;
  }

  /* ---- hover menus ------------------------------------------------------------- */
  $all('[data-nav-group]').forEach(function (g) {
    var timer = null;
    g.addEventListener('mouseover', function () { if (timer) clearTimeout(timer); g.setAttribute('data-open', '1'); });
    g.addEventListener('mouseout', function () { timer = setTimeout(function () { g.removeAttribute('data-open'); }, 250); });
    var label = g.firstElementChild;
    if (label) label.addEventListener('click', function () {
      if (g.hasAttribute('data-open')) g.removeAttribute('data-open'); else g.setAttribute('data-open', '1');
    });
  });

  /* ---- auto-submit dropdowns (dependent fields reload the page) -------------------- */
  $all('[data-autosubmit]').forEach(function (sel) {
    sel.addEventListener('change', function () {
      var form = closest(sel, 'form');
      if (!form) return;
      if ((form.method || 'get').toLowerCase() === 'post') {
        var h = document.createElement('input');
        h.type = 'hidden'; h.name = '_reload'; h.value = '1';
        form.appendChild(h);
      }
      form.submit();
    });
  });

  /* ---- native confirm() on forms and links marked data-confirm --------------------- */
  $all('form[data-confirm]').forEach(function (form) {
    form.addEventListener('submit', function (e) {
      if (form.getAttribute('data-confirmed') === '1') return;
      if (!window.confirm(form.getAttribute('data-confirm'))) { e.preventDefault(); }
    });
  });
  $all('a[data-confirm]').forEach(function (a) {
    a.addEventListener('click', function (e) {
      if (!window.confirm(a.getAttribute('data-confirm'))) { e.preventDefault(); }
    });
  });

  /* ---- modal: Escape closes (follows the close link) ------------------------------ */
  var closeLink = document.querySelector('[data-modal-close]');
  if (closeLink) {
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Escape' || e.keyCode === 27) { window.location.href = closeLink.getAttribute('href'); }
    });
    var firstField = document.querySelector('[data-modal-body] input[type=text], [data-modal-body] textarea, [data-modal-body] select');
    if (firstField) { try { firstField.focus(); } catch (err) { } }
  }

  /* ---- dirty-form tracking: show an "unsaved changes" note next to the submit ------- */
  $all('form').forEach(function (form) {
    if ((form.method || 'get').toLowerCase() !== 'post') return;
    var fields = $all('input[type=text], input[type=password], input[type=checkbox], input[type=radio], textarea, select', form);
    if (fields.length === 0) return;
    function markDirty() {
      if (form.getAttribute('data-dirty') === '1') return;
      form.setAttribute('data-dirty', '1');
      var btn = form.querySelector('button[type=submit]');
      if (btn && !form.querySelector('[data-unsaved]')) {
        var note = document.createElement('span');
        note.setAttribute('data-unsaved', '1');
        note.appendChild(document.createTextNode('(unsaved changes)'));
        btn.parentNode.insertBefore(note, btn.nextSibling);
      }
    }
    fields.forEach(function (f) {
      f.addEventListener('change', markDirty);
      if (f.tagName === 'INPUT' && f.type === 'text' || f.tagName === 'TEXTAREA') f.addEventListener('keyup', markDirty);
    });
    form.addEventListener('submit', function () { form.setAttribute('data-dirty', '0'); });
  });

  /* ---- typed confirmation (order cancel: type CANCEL to enable the button) ---------- */
  $all('input[data-typed-confirm]').forEach(function (inp) {
    var form = closest(inp, 'form');
    var btn = form ? form.querySelector('button[type=submit]') : null;
    if (!btn) return;
    function sync() { btn.disabled = (inp.value.trim() !== inp.getAttribute('data-typed-confirm')); }
    inp.addEventListener('keyup', sync);
    inp.addEventListener('change', sync);
    sync();
  });

  /* ---- stock adjustment: resulting quantity must not go negative (native alert) ----- */
  $all('form[data-stock-check]').forEach(function (form) {
    form.addEventListener('submit', function (e) {
      var onHand = parseInt(form.getAttribute('data-on-hand'), 10) || 0;
      var deltaField = form.querySelector('input[data-role=delta]');
      var delta = deltaField ? parseInt(deltaField.value, 10) : 0;
      if (isNaN(delta)) return;
      if (onHand + delta < 0) {
        window.alert('Resulting on-hand quantity would be negative (' + (onHand + delta) + '). No change made.');
        e.preventDefault();
      }
    });
  });

  /* ---- print view button ----------------------------------------------------------- */
  $all('[data-print]').forEach(function (b) {
    b.addEventListener('click', function () { window.print(); });
  });

  /* ---- date fields: light client-side formatting hint on blur ---------------------- */
  $all('input[placeholder="MM/DD/YYYY"]').forEach(function (inp) {
    inp.addEventListener('blur', function () {
      var v = inp.value.trim();
      var mm = v.match(/^(\d{1,2})[\/\-.](\d{1,2})[\/\-.](\d{4})$/);
      if (mm) { inp.value = ('0' + mm[1]).slice(-2) + '/' + ('0' + mm[2]).slice(-2) + '/' + mm[3]; }
    });
  });

  /* ---- currency fields: normalise "$1,234.5" -> "$1,234.50" on blur ----------------- */
  $all('input.money, input[placeholder="$0.00"]').forEach(function (inp) {
    inp.addEventListener('blur', function () {
      var v = inp.value.replace(/[$,\s]/g, '');
      if (v === '' || isNaN(parseFloat(v))) return;
      var n = parseFloat(v).toFixed(2);
      var parts = n.split('.');
      parts[0] = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, ',');
      inp.value = '$' + parts.join('.');
    });
  });
})();
