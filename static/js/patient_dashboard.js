/* =========================================================
   HEALTH RING — Patient Dashboard Behavior
   Sidebar toggle · Dark mode · Live date · Animated counters
   Mark-all-read · Emergency SOS · Chart.js configurations
   ========================================================= */

let dashboardData = {};
try {
  const _el = document.getElementById('dashboard-data');
  if(_el) dashboardData = JSON.parse(_el.textContent) || {};
} catch(e){ dashboardData = {}; }

document.addEventListener('DOMContentLoaded', () => {
  initSidebarToggle();
  initThemeToggle();
  setTodayDate();
  animateCounters();
  initMarkAllRead();
  initSosButton();
  initCharts();
  initGlobalSearch();
  initLiveRefresh();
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

  const saved = localStorage.getItem('hr-patient-theme');
  if(saved) setTheme(saved);

  btn.addEventListener('click', () => {
    const current = html.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
    setTheme(current === 'dark' ? 'light' : 'dark');
    refreshChartsTheme();
  });

  function setTheme(mode){
    html.setAttribute('data-theme', mode);
    localStorage.setItem('hr-patient-theme', mode);
    const icon = btn.querySelector('i');
    if(icon){
      icon.className = mode === 'dark' ? 'fa-solid fa-sun' : 'fa-solid fa-moon';
    }
  }
}

/* ---------------------------------------------------------
   Today's date in the welcome banner
--------------------------------------------------------- */
function setTodayDate(){
  const el = document.getElementById('hrTodayDate');
  if(!el) return;
  const today = new Date();
  const options = { weekday: 'long', year: 'numeric', month: 'long', day: 'numeric' };
  el.textContent = today.toLocaleDateString('en-US', options);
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

  btn.addEventListener('click', () => {
    document.querySelectorAll('.hr-notif-item.unread').forEach(item => {
      item.classList.remove('unread');
      item.removeAttribute('data-unread');
      const dot = item.querySelector('.hr-unread-dot');
      if(dot) dot.remove();
    });
    if(countEl) countEl.textContent = '0';
  });
}

/* ---------------------------------------------------------
   Emergency SOS button
--------------------------------------------------------- */
function initSosButton(){
  const btn = document.getElementById('hrSosBtn');
  if(!btn) return;
  btn.addEventListener('click', () => {
    const href = btn.getAttribute('data-href');
    if(href) window.location.href = href;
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
      y: { grid: { color: c.grid }, ticks: { font: { size: 11 } } }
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

  /* ---------- Heart Rate Trend (line) ---------- */
  const ctxHeartRate = document.getElementById('chartHeartRateTrend');
  if(ctxHeartRate){
    hrChartInstances.push(new Chart(ctxHeartRate, {
      type: 'line',
      data: {
        labels: dashboardData.hrLabels || [],
        datasets: [{
          label: 'Heart Rate (bpm)',
          data: dashboardData.hr || [],
          borderColor: c.red,
          backgroundColor: gradientFill(ctxHeartRate, c.red),
          fill: true, tension: .4, borderWidth: 2.5,
          pointRadius: 0, pointHoverRadius: 5
        }]
      },
      options: baseLineOptions(c, true)
    }));
  }

  /* ---------- SpO2 Trend (line) ---------- */
  const ctxSpo2 = document.getElementById('chartSpo2Trend');
  if(ctxSpo2){
    hrChartInstances.push(new Chart(ctxSpo2, {
      type: 'line',
      data: {
        labels: dashboardData.spo2Labels || [],
        datasets: [{
          label: 'SpO₂ (%)',
          data: dashboardData.spo2 || [],
          borderColor: c.primary,
          backgroundColor: gradientFill(ctxSpo2, c.primary),
          fill: true, tension: .4, borderWidth: 2.5,
          pointRadius: 3, pointBackgroundColor: c.primary
        }]
      },
      options: baseLineOptions(c, true)
    }));
  }

  /* ---------- Sleep Analysis (doughnut) ---------- */
  const ctxSleep = document.getElementById('chartSleepAnalysis');
  if(ctxSleep){
    hrChartInstances.push(new Chart(ctxSleep, {
      type: 'doughnut',
      data: {
        labels: ['Slept', 'To 8 hr goal'],
        datasets: [{
          data: [dashboardData.sleepHours || 0, Math.max(0, 8 - (dashboardData.sleepHours || 0))],
          backgroundColor: [c.purple, c.grid],
          borderWidth: 0,
          hoverOffset: 6
        }]
      },
      options: baseDoughnutOptions()
    }));
  }

  /* ---------- Weekly Steps (bar) ---------- */
  const ctxSteps = document.getElementById('chartWeeklySteps');
  if(ctxSteps){
    hrChartInstances.push(new Chart(ctxSteps, {
      type: 'bar',
      data: {
        labels: dashboardData.weekLabels || [],
        datasets: [{
          label: 'Steps',
          data: dashboardData.steps || [],
          backgroundColor: '#0EA5A5',
          borderRadius: 8,
          maxBarThickness: 22
        }]
      },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { grid: { display: false }, ticks: { font: { size: 11 } } },
          y: { grid: { color: c.grid }, ticks: { font: { size: 11 } } }
        }
      }
    }));
  }

  /* ---------- Stress Level (line) ---------- */
  const ctxStress = document.getElementById('chartStressLevel');
  if(ctxStress){
    hrChartInstances.push(new Chart(ctxStress, {
      type: 'line',
      data: {
        labels: dashboardData.weekLabels || [],
        datasets: [{
          label: 'Stress Index',
          data: dashboardData.stress || [],
          borderColor: c.orange,
          backgroundColor: gradientFill(ctxStress, c.orange),
          fill: true, tension: .4, borderWidth: 2.5,
          pointRadius: 3, pointBackgroundColor: c.orange
        }]
      },
      options: baseLineOptions(c, true)
    }));
  }

  /* ---------- Calories Burned (bar) ---------- */
  const ctxCalories = document.getElementById('chartCaloriesBurned');
  if(ctxCalories){
    hrChartInstances.push(new Chart(ctxCalories, {
      type: 'bar',
      data: {
        labels: dashboardData.weekLabels || [],
        datasets: [{
          label: 'Calories (kcal)',
          data: dashboardData.calories || [],
          backgroundColor: c.orange,
          borderRadius: 8,
          maxBarThickness: 26
        }]
      },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: {
          x: { grid: { display: false }, ticks: { font: { size: 11 } } },
          y: { grid: { color: c.grid }, ticks: { font: { size: 11 } } }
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
}

/* ---------------------------------------------------------
   Topbar global search (all Patient Dashboard sections)
   GET data-search-url?q=...  ->  { results: [{category,title,subtitle,url,icon}] }
--------------------------------------------------------- */
function initGlobalSearch(){
  const input = document.getElementById('hrSearchInput');
  const wrap  = document.getElementById('hrGlobalSearchWrap') || (input && input.closest('.hr-search'));
  const panel = document.getElementById('hrGlobalSearchResults');
  const url   = input && input.getAttribute('data-search-url');
  if(!input || !panel || !url) return;

  let timer = null;
  let controller = null;
  let active = -1;

  const navLinks = Array.from(document.querySelectorAll('.hr-sidebar a.hr-nav-item'))
    .map(a => ({
      title: a.textContent.replace(/\s+/g, ' ').trim(),
      url: a.getAttribute('href') || '',
      icon: (a.querySelector('i') && a.querySelector('i').className) || 'fa-solid fa-compass'
    }))
    .filter(item => item.title && item.url && item.url !== '#');

  const matchNavigation = (q) => {
    const needle = q.toLowerCase();
    return navLinks
      .filter(item => item.title.toLowerCase().includes(needle))
      .slice(0, 5)
      .map(item => ({
        category: 'Navigation',
        title: item.title,
        subtitle: 'Open page',
        url: item.url,
        icon: item.icon
      }));
  };

  const safeUrl = (raw) => {
    if(!raw || typeof raw !== 'string') return '#';
    try{
      const parsed = new URL(raw, window.location.origin);
      return parsed.origin === window.location.origin ? parsed.pathname + parsed.search + parsed.hash : '#';
    }catch(_err){
      return '#';
    }
  };

  const items = () => Array.from(panel.querySelectorAll('.hr-gs-item'));

  const close = () => {
    panel.hidden = true;
    panel.textContent = '';
    active = -1;
  };

  const setActive = (index) => {
    const list = items();
    list.forEach(el => el.classList.remove('active'));
    if(!list.length) { active = -1; return; }
    active = (index + list.length) % list.length;
    list[active].classList.add('active');
    list[active].scrollIntoView({ block: 'nearest' });
  };

  const render = (results) => {
    panel.textContent = '';
    active = -1;

    if(!results.length){
      const empty = document.createElement('div');
      empty.className = 'hr-gs-empty';
      empty.textContent = 'No matching results found.';
      panel.appendChild(empty);
      panel.hidden = false;
      return;
    }

    let lastCategory = null;
    results.forEach(r => {
      if(r.category !== lastCategory){
        const head = document.createElement('div');
        head.className = 'hr-gs-category';
        head.textContent = r.category;
        panel.appendChild(head);
        lastCategory = r.category;
      }

      const link = document.createElement('a');
      link.className = 'hr-gs-item';
      link.href = safeUrl(r.url);

      const icon = document.createElement('i');
      icon.className = 'hr-gs-icon ' + (r.icon || 'fa-solid fa-magnifying-glass');

      const text = document.createElement('span');
      text.className = 'hr-gs-text';
      const title = document.createElement('span');
      title.className = 'hr-gs-title';
      title.textContent = r.title || '';
      const sub = document.createElement('span');
      sub.className = 'hr-gs-sub';
      sub.textContent = r.subtitle || '';
      text.appendChild(title);
      text.appendChild(sub);

      link.appendChild(icon);
      link.appendChild(text);
      panel.appendChild(link);
    });

    panel.hidden = false;
  };

  const mergeNavAndBackend = (navMatches, backendResults) => {
    const navUrls = new Set(navMatches.map(item => safeUrl(item.url)));
    const filteredBackend = backendResults.filter(item => {
      if(item.category === 'Pages' && navUrls.has(safeUrl(item.url))) return false;
      return true;
    });
    const nonPageBackend = filteredBackend.filter(item => item.category !== 'Pages');
    const pageBackend = filteredBackend.filter(item => item.category === 'Pages');
    return nonPageBackend.concat(navMatches, pageBackend);
  };

  const search = async (q) => {
    const navMatches = matchNavigation(q);
    if(controller) controller.abort();
    controller = new AbortController();

    try{
      const res = await fetch(url + '?q=' + encodeURIComponent(q), {
        headers: { 'Accept': 'application/json' },
        credentials: 'same-origin',
        signal: controller.signal
      });
      if(!res.ok){
        if(navMatches.length) render(navMatches);
        else close();
        return;
      }
      const data = await res.json();
      // ignore an answer for text the user has already changed
      if(input.value.trim() !== q) return;
      const backendResults = Array.isArray(data.results) ? data.results : [];
      render(mergeNavAndBackend(navMatches, backendResults));
    }catch(e){
      if(e.name !== 'AbortError'){
        if(navMatches.length) render(navMatches);
        else close();
      }
    }
  };

  input.addEventListener('input', () => {
    clearTimeout(timer);
    const q = input.value.trim();
    if(q.length < 2){
      if(controller) controller.abort();
      close();
      return;
    }
    timer = setTimeout(() => search(q), 250);
  });

  input.addEventListener('focus', () => {
    if(input.value.trim().length >= 2 && panel.children.length > 0){
      panel.hidden = false;
    }
  });

  input.addEventListener('keydown', (e) => {
    if(e.key === 'Escape'){ close(); return; }
    if(panel.hidden) return;
    if(e.key === 'ArrowDown'){ e.preventDefault(); setActive(active + 1); }
    else if(e.key === 'ArrowUp'){ e.preventDefault(); setActive(active - 1); }
    else if(e.key === 'Enter'){
      const list = items();
      const target = list[active] || list[0];
      if(target){ e.preventDefault(); window.location.href = target.href; }
    }
  });

  document.addEventListener('click', (e) => {
    if(wrap ? !wrap.contains(e.target) : !e.target.closest('.hr-search')) close();
  });
}

/* ---------------------------------------------------------
   Dashboard live refresh
   Asks /patient-dashboard?live=<key> every 15 s. The server answers
   {changed:false} unless a new reading / ring update exists, so the
   page is only touched when there is something new to show.
--------------------------------------------------------- */
const HR_LIVE_INTERVAL_MS = 15000;

function initLiveRefresh(){
  const root = document.querySelector('[data-live-key]');
  const url  = root && root.getAttribute('data-live-url');
  if(!root || !url) return;

  let key = root.getAttribute('data-live-key');
  let busy = false;
  let stopped = false;
  let timer = null;

  const tick = async () => {
    if(stopped || busy || document.hidden) return;
    busy = true;

    try{
      const res = await fetch(url + '?live=' + encodeURIComponent(key), {
        headers: { 'Accept': 'application/json' },
        credentials: 'same-origin',
        cache: 'no-store'
      });

      // Session ended: stop polling instead of reading a login page
      if(res.redirected || res.status === 401 || res.status === 403){
        stopped = true;
        clearInterval(timer);
        return;
      }
      if(!res.ok) return;

      const data = await res.json();
      if(data && data.success && data.changed){
        key = data.key;
        root.setAttribute('data-live-key', key);
        applyLiveData(data);
      }
    }catch(e){
      /* network hiccup: try again on the next tick */
    }finally{
      busy = false;
    }
  };

  timer = setInterval(tick, HR_LIVE_INTERVAL_MS);
  document.addEventListener('visibilitychange', () => {
    if(!document.hidden) tick();
  });
}

function applyLiveData(data){
  const fields = data.fields || {};

  document.querySelectorAll('[data-live]').forEach(el => {
    const value = fields[el.getAttribute('data-live')];
    if(value !== undefined) el.textContent = value;
  });

  const trends = data.trends || {};
  document.querySelectorAll('[data-live-trend]').forEach(el => {
    const t = trends[el.getAttribute('data-live-trend')];
    if(!t) return;
    el.className = t.cls;
    el.textContent = '';
    if(t.icon){
      const icon = document.createElement('i');
      icon.className = 'fa-solid ' + t.icon;
      el.appendChild(icon);
      el.appendChild(document.createTextNode(' '));
    }
    el.appendChild(document.createTextNode(t.text));
  });

  const chip = document.querySelector('[data-live-chip="heart_rate"]');
  if(chip && data.hr_chip){
    chip.textContent = data.hr_chip.text;
    chip.className = 'hr-chip ' + data.hr_chip.cls;
    chip.hidden = !data.hr_chip.text;
  }

  if(data.charts){
    dashboardData = data.charts;
    updateChartsData();
  }
}

/* Update the existing charts in place (no destroy / re-animate) */
function updateChartsData(){
  const bindings = {
    chartHeartRateTrend: ['hrLabels', 'hr'],
    chartSpo2Trend:      ['spo2Labels', 'spo2'],
    chartWeeklySteps:    ['weekLabels', 'steps'],
    chartStressLevel:    ['weekLabels', 'stress'],
    chartCaloriesBurned: ['weekLabels', 'calories']
  };

  hrChartInstances.forEach(chart => {
    const id = chart.canvas && chart.canvas.id;

    if(bindings[id]){
      chart.data.labels = dashboardData[bindings[id][0]] || [];
      chart.data.datasets[0].data = dashboardData[bindings[id][1]] || [];
    } else if(id === 'chartSleepAnalysis'){
      const slept = dashboardData.sleepHours || 0;
      chart.data.datasets[0].data = [slept, Math.max(0, 8 - slept)];
    }
    chart.update();
  });
}