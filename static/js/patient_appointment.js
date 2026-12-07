/* =========================================================
   AORO CARE — Patient Appointments
   Page-specific behaviour. Load AFTER patient_dashboard.js.

   1. View-appointment modal: fills #hrView* fields from the
      data-* attributes of the clicked .hr-view-appt-btn.
   2. Cancel confirmation for forms carrying data-confirm.
   3. Client-side search / status / date filtering across the
      Pending, Upcoming and History tables.

   No backend calls are made here — the cancel and request
   forms still submit normally to their Flask endpoints.
   ========================================================= */
(function () {
  'use strict';

  function byId(id) { return document.getElementById(id); }

  function setText(id, value, fallback) {
    var el = byId(id);
    if (el) { el.textContent = value || fallback; }
  }

  /* -------------------------------------------------------
     1. VIEW MODAL
  ------------------------------------------------------- */
  function fillViewModal(btn) {
    if (!btn) { return; }
    var d = btn.dataset;

    setText('hrViewDoctor', d.doctor, '--');
    setText('hrViewSpecialization', d.specialization, '--');
    setText('hrViewDate', d.date, '--');
    setText('hrViewTime', d.time, '--');
    setText('hrViewHospital', d.hospital, '--');
    setText('hrViewType', d.type, '--');
    setText('hrViewStatus', d.status, '--');
    setText('hrViewReason', d.reason, 'No purpose specified.');

    var rejectionWrap = byId('hrViewRejectionWrap');
    if (rejectionWrap) {
      setText('hrViewRejection', d.rejection, '');
      rejectionWrap.style.display = d.rejection ? 'block' : 'none';
    }

    var linkEl = byId('hrViewLink');
    if (linkEl) {
      if (d.link) {
        linkEl.href = d.link;
        linkEl.style.display = 'block';
      } else {
        linkEl.removeAttribute('href');
        linkEl.style.display = 'none';
      }
    }
  }

  function initViewModal() {
    var modalEl = byId('hrViewModal');

    // Primary path: Bootstrap tells us which button opened the modal.
    if (modalEl) {
      modalEl.addEventListener('show.bs.modal', function (event) {
        var trigger = event.relatedTarget;
        if (trigger && trigger.closest) {
          fillViewModal(trigger.closest('.hr-view-appt-btn'));
        }
      });
    }

    // Fallback: also fill on click, in case relatedTarget is unavailable.
    document.addEventListener('click', function (event) {
      var btn = event.target.closest ? event.target.closest('.hr-view-appt-btn') : null;
      if (btn) { fillViewModal(btn); }
    });
  }

  /* -------------------------------------------------------
     2. CANCEL CONFIRMATION
  ------------------------------------------------------- */
  function initConfirmForms() {
    document.addEventListener('submit', function (event) {
      var form = event.target;
      if (!form || !form.hasAttribute || !form.hasAttribute('data-confirm')) { return; }
      var message = form.getAttribute('data-confirm') || 'Are you sure?';
      if (!window.confirm(message)) {
        event.preventDefault();
      }
    });
  }

  /* -------------------------------------------------------
     3. SEARCH + FILTERS
  ------------------------------------------------------- */
  function initFilters() {
    var searchInput = byId('hrAppointmentSearch');
    var statusSelect = byId('hrFilterStatus');
    var dateInput = byId('hrFilterDate');
    var resetBtn = byId('hrResetFilters');

    var sections = document.querySelectorAll('[data-pa-section]');
    if (!sections.length) { return; }

    function applyFilters() {
      var query = searchInput ? searchInput.value.trim().toLowerCase() : '';
      var status = statusSelect ? statusSelect.value : '';
      var date = dateInput ? dateInput.value : '';

      Array.prototype.forEach.call(sections, function (section) {
        var rows = section.querySelectorAll('.pa-row');
        var visible = 0;

        Array.prototype.forEach.call(rows, function (row) {
          var matches = true;

          if (query && (row.getAttribute('data-search') || '').indexOf(query) === -1) {
            matches = false;
          }
          if (matches && status && row.getAttribute('data-status') !== status) {
            matches = false;
          }
          if (matches && date && row.getAttribute('data-date') !== date) {
            matches = false;
          }

          row.hidden = !matches;
          if (matches) { visible += 1; }
        });

        var counter = section.querySelector('[data-pa-count]');
        if (counter) { counter.textContent = visible; }

        var noMatch = section.querySelector('.pa-no-match');
        if (noMatch) { noMatch.hidden = visible > 0 || rows.length === 0; }
      });
    }

    if (searchInput) { searchInput.addEventListener('input', applyFilters); }

    // Global search hands over its term as ?q=; apply it with the existing filter
    try {
      var seedQ = new URLSearchParams(window.location.search).get('q');
      if (seedQ && searchInput) { searchInput.value = seedQ; applyFilters(); }
    } catch (e) { /* ignore */ }
    if (statusSelect) { statusSelect.addEventListener('change', applyFilters); }
    if (dateInput) {
      dateInput.addEventListener('change', applyFilters);
      dateInput.addEventListener('input', applyFilters);
    }
    if (resetBtn) {
      resetBtn.addEventListener('click', function () {
        if (searchInput) { searchInput.value = ''; }
        if (statusSelect) { statusSelect.value = ''; }
        if (dateInput) { dateInput.value = ''; }
        applyFilters();
      });
    }
  }

  /* -------------------------------------------------------
     INIT
  ------------------------------------------------------- */
  function init() {
    initViewModal();
    initConfirmForms();
    initFilters();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();

/* Booking modal: block past dates / times with inline light-red message */
(function () {
  var dateEl = document.getElementById('hrBookDate');
  var timeEl = document.getElementById('hrBookTime');
  if (!dateEl) { return; }
  var form = dateEl.closest('form');

  function pad(n) { return (n < 10 ? '0' : '') + n; }
  function todayStr() {
    var d = new Date();
    return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate());
  }
  function errBox(input) {
    var wrap = input.closest('.hr-field');
    var box = wrap.querySelector('.hr-field-error');
    if (!box) {
      box = document.createElement('div');
      box.className = 'hr-field-error';
      wrap.appendChild(box);
    }
    return { wrap: wrap, box: box };
  }
  function setError(input, msg) {
    var e = errBox(input);
    if (e.box.textContent === (msg || '')) { return; }
    e.box.textContent = msg || '';
    e.wrap.classList.toggle('is-invalid', !!msg);
  }
  function setMin(input, val) {
    /* never touch the attribute unless it changed, otherwise the
       browser resets the field while the user is typing */
    if (val) { if (input.getAttribute('min') !== val) { input.setAttribute('min', val); } }
    else if (input.hasAttribute('min')) { input.removeAttribute('min'); }
  }
  function validate() {
    var today = todayStr();
    var ok = true;
    setMin(dateEl, today);

    if (dateEl.value && dateEl.value < today) {
      setError(dateEl, 'You cannot select a past date. Please choose today or a future date.');
      ok = false;
    } else {
      setError(dateEl, '');
    }

    if (timeEl) {
      var n = new Date();
      var nowHM = pad(n.getHours()) + ':' + pad(n.getMinutes());
      setMin(timeEl, dateEl.value === today ? nowHM : '');
      if (dateEl.value === today && timeEl.value && timeEl.value <= nowHM) {
        setError(timeEl, 'This time has already passed. Please choose a future time.');
        ok = false;
      } else {
        setError(timeEl, '');
      }
    }
    return ok;
  }

  ['input', 'change', 'blur'].forEach(function (ev) {
    dateEl.addEventListener(ev, validate);
    if (timeEl) { timeEl.addEventListener(ev, validate); }
  });
  if (form) {
    form.addEventListener('submit', function (e) {
      if (!validate()) { e.preventDefault(); }
    });
  }
  var modal = document.getElementById('hrBookModal');
  if (modal) { modal.addEventListener('show.bs.modal', validate); }
  validate();
})();

/* Open the booking form directly when arriving with ?book=1 (e.g. from dashboard) */
(function () {
  var params = new URLSearchParams(window.location.search);
  if (params.get('book') !== '1') { return; }
  function openBooking() {
    var el = document.getElementById('hrBookModal');
    if (!el || !window.bootstrap) { return; }
    window.bootstrap.Modal.getOrCreateInstance(el).show();
    /* remove ?book=1 so a refresh does not reopen the form */
    params.delete('book');
    var qs = params.toString();
    window.history.replaceState({}, '', window.location.pathname + (qs ? '?' + qs : ''));
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', openBooking);
  } else {
    openBooking();
  }
})();