/* =========================================================
   HEALTH RING — Health Data Management Behavior

   Sidebar/theme reuse admin_dashboard.js if loaded globally;
   this file only adds page-specific behavior.

   Same coding style as patient_management.js / ring_management.js.
   ========================================================= */

document.addEventListener('DOMContentLoaded', () => {
  initSidebarToggle();
  initThemeToggle();
  initGlobalSearch();
  initTableSearchFilter();
  initDeleteModal();
  initFormValidation();
  initPagination();
});


/* ---------------------------------------------------------
   Sidebar toggle (mobile / tablet) — same behavior as dashboard
--------------------------------------------------------- */
function initSidebarToggle(){
  const sidebar = document.getElementById('hrSidebar');
  const toggle  = document.getElementById('hrSidebarToggle');
  const overlay = document.getElementById('hrOverlay');

  if(!sidebar || !toggle || !overlay) return;

  const open = () => {
    sidebar.classList.add('show');
    overlay.classList.add('show');
  };

  const close = () => {
    sidebar.classList.remove('show');
    overlay.classList.remove('show');
  };

  toggle.addEventListener('click', () => {
    sidebar.classList.contains('show') ? close() : open();
  });

  overlay.addEventListener('click', close);

  window.addEventListener('resize', () => {
    if(window.innerWidth > 1199.98){
      close();
    }
  });
}


/* ---------------------------------------------------------
   Dark mode toggle (persisted) — same key as dashboard
--------------------------------------------------------- */
function initThemeToggle(){
  const btn  = document.getElementById('hrThemeToggle');
  const html = document.documentElement;

  if(!btn) return;

  const saved = localStorage.getItem('hr-admin-theme');

  if(saved){
    setTheme(saved);
  }

  btn.addEventListener('click', () => {
    const current =
      html.getAttribute('data-theme') === 'dark'
        ? 'dark'
        : 'light';

    setTheme(
      current === 'dark'
        ? 'light'
        : 'dark'
    );
  });

  function setTheme(mode){
    html.setAttribute('data-theme', mode);

    localStorage.setItem(
      'hr-admin-theme',
      mode
    );

    const icon = btn.querySelector('i');

    if(icon){
      icon.className =
        mode === 'dark'
          ? 'fa-solid fa-sun'
          : 'fa-solid fa-moon';
    }
  }
}


/* ---------------------------------------------------------
   Common Admin Global Search

   Same behavior as Hospital Management / Health Ring.

   Searches sidebar navigation items and displays matching
   admin pages in the dropdown.

   This is separate from the Health Data table search.
--------------------------------------------------------- */
function initGlobalSearch(){
  const wrap =
    document.getElementById(
      'hrGlobalSearch'
    );

  const input =
    document.getElementById(
      'hrGlobalSearchInput'
    );

  const results =
    document.getElementById(
      'hrGlobalSearchResults'
    );

  if(!wrap || !input || !results) return;

  const navItems = Array.from(
    document.querySelectorAll(
      '.hr-sidebar .hr-nav-item'
    )
  )
    .map(link => ({
      label:
        link.textContent
          .replace(/\s+/g, ' ')
          .trim(),

      href:
        link.getAttribute('href'),

      icon:
        link.querySelector('i')?.className ||
        'fa-solid fa-arrow-right'
    }))
    .filter(item =>
      item.href &&
      item.href !== '#'
    );


  function render(matches){

    if(!matches.length){

      results.innerHTML =
        '<div class="hr-global-search-empty">' +
        'No matching pages found' +
        '</div>';

    } else {

      results.innerHTML =
        matches.map(m => `
          <a
            class="hr-global-search-item"
            href="${m.href}"
          >
            <i class="${m.icon}"></i>
            <span>${m.label}</span>
          </a>
        `).join('');
    }

    results.classList.add('show');
  }


  function close(){

    results.classList.remove(
      'show'
    );

    results.innerHTML = '';
  }


  input.addEventListener(
    'input',
    () => {

      const term =
        input.value
          .trim()
          .toLowerCase();

      if(!term){
        close();
        return;
      }

      const matches =
        navItems.filter(item =>
          item.label
            .toLowerCase()
            .includes(term)
        );

      render(matches);
    }
  );


  input.addEventListener(
    'focus',
    () => {

      if(input.value.trim()){
        input.dispatchEvent(
          new Event('input')
        );
      }
    }
  );


  input.addEventListener(
    'keydown',
    (e) => {

      if(e.key === 'Escape'){
        close();
      }
    }
  );


  document.addEventListener(
    'click',
    (e) => {

      if(!wrap.contains(e.target)){
        close();
      }
    }
  );
}


