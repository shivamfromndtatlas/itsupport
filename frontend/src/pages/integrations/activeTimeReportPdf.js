import { jsPDF } from 'jspdf';
import { autoTable } from 'jspdf-autotable';

// Palette kept close to the portal's indigo primary.
const COLORS = {
  primary: [79, 70, 229],
  primaryDark: [55, 48, 163],
  primarySoft: [238, 242, 255],
  text: [15, 23, 42],
  muted: [100, 116, 139],
  border: [226, 232, 240],
  zebra: [248, 250, 252],
  white: [255, 255, 255],
};

const MARGIN = 14;

const toDate = (value) => {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
};

const formatTime = (value) => {
  const date = toDate(value);
  if (!date) return '-';
  return new Intl.DateTimeFormat('en-IN', {
    hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: true,
  }).format(date).toUpperCase();
};

const formatDateLabel = (value) => {
  // Dates arrive as YYYY-MM-DD; parse as a calendar date so the timezone cannot shift the day.
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(value || '');
  if (!match) return value || '-';
  const date = new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  return new Intl.DateTimeFormat('en-GB', {
    weekday: 'short', day: '2-digit', month: 'short', year: 'numeric',
  }).format(date);
};

const formatDuration = (value) => {
  const total = Math.max(0, Math.round(Number(value) || 0));
  const hours = Math.floor(total / 60);
  const minutes = total % 60;
  if (!hours) return `${minutes}m`;
  return `${hours}h ${String(minutes).padStart(2, '0')}m`;
};

const formatSource = (value) => {
  if (!value) return '-';
  return String(value).replace(/[_-]+/g, ' ').replace(/^./, (c) => c.toUpperCase());
};

const sortKey = (row) => `${row.date || ''}|${toDate(row.active_from)?.toISOString() || ''}`;

// Group sessions by calendar date and work out per-day figures.
const buildDailySummary = (rows) => {
  const byDate = new Map();
  rows.forEach((row) => {
    const key = row.date || '-';
    if (!byDate.has(key)) byDate.set(key, []);
    byDate.get(key).push(row);
  });

  return [...byDate.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([date, sessions]) => {
      const starts = sessions.map((s) => toDate(s.active_from)).filter(Boolean);
      const ends = sessions.map((s) => toDate(s.logged_off_at)).filter(Boolean);
      const summed = sessions.reduce((acc, s) => acc + (Number(s.active_minutes) || 0), 0);
      const reported = Number(sessions[0]?.day_active_minutes);
      return {
        date,
        sessions: sessions.length,
        firstActive: starts.length ? new Date(Math.min(...starts)) : null,
        lastOff: ends.length ? new Date(Math.max(...ends)) : null,
        minutes: Number.isFinite(reported) && reported > 0 ? reported : summed,
      };
    });
};

const sanitizeFilePart = (value) =>
  String(value || '').trim().replace(/[^A-Za-z0-9-]+/g, '_').replace(/^_+|_+$/g, '');

/**
 * Build and download the Daily Active Time report as a PDF.
 *
 * @param {object} options
 * @param {Array} options.rows        Session rows from /integrations/suremdm/active-time/
 * @param {object} options.summary    The endpoint's response body (dates, totals, selected_asset)
 * @param {object} [options.employee] The selected employee, if any
 * @param {string} [options.generatedBy] Name of the person exporting
 */
