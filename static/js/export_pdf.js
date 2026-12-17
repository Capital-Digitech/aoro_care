/* All admin / super admin "Export" buttons download a PDF. */
(function () {
  const EMPTY_IDS = ['hrEmptyRow', 'hrDynamicEmptyRow'];

  /* Pages whose rows carry more detail (data-*) than the visible table. */
  const DETAIL = {
    hrAlertTable: {
      head: ['Patient', 'Patient Code', 'Health Ring', 'Alert Type', 'Severity',
             'Heart Rate', 'SpO2', 'Location', 'Status', 'Raised At', 'Message'],
      row: d => [d.patientName, d.patientCode, d.ringSerial, d.alertTypeLabel,
                 d.severityLabel, d.heartRate, d.spo2,
                 d.latitude && d.longitude ? d.latitude + ', ' + d.longitude : '',
                 d.statusLabel, d.raisedAt, d.message]
    },
    hrReportTable: {
      head: ['Patient', 'Patient Code', 'Doctor', 'Report Title', 'Report Type',
             'Generated Date', 'Report File', 'Notes'],
      row: d => [d.patientName, d.patientCode, d.doctorName, d.reportTitle,
                 d.reportTypeLabel, d.generatedLabel, d.reportFileName, d.notes]
    }
  };

  const clean = text => (text || '').replace(/\s+/g, ' ').trim();

  function cellText(cell) {
    const copy = cell.cloneNode(true);
    copy.querySelectorAll('button, input, i, script, .hr-avatar, [class*="avatar"]')
      .forEach(el => el.remove());
    /* keep a space between stacked elements such as name + email */
    copy.querySelectorAll('div, span, p, small, br').forEach(el => el.after(' '));
    return clean(copy.textContent);
  }

  function tableData() {
    const table = document.querySelector('main table') || document.querySelector('table');
    if (!table) return null;
    const rows = Array.from(table.querySelectorAll('tbody tr')).filter(r =>
      !EMPTY_IDS.includes(r.id) && r.style.display !== 'none' &&
      !r.querySelector('.hr-empty-state'));

    const detail = DETAIL[table.id];
    if (detail) {
      return { head: detail.head, body: rows.map(r => detail.row(r.dataset).map(v => v || '')) };
    }

    const headers = Array.from(table.querySelectorAll('thead th'));
    const keep = headers
      .map((th, i) => ({ i, label: clean(th.textContent) }))
      .filter(c => c.label && !/^actions?$/i.test(c.label));
    return {
      head: keep.map(c => c.label),
      body: rows.map(r => keep.map(c => (r.cells[c.i] ? cellText(r.cells[c.i]) : '')))
    };
  }

  function dashboardData() {
    const body = [];
    document.querySelectorAll('.hr-stat-card').forEach(card => {
      const get = s => clean(card.querySelector(s) && card.querySelector(s).textContent);
      if (get('.hr-stat-label')) {
        body.push([get('.hr-stat-label'), get('.hr-stat-value'), get('.hr-stat-desc')]);
      }
    });
    return { head: ['Metric', 'Value', 'Note'], body };
  }

  function notify(message) {
    if (typeof window.showToast === 'function') window.showToast(message, 'error');
    else window.alert(message);
  }

  function exportPdf(isDashboard) {
    if (!window.jspdf) return notify('PDF library failed to load.');
    const data = isDashboard ? dashboardData() : tableData();
    if (!data || !data.body.length) return notify('There is nothing to export.');

    const title = isDashboard ? 'Admin Dashboard Summary'
      : clean(document.title.replace(/^.*[\u2013\u2014|-]\s*/, '')) || 'Export';
    const date = new Date().toISOString().slice(0, 10);
    const doc = new window.jspdf.jsPDF({ orientation: 'landscape', unit: 'mm', format: 'a4' });

    doc.setFontSize(14);
    doc.text(title, 10, 12);
    doc.setFontSize(9);
    doc.text('Exported on ' + date, 10, 18);
    doc.autoTable({
      head: [data.head],
      body: data.body,
      startY: 22,
      margin: { left: 10, right: 10 },
      styles: { fontSize: 8, cellPadding: 2, overflow: 'linebreak' },
      headStyles: { fillColor: [37, 99, 235] }
    });
    doc.save(title.toLowerCase().replace(/[^a-z0-9]+/g, '_') + '_' + date + '.pdf');
  }

  /* Capture phase: runs first and stops the older CSV / Excel handlers. */
  document.addEventListener('click', event => {
    const btn = event.target.closest('#hrExportBtn, #hrDashExport');
    if (!btn) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    exportPdf(btn.id === 'hrDashExport');
  }, true);
})();
