/* =========================================================
   HEALTH RING — Admin Dashboard Behavior
   Sidebar toggle · Dark mode · Animated counters
   Mark-all-read · Chart.js configurations
   ========================================================= */

document.addEventListener('DOMContentLoaded', () => {
  initSidebarToggle();
  initThemeToggle();
  animateCounters();
  initMarkAllRead();
  initDashboardExport();
  initCharts();
});

/* ---------------------------------------------------------
   Sidebar toggle (mobile / tablet)
--------------------------------------------------------- */
function initSidebarToggle(){
  const sidebar = document.getElementById('hrSidebar');
  const toggle  = document.getElementById('hrSidebarToggle');
  const overlay = document.getElementById('hrOverlay');
  if(!sidebar || !toggle || !overlay) return;

  const open  = () => { sidebar.classList.add('show'); overlay.classList.add('show'); };
  const close = () => { sidebar.classList.remove('show'); overlay.classList.remove('show'); };

  toggle.addEventListener('click', () => {
    sidebar.classList.contains('show') ? close() : open();
  });
  overlay.addEventListener('click', close);

  window.addEventListener('resize', () => {
    if(window.innerWidth > 1199.98) close();
  });
}

/* ---------------------------------------------------------
   Dark mode toggle (persisted)
--------------------------------------------------------- */
function initThemeToggle(){
  const btn  = document.getElementById('hrThemeToggle');
  const html = document.documentElement;
  if(!btn) return;

  const saved = localStorage.getItem('hr-admin-theme');
  if(saved) setTheme(saved);

  btn.addEventListener('click', () => {
    const current = html.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
    setTheme(current === 'dark' ? 'light' : 'dark');
    refreshChartsTheme();
  });

  function setTheme(mode){
    html.setAttribute('data-theme', mode);
    localStorage.setItem('hr-admin-theme', mode);
    const icon = btn.querySelector('i');
    if(icon){
      icon.className = mode === 'dark' ? 'fa-solid fa-sun' : 'fa-solid fa-moon';
    }
  }
}

/* ---------------------------------------------------------
   Animated counters for stat cards
--------------------------------------------------------- */
function animateCounters(){
  const counters = document.querySelectorAll('[data-counter]');
  const duration = 1200;

  const run = (el) => {
    const target = parseInt(el.getAttribute('data-counter'), 10) || 0;
    const start = performance.now();

    const step = (now) => {
      const progress = Math.min((now - start) / duration, 1);
      const eased = 1 - Math.pow(1 - progress, 3); // ease-out cubic
      const value = Math.floor(eased * target);
      el.textContent = value.toLocaleString('en-US');
      if(progress < 1){
        requestAnimationFrame(step);
      } else {
        el.textContent = target.toLocaleString('en-US');
      }
    };
    requestAnimationFrame(step);
  };

  const observer = new IntersectionObserver((entries) => {
    entries.forEach(entry => {
      if(entry.isIntersecting){
        run(entry.target);
        observer.unobserve(entry.target);
      }
    });
  }, { threshold: .4 });

  counters.forEach(el => observer.observe(el));
}

/* ---------------------------------------------------------
   Notifications — Mark All Read
--------------------------------------------------------- */
function initMarkAllRead(){
  const btn = document.getElementById('hrMarkAllRead');
  const countEl = document.getElementById('hrUnreadCount');
  if(!btn) return;

  btn.addEventListener('click', async () => {
    const meta = document.querySelector('meta[name="csrf-token"]');
    btn.disabled = true;
    try{
      const response = await fetch('/admin/notifications/mark-all-read', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'X-CSRFToken': meta ? meta.content : '' }
      });
      const payload = await response.json().catch(() => ({}));
      if(!response.ok || !payload.success) throw new Error('failed');
    }
    catch(error){
      btn.disabled = false;
      alert('Could not mark notifications as read. Please try again.');
      return;
    }
    document.querySelectorAll('.hr-notif-item.unread').forEach(item => {
      item.classList.remove('unread');
      item.removeAttribute('data-unread');
      const dot = item.querySelector('.hr-unread-dot');
      if(dot) dot.remove();
    });
    if(countEl) countEl.textContent = '0';
    document.querySelectorAll('.hr-topbar .hr-dot').forEach(d => d.remove());
    btn.disabled = false;
  });
}

