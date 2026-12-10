/**
 * AORO CARE - Doctor Portal Global Search
 *
 * Same behaviour as the Admin global search: one search box that returns
 * grouped results (Patients, Appointments, Prescriptions, Health Ring,
 * Emergency Alerts, Reports, Notifications, AI Insights) from
 * GET /doctor-global-search. Results are limited to the logged-in
 * doctor's own patients/records on the server.
 */

(function () {
  'use strict';

  function initDoctorGlobalSearch() {
    // Target the topbar search element on any Doctor Portal page
    const searchWrap = document.querySelector('.hr-topbar .hr-search') || document.querySelector('.hr-search');
    if (!searchWrap) return;

    const input = searchWrap.querySelector('input');
    if (!input) return;

    input.setAttribute('autocomplete', 'off');
    input.setAttribute('spellcheck', 'false');

    // Ensure searchWrap has relative positioning for dropdown
    if (window.getComputedStyle(searchWrap).position === 'static') {
      searchWrap.style.position = 'relative';
    }

    // Get or create the results panel
    let panel = searchWrap.querySelector('.hr-global-search-results, .hr-search-results, #hrGlobalSearchResults, #hrSearchResults');
    if (!panel) {
      panel = document.createElement('div');
      panel.className = 'hr-global-search-results';
      panel.id = 'hrGlobalSearchResults';
      searchWrap.appendChild(panel);
    } else {
      panel.classList.add('hr-global-search-results');
    }

    const searchUrl = input.dataset.searchUrl || '/doctor-global-search';

    let debounceTimer = null;
    let abortController = null;
    let requestId = 0;
    let selectedIndex = -1;

    function escapeHtml(str) {
      if (str == null) return '';
      const div = document.createElement('div');
      div.textContent = String(str);
      return div.innerHTML;
    }

    function openPanel() {
      panel.classList.add('show');
    }

    function closePanel() {
      panel.classList.remove('show');
      selectedIndex = -1;
    }

    function showState(html) {
      panel.innerHTML = html;
      openPanel();
    }

    function renderLoading() {
      showState(`
        <div class="hr-search-empty">
          <i class="fa-solid fa-spinner fa-spin"></i> Searching...
        </div>
      `);
    }

    /* Pages: same behaviour as the Admin portal search. The page list is
       read from the sidebar menu itself, so nothing is hard-coded and a
       doctor only ever sees pages that exist in their own menu. */
    function sidebarPages() {
      return Array.from(document.querySelectorAll('.hr-sidebar .hr-nav-item'))
        .map((link) => ({
          label: (link.textContent || '').replace(/\s+/g, ' ').trim(),
          href: link.getAttribute('href'),
          icon: (link.querySelector('i') || {}).className || 'fa-solid fa-arrow-right'
        }))
        .filter((p) => p.label && p.href && p.href !== '#' && !/logout/i.test(p.href));
    }

    function matchingPages(term) {
      const t = term.toLowerCase();
      return sidebarPages()
        .filter((p) => p.label.toLowerCase().includes(t))
        .slice(0, 6)
        .map((p) => ({
          category: 'Pages',
          title: p.label,
          subtitle: '',
          url: p.href,
          icon: p.icon
        }));
    }

    function renderEmpty() {
      showState(`
        <div class="hr-search-empty">
          <i class="fa-solid fa-magnifying-glass"></i> No results found
        </div>
      `);
    }

    function renderError() {
      showState(`
        <div class="hr-search-empty">
          <i class="fa-solid fa-triangle-exclamation"></i> Search failed. Please try again.
        </div>
      `);
    }

    function patientIdFromUrl(url) {
      const m = /#patient-row-(.+)$/.exec(url || '');
      return m ? m[1] : '';
    }

    function renderResults(items) {
      if (!items || items.length === 0) {
        renderEmpty();
        return;
      }

      // Group by category, keeping the order the server returned them in
      const groups = {};
      const order = [];
      items.forEach((item) => {
        const cat = item.category || 'Results';
        if (!groups[cat]) { groups[cat] = []; order.push(cat); }
        groups[cat].push(item);
      });

      let idx = 0;
      let html = '';
      order.forEach((cat) => {
        html += `<div class="hr-global-search-category">${escapeHtml(cat)}</div>`;
        groups[cat].forEach((item) => {
          const url = item.url || '#';
          const pid = patientIdFromUrl(url);
          html += `
          <a class="hr-global-search-item" href="${escapeHtml(url)}"
             ${pid ? `data-patient-id="${escapeHtml(pid)}"` : ''}
             data-index="${idx++}" role="option">
            <span class="hr-global-search-icon">
              <i class="${escapeHtml(item.icon || 'fa-solid fa-circle')}"></i>
            </span>
            <span class="hr-global-search-content">
              <span class="hr-global-search-title">${escapeHtml(item.title || '')}</span>
              ${item.subtitle ? `<br><span class="hr-global-search-subtitle">${escapeHtml(item.subtitle)}</span>` : ''}
            </span>
          </a>`;
        });
      });

      showState(html);
      attachItemClickHandlers();
    }

    function handlePatientSelection(patientId, targetUrl) {
      closePanel();

      const isOnMyPatients = window.location.pathname.includes('/doctor-my-patients');
      const hash = `#patient-row-${patientId}`;

      if (isOnMyPatients) {
        window.location.hash = hash;
        const row = document.getElementById(`patient-row-${patientId}`);
        if (row) {
          row.style.display = '';
          row.classList.add('hr-row-highlight');
          row.scrollIntoView({ behavior: 'smooth', block: 'center' });

          const viewBtn = row.querySelector('[data-action="view-patient"]');
          if (viewBtn) {
            setTimeout(() => {
              viewBtn.click();
            }, 300);
          }

          setTimeout(() => {
            row.classList.remove('hr-row-highlight');
          }, 3000);
        }
      } else {
        window.location.href = targetUrl || `/doctor-my-patients${hash}`;
      }
    }

    function attachItemClickHandlers() {
      const items = panel.querySelectorAll('.hr-global-search-item');
      items.forEach((item) => {
        item.addEventListener('click', (e) => {
          const patientId = item.getAttribute('data-patient-id');
          const url = item.getAttribute('href');
          closePanel();
          if (patientId && window.location.pathname.includes('/doctor-my-patients')) {
            e.preventDefault();
            handlePatientSelection(patientId, url);
          }
        });
      });
    }

    async function executeSearch(query) {
      const term = (query || '').trim();
      if (!term) {
        closePanel();
        panel.innerHTML = '';
        return;
      }

      const pages = matchingPages(term);

      // One character: just the matching pages (records need 2+ characters).
      if (term.length < 2) {
        requestId++;
        if (abortController) { abortController.abort(); }
        renderResults(pages);
        return;
      }

      if (pages.length) { renderResults(pages); } else { renderLoading(); }

      const currentId = ++requestId;
      if (abortController) {
        abortController.abort();
      }
      abortController = new AbortController();

      try {
        const response = await fetch(
          `${searchUrl}?q=${encodeURIComponent(term)}`,
          {
            credentials: 'same-origin',
            signal: abortController.signal
          }
        );

        if (currentId !== requestId) return;

        if (!response.ok) {
          if (pages.length) { renderResults(pages); } else { renderError(); }
          return;
        }

        const data = await response.json();
        if (currentId !== requestId) return;

        // Pages first, then the doctor's own records
        renderResults(pages.concat(data.results || data.patients || []));
      } catch (err) {
        if (err.name === 'AbortError') return;
        if (currentId !== requestId) return;
        if (pages.length) { renderResults(pages); } else { renderError(); }
      }
    }

    // Input event with 250ms debounce
    input.addEventListener('input', (e) => {
      clearTimeout(debounceTimer);
      const val = e.target.value;
      if (!val || !val.trim()) {
        closePanel();
        panel.innerHTML = '';
        return;
      }
      debounceTimer = setTimeout(() => {
        executeSearch(val);
      }, 250);
    });

    // Keyboard navigation
    input.addEventListener('keydown', (e) => {
      const items = panel.querySelectorAll('.hr-global-search-item');
      if (!panel.classList.contains('show') || items.length === 0) {
        if (e.key === 'Escape') {
          closePanel();
          input.blur();
        }
        return;
      }

      if (e.key === 'ArrowDown') {
        e.preventDefault();
        selectedIndex = (selectedIndex + 1) % items.length;
        updateActiveItem(items);
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        selectedIndex = selectedIndex <= 0 ? items.length - 1 : selectedIndex - 1;
        updateActiveItem(items);
      } else if (e.key === 'Enter') {
        if (selectedIndex >= 0 && selectedIndex < items.length) {
          e.preventDefault();
          items[selectedIndex].click();
        } else if (items.length > 0) {
          e.preventDefault();
          items[0].click();
        }
      } else if (e.key === 'Escape') {
        e.preventDefault();
        closePanel();
        input.blur();
      }
    });

    function updateActiveItem(items) {
      items.forEach((item, idx) => {
        if (idx === selectedIndex) {
          item.classList.add('active');
          item.scrollIntoView({ block: 'nearest' });
        } else {
          item.classList.remove('active');
        }
      });
    }

    // Focus re-opening
    input.addEventListener('focus', () => {
      if (input.value.trim().length > 0 && panel.innerHTML.trim() !== '') {
        openPanel();
      }
    });

    // Dismiss on click outside
    document.addEventListener('click', (e) => {
      if (!searchWrap.contains(e.target)) {
        closePanel();
      }
    });

    // Expose API
    window.HRDoctorGlobalSearch = {
      search: executeSearch,
      close: closePanel
    };
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initDoctorGlobalSearch);
  } else {
    initDoctorGlobalSearch();
  }
})();