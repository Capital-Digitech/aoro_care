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

/* Every init runs on its own: one failing widget (e.g. a chart) must never
   stop the others - in particular the topbar search - from starting. */
function hrSafe(fn){
  try{ fn(); }catch(e){ console.error('[patient dashboard] ' + (fn.name || 'init') + ' failed:', e); }
}

document.addEventListener('DOMContentLoaded', () => {
  [
    initSidebarToggle, initThemeToggle, setTodayDate, animateCounters,
    initMarkAllRead, initSosButton, initAgoClock, initCharts, initLiveRefresh
  ].forEach(hrSafe);
});

// Topbar search: its own listener (same pattern as the admin dashboard)
document.addEventListener('DOMContentLoaded', () => hrSafe(initGlobalSearch));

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
function getCsrfToken(){
  const meta = document.querySelector('meta[name="csrf-token"]');
  return meta ? meta.getAttribute('content') : '';
}

function initMarkAllRead(){
  const btn = document.getElementById('hrMarkAllRead');
  const countEl = document.getElementById('hrUnreadCount');
  const url = btn && btn.getAttribute('data-url');
  if(!btn || !url) return;

  btn.addEventListener('click', async () => {
    if(btn.disabled) return;
    btn.disabled = true;

    try{
      const res = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': getCsrfToken() },
        body: JSON.stringify({}),
        credentials: 'same-origin'
      });
      const data = await res.json().catch(() => null);
      if(!res.ok || !data || !data.success) throw new Error('mark-all-read failed');

      // Server confirmed: now update the screen
      document.querySelectorAll('.hr-notif-item.unread').forEach(item => {
        item.classList.remove('unread');
        item.removeAttribute('data-unread');
        const dot = item.querySelector('.hr-unread-dot');
        if(dot) dot.remove();
      });
      if(countEl) countEl.textContent = '0';
      const topDot = document.getElementById('hrNotifDot');
      if(topDot) topDot.style.display = 'none';
    }catch(e){
      const original = btn.textContent;
      btn.textContent = 'Failed - try again';
      setTimeout(() => { btn.textContent = original; }, 2500);
    }finally{
      btn.disabled = false;
    }
  });
}

/* ---------------------------------------------------------
   Emergency SOS button
--------------------------------------------------------- */
function initSosButton(){
  const btn = document.getElementById('hrSosBtn');
  if(!btn) return;

  const HOLD_MS = 2000;
  const hint = document.getElementById('hrSosHint');
  const hintDefault = hint ? hint.innerHTML : '';
  let startedAt = 0;
  let frame = null;
  let done = false;

  const setProgress = (p) => btn.style.setProperty('--hold', Math.round(p * 360) + 'deg');

  const reset = () => {
    if(frame) cancelAnimationFrame(frame);
    frame = null;
    startedAt = 0;
    btn.classList.remove('holding');
    setProgress(0);
    if(hint && !done) hint.innerHTML = hintDefault;
  };

  const step = (now) => {
    if(!startedAt) return;
    const p = Math.min((now - startedAt) / HOLD_MS, 1);
    setProgress(p);
    if(p >= 1){
      done = true;
      if(hint) hint.textContent = 'Opening SOS...';
      const href = btn.getAttribute('data-href');
      if(href) window.location.href = href;
      return;
    }
    frame = requestAnimationFrame(step);
  };

  const start = () => {
    if(done || startedAt) return;
    startedAt = performance.now();
    btn.classList.add('holding');
    if(hint) hint.textContent = 'Keep holding...';
    frame = requestAnimationFrame(step);
  };

  btn.addEventListener('pointerdown', (e) => {
    if(e.button !== undefined && e.button !== 0) return;
    start();
  });
  ['pointerup', 'pointerleave', 'pointercancel'].forEach(ev => btn.addEventListener(ev, reset));
  btn.addEventListener('contextmenu', (e) => e.preventDefault());

  // Keyboard: hold Enter / Space
  btn.addEventListener('keydown', (e) => {
    if((e.key === 'Enter' || e.key === ' ') && !e.repeat){ e.preventDefault(); start(); }
  });
  btn.addEventListener('keyup', (e) => {
    if(e.key === 'Enter' || e.key === ' ') reset();
  });
  btn.addEventListener('blur', reset);
}