/* ---------------------------------------------------------
   Export — downloads the dashboard summary cards as CSV
--------------------------------------------------------- */
function initDashboardExport(){
  const btn = document.getElementById('hrDashExport');
  if(!btn) return;
  btn.addEventListener('click', () => {
    const esc = v => '"' + String(v).replace(/"/g, '""') + '"';
    const rows = [['Metric', 'Value', 'Note']];
    document.querySelectorAll('.hr-stat-card').forEach(card => {
      const label = card.querySelector('.hr-stat-label');
      const value = card.querySelector('.hr-stat-value');
      const desc = card.querySelector('.hr-stat-desc');
      if(!label || !value) return;
      rows.push([
        label.textContent.trim(),
        value.textContent.trim(),
        desc ? desc.textContent.trim().replace(/\s+/g, ' ') : ''
      ]);
    });
    const csv = '\ufeff' + rows.map(r => r.map(esc).join(',')).join('\r\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'admin-dashboard-summary-' + new Date().toISOString().slice(0, 10) + '.csv';
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  });
}

/* ---------------------------------------------------------
   Chart.js — shared helpers
--------------------------------------------------------- */
let hrChartInstances = [];

function chartColors(){
  const dark = document.documentElement.getAttribute('data-theme') === 'dark';
  return {
    grid: dark ? 'rgba(255,255,255,.06)' : 'rgba(15,23,42,.06)',
    text: dark ? '#94A3B8' : '#64748B',
    primary: '#2563EB',
    green:   '#10B981',
    red:     '#EF4444',
    orange:  '#F59E0B',
    purple:  '#7C3AED',
    teal:    '#0EA5A5'
  };
}

function gradientFill(canvas, hexColor){
  const ctx = canvas.getContext('2d');
  const gradient = ctx.createLinearGradient(0, 0, 0, canvas.height || 260);
  gradient.addColorStop(0, hexToRgba(hexColor, .22));
  gradient.addColorStop(1, hexToRgba(hexColor, 0));
  return gradient;
}

function hexToRgba(hex, alpha){
  const r = parseInt(hex.slice(1,3), 16);
  const g = parseInt(hex.slice(3,5), 16);
  const b = parseInt(hex.slice(5,7), 16);
  return `rgba(${r},${g},${b},${alpha})`;
}

function baseLineOptions(c, singleSeries){
  return {
    responsive: true, maintainAspectRatio: false,
    interaction: { mode: 'index', intersect: false },
    plugins: {
      legend: { display: !singleSeries, position: 'bottom', labels: { boxWidth: 8, boxHeight: 8, usePointStyle: true, padding: 14, font: { size: 11.5 } } }
    },
    scales: {
      x: { grid: { display: false }, ticks: { font: { size: 11 } } },
      y: { beginAtZero: true, grid: { color: c.grid }, ticks: { precision: 0, font: { size: 11 } } }
    }
  };
}

function baseDoughnutOptions(){
  return {
    responsive: true, maintainAspectRatio: false,
    cutout: '68%',
    plugins: {
      legend: { position: 'bottom', labels: { boxWidth: 8, boxHeight: 8, usePointStyle: true, padding: 14, font: { size: 11.5 } } }
    }
  };
}

/* ---------------------------------------------------------
   Chart.js — initialize all dashboard charts
--------------------------------------------------------- */
function initCharts(){
  if(typeof Chart === 'undefined') return;
  const c = chartColors();
  Chart.defaults.font.family = "'Inter', sans-serif";
  Chart.defaults.color = c.text;
  hrChartInstances = [];

  /* Chart data is rendered by the server (scoped to this admin's hospital). */
  let chartData = {};
  try {
    const chartDataEl = document.getElementById('adminChartsData');
    chartData = chartDataEl ? JSON.parse(chartDataEl.textContent) : {};
  } catch (err) {
    chartData = {};
  }
  const pick = (key) => chartData[key] || {};

  /* ---------- Patient Growth (line) ---------- */
  const ctxPatientGrowth = document.getElementById('chartPatientGrowth');
  if(ctxPatientGrowth){
    hrChartInstances.push(new Chart(ctxPatientGrowth, {
      type: 'line',
      data: {
        labels: pick('patient_growth').labels || [],
        datasets: [{
          label: 'New Patients',
          data: pick('patient_growth').data || [],
          borderColor: c.primary,
          backgroundColor: gradientFill(ctxPatientGrowth, c.primary),
          fill: true, tension: .4, borderWidth: 2.5,
          pointRadius: 0, pointHoverRadius: 5
        }]
      },
      options: baseLineOptions(c, true)
    }));
  }

  /* ---------- Health Ring Status (doughnut) ---------- */
  const ctxRingStatus = document.getElementById('chartRingStatus');
  if(ctxRingStatus){
    hrChartInstances.push(new Chart(ctxRingStatus, {
      type: 'doughnut',
      data: {
        labels: pick('ring_status').labels || [],
        datasets: [{
          data: pick('ring_status').data || [],
          backgroundColor: [c.green, c.orange, '#F97316', c.text ? '#94A3B8' : '#94A3B8', c.red],
          borderWidth: 0,
          hoverOffset: 6
        }]
      },
      options: baseDoughnutOptions()
    }));
  }

  /* ---------- Appointments (bar) ---------- */
  const ctxAppointments = document.getElementById('chartAppointments');
  if(ctxAppointments){
    hrChartInstances.push(new Chart(ctxAppointments, {
      type: 'bar',
      data: {
        labels: pick('appointments').labels || [],
        datasets: [{
          label: 'Appointments',
          data: pick('appointments').data || [],
          backgroundColor: c.primary,
          borderRadius: 8,
          maxBarThickness: 24
        }]
      },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { grid: { display: false }, ticks: { font: { size: 11 } } },
          y: { beginAtZero: true, grid: { color: c.grid }, ticks: { precision: 0, font: { size: 11 } } }
        }
      }
    }));
  }

  /* ---------- Emergency Alerts (line) ---------- */
  const ctxEmergency = document.getElementById('chartEmergencyAlerts');
  if(ctxEmergency){
    hrChartInstances.push(new Chart(ctxEmergency, {
      type: 'line',
      data: {
        labels: pick('emergency_alerts').labels || [],
        datasets: [{
          label: 'Alerts',
          data: pick('emergency_alerts').data || [],
          borderColor: c.red,
          backgroundColor: gradientFill(ctxEmergency, c.red),
          fill: true, tension: .4, borderWidth: 2.5,
          pointRadius: 3, pointBackgroundColor: c.red
        }]
      },
      options: baseLineOptions(c, true)
    }));
  }

  /* ---------- Hospital Distribution (pie) ---------- */
  const ctxHospitalDist = document.getElementById('chartHospitalDistribution');
  if(ctxHospitalDist){
    hrChartInstances.push(new Chart(ctxHospitalDist, {
      type: 'pie',
      data: {
        labels: pick('doctor_specialties').labels || [],
        datasets: [{
          data: pick('doctor_specialties').data || [],
          backgroundColor: [c.primary, c.purple, c.teal, c.orange, c.green, c.red],
          borderWidth: 0,
          hoverOffset: 6
        }]
      },
      options: baseDoughnutOptions()
    }));
  }

  /* ---------- Monthly Reports (bar) ---------- */
  const ctxMonthlyReports = document.getElementById('chartMonthlyReports');
  if(ctxMonthlyReports){
    hrChartInstances.push(new Chart(ctxMonthlyReports, {
      type: 'bar',
      data: {
        labels: pick('monthly_reports').labels || [],
        datasets: (pick('monthly_reports').datasets || []).map((ds, i) => ({
          label: ds.label,
          data: ds.data,
          backgroundColor: [c.primary, c.purple, c.teal, c.orange][i % 4],
          borderRadius: 6,
          maxBarThickness: 22
        }))
      },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { position: 'bottom', labels: { boxWidth: 8, boxHeight: 8, usePointStyle: true, padding: 14, font: { size: 11.5 } } } },
        scales: {
          x: { stacked: true, grid: { display: false }, ticks: { font: { size: 11 } } },
          y: { stacked: true, beginAtZero: true, grid: { color: c.grid }, ticks: { precision: 0, font: { size: 11 } } }
        }
      }
    }));
  }
}