/* ---------------------------------------------------------
   Client-side search + patient/ring/stress/date filter
   over rendered rows.

   Pure UI filter — does not touch server
   pagination/query logic.
--------------------------------------------------------- */
function initTableSearchFilter(){

  /* Filtering now happens on the server so it covers every page,
     not only the 25 rows on screen. Changing a filter (or pressing
     Enter in the search box) reloads the list from page 1. */

  const searchInput = document.getElementById('hrHealthDataSearch');
  const patientFilter = document.getElementById('hrFilterPatient');
  const ringFilter = document.getElementById('hrFilterRing');
  const stressFilter = document.getElementById('hrFilterStress');
  const dateFilter = document.getElementById('hrFilterDate');
  const resetBtn = document.getElementById('hrResetFilters');

  function applyFilters(){

    const params = new URLSearchParams();

    const pairs = [
      ['q', (searchInput?.value || '').trim()],
      ['patient', patientFilter?.value || ''],
      ['ring', ringFilter?.value || ''],
      ['stress', stressFilter?.value || ''],
      ['date', dateFilter?.value || '']
    ];

    pairs.forEach(([key, value]) => {
      if(value){
        params.set(key, value);
      }
    });

    const query = params.toString();

    window.location.assign(
      window.location.pathname + (query ? '?' + query : '')
    );
  }

  searchInput?.addEventListener('keydown', e => {
    if(e.key === 'Enter'){
      e.preventDefault();
      applyFilters();
    }
  });

  // also apply when the user leaves the box after typing something new
  searchInput?.addEventListener('change', applyFilters);

  patientFilter?.addEventListener('change', applyFilters);
  ringFilter?.addEventListener('change', applyFilters);
  stressFilter?.addEventListener('change', applyFilters);
  dateFilter?.addEventListener('change', applyFilters);

  resetBtn?.addEventListener('click', () => {
    window.location.assign(window.location.pathname);
  });
}


/* ---------------------------------------------------------
   Delete confirmation modal

   Wires the selected row's data attributes into
   the confirmation dialog and delete form.
--------------------------------------------------------- */
function initDeleteModal(){

  const modal =
    document.getElementById(
      'hrDeleteModal'
    );

  if(!modal) return;


  modal.addEventListener(
    'show.bs.modal',
    (event) => {

      const trigger =
        event.relatedTarget;

      if(!trigger) return;


      const recordId =
        trigger.getAttribute(
          'data-record-id'
        );

      const recordName =
        trigger.getAttribute(
          'data-record-name'
        );


      const nameEl =
        document.getElementById(
          'hrDeleteRecordName'
        );

      const form =
        document.getElementById(
          'hrDeleteForm'
        );


      if(nameEl){

        nameEl.textContent =
          recordName ||
          'this health data record';
      }


      if(form && recordId){

        form.action =
          `/health-data/delete/${recordId}`;
      }

    }
  );
}


/* ---------------------------------------------------------
   Floating-label form validation

   Client-side UX only.
   Server-side Flask validation remains
   the source of truth.
--------------------------------------------------------- */
function initFormValidation(){

  const form =
    document.getElementById(
      'hrHealthDataForm'
    );

  if(!form) return;


  form.addEventListener(
    'submit',
    (e) => {

      let valid = true;


      form
        .querySelectorAll('[required]')
        .forEach(field => {

          const wrapper =
            field.closest(
              '.hr-field'
            );

          if(!wrapper) return;


          const filled =
            field.value &&
            field.value.trim().length > 0;


          wrapper.classList.toggle(
            'is-invalid',
            !filled
          );

          wrapper.classList.toggle(
            'is-valid',
            !!filled
          );


          if(!filled){
            valid = false;
          }

        });


      if(!valid){
        e.preventDefault();
      }

    }
  );


  /* Keep select "floating label"
     styling in sync */
  form
    .querySelectorAll('select')
    .forEach(select => {

      const sync = () => {

        select.classList.toggle(
          'hr-has-value',
          !!select.value
        );

      };


      select.addEventListener(
        'change',
        sync
      );

      sync();

    });
}


/* ---------------------------------------------------------
   Pagination — handled on the server (?page=N).
--------------------------------------------------------- */
function initPagination(){
  // Pagination is server-side now: the page links are real <a href="?page=N">,
  // so nothing needs to be wired here.
}


/* ---------------------------------------------------------
   Toast helper

   Usage:
   showToast('Saved!', 'success');
   showToast('Something went wrong', 'error');
--------------------------------------------------------- */
function showToast(
  message,
  type = 'success'
){

  const toast =
    document.getElementById(
      'hrToast'
    );

  const text =
    document.getElementById(
      'hrToastText'
    );

  const icon =
    toast?.querySelector(
      '.hr-toast-icon'
    );


  if(!toast || !text){
    return;
  }


  text.textContent =
    message;


  if(icon){

    icon.className =
      'hr-toast-icon ' +
      (
        type === 'success'
          ? 'hr-bg-green'
          : 'hr-bg-red'
      );


    icon.innerHTML =
      `<i class="fa-solid ${
        type === 'success'
          ? 'fa-check'
          : 'fa-xmark'
      }"></i>`;
  }


  toast.classList.add(
    'show'
  );


  setTimeout(
    () =>
      toast.classList.remove(
        'show'
      ),
    3200
  );
}