export function exportActiveTimeReportPdf({ rows, summary, employee, generatedBy }) {
  const doc = new jsPDF({ orientation: 'portrait', unit: 'mm', format: 'a4' });
  const pageWidth = doc.internal.pageSize.getWidth();
  const pageHeight = doc.internal.pageSize.getHeight();
  const contentWidth = pageWidth - MARGIN * 2;

  const sessions = [...(rows || [])].sort((a, b) => sortKey(a).localeCompare(sortKey(b)));
  const daily = buildDailySummary(sessions);
  const totalMinutes = Number(summary?.total_active_minutes)
    || daily.reduce((acc, d) => acc + d.minutes, 0);
  const activeDays = daily.filter((d) => d.minutes > 0).length;
  const avgPerDay = activeDays ? totalMinutes / activeDays : 0;
  const deviceCount = new Set(sessions.map((s) => s.serial_number || s.name).filter(Boolean)).size;
  const showDeviceColumns = deviceCount > 1 || !employee;

  const startDate = summary?.start_date;
  const endDate = summary?.end_date;
  const periodLabel = startDate && endDate
    ? `${formatDateLabel(startDate)}  to  ${formatDateLabel(endDate)}`
    : '-';
  const generatedAt = new Intl.DateTimeFormat('en-IN', {
    day: '2-digit', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: true,
  }).format(new Date());

  // ---------- Header band ----------
  doc.setFillColor(...COLORS.primary);
  doc.rect(0, 0, pageWidth, 30, 'F');
  doc.setTextColor(...COLORS.white);
  doc.setFont('helvetica', 'bold');
  doc.setFontSize(18);
  doc.text('Daily Active Time Report', MARGIN, 14);
  doc.setFont('helvetica', 'normal');
  doc.setFontSize(9.5);
  doc.text('Device activity sourced from SureMDM', MARGIN, 21);
  doc.setFontSize(8.5);
  doc.text(`Generated ${generatedAt}`, pageWidth - MARGIN, 14, { align: 'right' });
  if (generatedBy) doc.text(`By ${generatedBy}`, pageWidth - MARGIN, 21, { align: 'right' });

  // ---------- Report details ----------
  let y = 40;
  const details = [
    ['Employee', employee ? employee.full_name || '-' : 'All users'],
    ['Employee ID', employee?.employee_id || '-'],
    ['Laptop', summary?.selected_asset?.asset_id || (employee ? 'Not assigned' : '-')],
    ['Reporting period', periodLabel],
  ];
  doc.setFillColor(...COLORS.zebra);
  doc.setDrawColor(...COLORS.border);
  doc.roundedRect(MARGIN, y - 6, contentWidth, 26, 2, 2, 'FD');
  const colWidth = contentWidth / 2;
  details.forEach(([label, value], index) => {
    const x = MARGIN + 5 + (index % 2) * colWidth;
    const rowY = y + Math.floor(index / 2) * 11;
    doc.setFont('helvetica', 'normal');
    doc.setFontSize(7.5);
    doc.setTextColor(...COLORS.muted);
    doc.text(label.toUpperCase(), x, rowY);
    doc.setFont('helvetica', 'bold');
    doc.setFontSize(10.5);
    doc.setTextColor(...COLORS.text);
    doc.text(String(value), x, rowY + 5, { maxWidth: colWidth - 10 });
  });

  // ---------- KPI tiles ----------
  y += 28;
  const kpis = [
    ['Total active time', formatDuration(totalMinutes)],
    ['Active days', String(activeDays)],
    ['Average per active day', formatDuration(avgPerDay)],
    ['Sessions', String(sessions.length)],
  ];
  const gap = 4;
  const tileWidth = (contentWidth - gap * (kpis.length - 1)) / kpis.length;
  kpis.forEach(([label, value], index) => {
    const x = MARGIN + index * (tileWidth + gap);
    doc.setFillColor(...COLORS.primarySoft);
    doc.roundedRect(x, y, tileWidth, 20, 2, 2, 'F');
    doc.setFillColor(...COLORS.primary);
    doc.rect(x, y, 1.2, 20, 'F');
    doc.setFont('helvetica', 'normal');
    doc.setFontSize(7.5);
    doc.setTextColor(...COLORS.muted);
    doc.text(label.toUpperCase(), x + 4.5, y + 7);
    doc.setFont('helvetica', 'bold');
    doc.setFontSize(14);
    doc.setTextColor(...COLORS.primaryDark);
    doc.text(value, x + 4.5, y + 15.5);
  });
  y += 30;

  const sectionTitle = (title, subtitle) => {
    if (y > pageHeight - 40) {
      doc.addPage();
      y = 20;
    }
    doc.setFont('helvetica', 'bold');
    doc.setFontSize(12);
    doc.setTextColor(...COLORS.text);
    doc.text(title, MARGIN, y);
    if (subtitle) {
      doc.setFont('helvetica', 'normal');
      doc.setFontSize(8.5);
      doc.setTextColor(...COLORS.muted);
      doc.text(subtitle, pageWidth - MARGIN, y, { align: 'right' });
    }
    doc.setDrawColor(...COLORS.primary);
    doc.setLineWidth(0.6);
    doc.line(MARGIN, y + 2, MARGIN + 18, y + 2);
    y += 6;
  };

  const tableStyles = {
    theme: 'plain',
    margin: { left: MARGIN, right: MARGIN, top: 20, bottom: 18 },
    styles: {
      font: 'helvetica', fontSize: 8.5, textColor: COLORS.text, cellPadding: { top: 2.4, bottom: 2.4, left: 3, right: 3 },
      lineColor: COLORS.border, lineWidth: { bottom: 0.2 },
    },
    headStyles: {
      fillColor: COLORS.primary, textColor: COLORS.white, fontStyle: 'bold', fontSize: 8, lineWidth: 0,
    },
    alternateRowStyles: { fillColor: COLORS.zebra },
  };

  // ---------- Daily summary ----------
  sectionTitle('Daily summary', `${daily.length} day${daily.length === 1 ? '' : 's'} with activity`);
  if (!daily.length) {
    doc.setFont('helvetica', 'italic');
    doc.setFontSize(9.5);
    doc.setTextColor(...COLORS.muted);
    doc.text('No activity was recorded for this period.', MARGIN, y + 6);
    y += 14;
  } else {
    autoTable(doc, {
      ...tableStyles,
      startY: y,
      head: [['Date', 'Sessions', 'First active', 'Last logged off', 'Total active']],
      body: daily.map((d) => [
        formatDateLabel(d.date),
        String(d.sessions),
        formatTime(d.firstActive),
        formatTime(d.lastOff),
        formatDuration(d.minutes),
      ]),
      foot: [['Total', String(sessions.length), '', '', formatDuration(totalMinutes)]],
      footStyles: { fillColor: COLORS.primarySoft, textColor: COLORS.primaryDark, fontStyle: 'bold', lineWidth: 0 },
      showFoot: 'lastPage',
      columnStyles: {
        1: { halign: 'center' },
        4: { halign: 'right', fontStyle: 'bold' },
      },
      didParseCell: (data) => {
        if ((data.section === 'head' || data.section === 'foot') && data.column.index === 1) data.cell.styles.halign = 'center';
        if ((data.section === 'head' || data.section === 'foot') && data.column.index === 4) data.cell.styles.halign = 'right';
      },
    });
    y = doc.lastAutoTable.finalY + 12;
  }

  // ---------- Session log ----------
  if (sessions.length) {
    sectionTitle('Session log', 'Sessions that run past midnight are split at 12:00 AM');
    const head = ['Date', ...(showDeviceColumns ? ['Device', 'Serial no.'] : []), 'Active from', 'Logged off', 'Duration', 'Source'];
    const durationIndex = head.indexOf('Duration');
    autoTable(doc, {
      ...tableStyles,
      startY: y,
      head: [head],
      // Show the date only on the first session of each day so days read as groups.
      body: sessions.map((s, index) => [
        index > 0 && sessions[index - 1].date === s.date ? '' : formatDateLabel(s.date),
        ...(showDeviceColumns ? [s.name || '-', s.serial_number || '-'] : []),
        formatTime(s.active_from),
        formatTime(s.logged_off_at),
        formatDuration(s.active_minutes),
        formatSource(s.activity_source),
      ]),
      columnStyles: { 0: { fontStyle: 'bold' }, [durationIndex]: { halign: 'right' } },
      didParseCell: (data) => {
        if (data.section === 'head' && data.column.index === durationIndex) data.cell.styles.halign = 'right';
      },
    });
  }

  // ---------- Footer on every page ----------
  const pageCount = doc.getNumberOfPages();
  for (let page = 1; page <= pageCount; page += 1) {
    doc.setPage(page);
    doc.setDrawColor(...COLORS.border);
    doc.setLineWidth(0.2);
    doc.line(MARGIN, pageHeight - 12, pageWidth - MARGIN, pageHeight - 12);
    doc.setFont('helvetica', 'normal');
    doc.setFontSize(7.5);
    doc.setTextColor(...COLORS.muted);
    const who = employee ? `${employee.full_name || ''} (${employee.employee_id || ''})` : 'All users';
    doc.text(`Daily Active Time Report  |  ${who}  |  Confidential - internal use only`, MARGIN, pageHeight - 7);
    doc.text(`Page ${page} of ${pageCount}`, pageWidth - MARGIN, pageHeight - 7, { align: 'right' });
  }

  const namePart = sanitizeFilePart(employee ? employee.full_name || employee.employee_id : 'All_users');
  const datePart = startDate && endDate ? `${startDate}_to_${endDate}` : new Date().toISOString().slice(0, 10);
  doc.save(`Active_Time_${namePart}_${datePart}.pdf`);
}

export default exportActiveTimeReportPdf;