/* ---------------------------------------------------------
   Refresh chart colors when theme changes
--------------------------------------------------------- */
function refreshChartsTheme(){
  hrChartInstances.forEach(chart => chart.destroy());
  initCharts();
}/* ==========================================================
   ADMIN GLOBAL SEARCH
   ========================================================== */
document.addEventListener('DOMContentLoaded', () => {
  initAdminGlobalSearch();
});
function initAdminGlobalSearch(){
  const input = document.getElementById('hrSearchInput');
  const panel = document.getElementById('hrGlobalSearchResults');
  const wrap = document.getElementById('hrGlobalSearchWrap');
  if(!input || !panel || !wrap) return;
  const searchUrl = input.dataset.searchUrl;
  let timer = null;
  let controller = null;
  function escapeText(value){
    const div = document.createElement('div');
    div.textContent = value == null ? '' : String(value);
    return div.innerHTML;
  }
  function closeResults(){
    panel.classList.remove('show');
    panel.innerHTML = '';
  }
  function showMessage(message, icon){
    panel.innerHTML = `
      <div class="hr-search-empty">
        <i class="fa-solid ${icon}"></i>
        ${escapeText(message)}
      </div>
    `;
    panel.classList.add('show');
  }
  function renderResults(items){
    if(!items || items.length === 0){
      showMessage('No results found', 'fa-magnifying-glass');
      return;
    }
    const groups = {};
    items.forEach(item => {
      const category = item.category || 'Results';
      if(!groups[category]) groups[category] = [];
      groups[category].push(item);
    });
    let html = '';
    Object.keys(groups).forEach(category => {
      html += `
        <div class="hr-global-search-category">
          ${escapeText(category)}
        </div>
      `;
      groups[category].forEach(item => {
        html += `
          <a
            class="hr-global-search-item"
            href="${escapeText(item.url || '#')}"
          >
            <span class="hr-global-search-icon">
              <i class="${escapeText(item.icon || 'fa-solid fa-circle')}"></i>
            </span>
            <span class="hr-global-search-content">
              <span class="hr-global-search-title">
                ${escapeText(item.title || '')}
              </span>
              <br>
              <span class="hr-global-search-subtitle">
                ${escapeText(item.subtitle || '')}
              </span>
            </span>
          </a>
        `;
      });
    });
    panel.innerHTML = html;
    panel.classList.add('show');
  }
  async function search(value){
    const query = value.trim();
    if(query.length < 2){
      closeResults();
      return;
    }
    if(!searchUrl){
      showMessage('Search is unavailable', 'fa-triangle-exclamation');
      return;
    }
    if(controller) controller.abort();
    controller = new AbortController();
    showMessage('Searching...', 'fa-spinner fa-spin');
    try{
      const response = await fetch(
        `${searchUrl}?q=${encodeURIComponent(query)}`,
        {
          credentials: 'same-origin',
          signal: controller.signal
        }
      );
      if(!response.ok){
        showMessage('Search failed', 'fa-triangle-exclamation');
        return;
      }
      const payload = await response.json();
      renderResults(payload.results || []);
    }
    catch(error){
      if(error.name === 'AbortError') return;
      showMessage('Search failed', 'fa-triangle-exclamation');
    }
  }
  input.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(() => search(input.value), 300);
  });
  input.addEventListener('keydown', event => {
    if(event.key === 'Escape'){
      closeResults();
      input.blur();
    }
  });
  document.addEventListener('click', event => {
    if(!wrap.contains(event.target)){
      closeResults();
    }
  });
}

/* ---------------------------------------------------------
   Server-driven styles
   Jinja values are passed as data attributes (data-bg, data-width)
   and applied here, so no Jinja expressions sit inside inline
   style="" attributes (which editors flag as CSS errors).
--------------------------------------------------------- */
function initDataDrivenStyles(){
  document.querySelectorAll('[data-bg]').forEach(el => {
    el.style.background = el.getAttribute('data-bg');
  });
  document.querySelectorAll('[data-width]').forEach(el => {
    const pct = parseFloat(el.getAttribute('data-width'));
    el.style.width = (isNaN(pct) ? 0 : Math.max(0, Math.min(100, pct))) + '%';
  });
}
document.addEventListener('DOMContentLoaded', initDataDrivenStyles);