/* ---------------------------------------------------------
   "x min / hr / days ago" labels (re-computed every minute from
   the reading's UTC timestamp, so they never go stale on screen)
--------------------------------------------------------- */
function agoInfo(iso){
  if(!iso) return { text: '--', stale: false };
  const then = new Date(iso).getTime();
  if(isNaN(then)) return { text: '--', stale: false };
  const secs = Math.max(0, Math.floor((Date.now() - then) / 1000));
  const mins = Math.floor(secs / 60);
  const hrs = Math.floor(mins / 60);
  const days = Math.floor(hrs / 24);
  let text;
  if(secs < 60) text = 'Just now';
  else if(mins < 60) text = mins + ' min ago';
  else if(hrs < 24) text = hrs + ' hr ago';
  else text = days === 1 ? '1 day ago' : days + ' days ago';
  return { text, stale: days >= 1 };
}

function refreshAgo(){
  document.querySelectorAll('[data-live-ago]').forEach(el => {
    const info = agoInfo(el.getAttribute('data-ts'));
    el.textContent = info.text;
    el.classList.toggle('is-stale', info.stale);
  });
}

function initAgoClock(){
  refreshAgo();
  setInterval(refreshAgo, 60000);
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
        labels: ['Slept', 'To ' + (dashboardData.sleepGoal || 7) + ' hr goal'],
        datasets: [{
          data: [dashboardData.sleepHours || 0, Math.max(0, (dashboardData.sleepGoal || 7) - (dashboardData.sleepHours || 0))],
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
          pointRadius: 3, pointBackgroundColor: c.orange,
          spanGaps: false   // days with no reading stay empty (null), never 0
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
  const panel = document.getElementById('hrGlobalSearchResults');
  const url   = input && input.getAttribute('data-search-url');
  if(!input || !panel || !url) return;

  let timer = null;
  let controller = null;
  let active = -1;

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

  const showMessage = (message, icon) => {
    panel.textContent = '';
    active = -1;
    const box = document.createElement('div');
    box.className = 'hr-gs-empty';
    const i = document.createElement('i');
    i.className = 'fa-solid ' + icon;
    box.appendChild(i);
    box.appendChild(document.createTextNode(' ' + message));
    panel.appendChild(box);
    panel.hidden = false;
  };

  const render = (results) => {
    panel.textContent = '';
    active = -1;

    if(!results.length){
      showMessage('No matching results found.', 'fa-magnifying-glass');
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
      link.href = r.url;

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

  const search = async (q) => {
    if(controller) controller.abort();
    controller = new AbortController();

    showMessage('Searching...', 'fa-spinner fa-spin');

    try{
      const res = await fetch(url + '?q=' + encodeURIComponent(q), {
        headers: { 'Accept': 'application/json' },
        credentials: 'same-origin',
        signal: controller.signal
      });
      if(input.value.trim() !== q) return;
      if(res.redirected || res.status === 401){
        showMessage('Session expired. Please log in again.', 'fa-triangle-exclamation');
        return;
      }
      if(!res.ok){
        showMessage('Search failed. Please try again.', 'fa-triangle-exclamation');
        return;
      }
      const data = await res.json();
      // ignore an answer for text the user has already changed
      if(input.value.trim() !== q) return;
      render(Array.isArray(data.results) ? data.results : []);
    }catch(e){
      if(e.name === 'AbortError') return;
      console.error('[patient search] failed:', e);
      showMessage('Search failed. Please try again.', 'fa-triangle-exclamation');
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
    if(!e.target.closest('.hr-search')) close();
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

  const ring = document.querySelector('[data-live-score]');
  if(ring && data.score){
    ring.setAttribute('data-tone', data.score.tone);
    ring.style.setProperty('--score-pct', data.score.pct + '%');
  }

  const bars = data.bars || {};
  document.querySelectorAll('[data-live-bar]').forEach(el => {
    const pct = bars[el.getAttribute('data-live-bar')];
    if(pct !== undefined) el.style.width = pct + '%';
  });

  const ago = data.ago || {};
  document.querySelectorAll('[data-live-ago]').forEach(el => {
    const a = ago[el.getAttribute('data-live-ago')];
    if(a) el.setAttribute('data-ts', a.ts || '');
  });
  refreshAgo();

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
      const goal = dashboardData.sleepGoal || 7;
      chart.data.labels = ['Slept', 'To ' + goal + ' hr goal'];
      chart.data.datasets[0].data = [slept, Math.max(0, goal - slept)];
    }
    chart.update();
  });
}