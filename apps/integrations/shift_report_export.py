"""Excel (.xlsx) and PDF files for shift activity reports (see shift_reports.build_report)."""
from io import BytesIO
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import LongTable, PageBreak, Paragraph, SimpleDocTemplate, Spacer, TableStyle

XLSX_MIME_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
PDF_MIME_TYPE = 'application/pdf'

# A PDF with tens of thousands of rows helps nobody; Excel always has everything.
PDF_MAX_DAY_ROWS = 1500
PDF_MAX_ALERT_ROWS = 500

METRIC_COLUMNS = [
    ('employees', 'Employees'),
    ('shift_days', 'Shift days'),
    ('tracked_days', 'Tracked days'),
    ('completed_days', 'Shifts completed'),
    ('incomplete_days', 'Shifts incomplete'),
    ('no_device_days', 'No MDM device days'),
    ('tracked_hours', 'Shift hours tracked'),
    ('active_hours', 'Active hours'),
    ('active_pct', 'Active %'),
    ('avg_active_hours', 'Avg active hrs / day'),
    ('offline_hours', 'Offline hours'),
    ('idle_hours', 'Idle hours'),
    ('inactive_periods', 'Inactive stretches'),
    ('days_with_inactivity', 'Days with inactivity'),
    ('longest_inactive_minutes', 'Longest inactive (min)'),
    ('alerts_offline', 'Offline alerts'),
    ('alerts_idle', 'Idle alerts'),
    ('outside_active_hours', 'Active outside shift (h)'),
    ('outside_before_hours', 'Before shift (h)'),
    ('outside_after_hours', 'After shift (h)'),
    ('days_worked_outside', 'Days worked outside shift'),
    ('days_off_worked', 'Non-shift days worked'),
]

DAY_COLUMNS = [
    ('date', 'Date'),
    ('weekday', 'Day'),
    ('employee_name', 'Employee'),
    ('employee_code', 'Emp ID'),
    ('core_process', 'Core process'),
    ('shift', 'Shift'),
    ('shift_time', 'Shift time'),
    ('status_label', 'Status'),
    ('tracked_hours', 'Tracked hrs'),
    ('active_hours', 'Active hrs'),
    ('offline_hours', 'Offline hrs'),
    ('idle_hours', 'Idle hrs'),
    ('inactive_periods', 'Inactive stretches'),
    ('longest_inactive_minutes', 'Longest inactive (min)'),
    ('outside_active_hours', 'Active outside shift (h)'),
    ('outside_inactive_hours', 'Inactive outside shift (h)'),
    ('worked_outside', 'Worked outside shift'),
    ('outside_note', 'Outside shift'),
    ('devices', 'Devices'),
]

ALERT_COLUMNS = [
    ('date', 'Shift date'),
    ('employee_name', 'Employee'),
    ('employee_code', 'Emp ID'),
    ('core_process', 'Core process'),
    ('shift', 'Shift'),
    ('reason', 'Reason'),
    ('inactive_since', 'Inactive since (IST)'),
    ('resolved_at', 'Ended (IST)'),
    ('minutes', 'Minutes'),
    ('resolution', 'How it ended'),
]


def summary_columns(report):
    """(key, header) columns of the grouped summary table."""
    if report['group_by'] == 'employee':
        lead = [('label', 'Employee'), ('employee_code', 'Emp ID'), ('core_process', 'Core process'), ('shift', 'Shift')]
        metrics = [c for c in METRIC_COLUMNS if c[0] != 'employees']
    else:
        lead = [('label', report['group_label'])]
        metrics = METRIC_COLUMNS
    return lead + metrics


def report_title(report):
    return f"Shift activity by {report['group_label'].lower()} — {report['period']['label']}"


def filter_lines(report, filters):
    lines = [f"Period: {report['period']['label']} ({report['period']['start']} to {report['period']['end']}, IST shift dates)"]
    for label, values in filters:
        if values:
            lines.append(f'{label}: {", ".join(values)}')
    lines.append(f"Generated: {report['generated_at'][:16].replace('T', ' ')} IST")
    lines.append(
        f"Inactive = device offline, or online with no keyboard/mouse input, for {report['threshold_minutes']}+ minutes "
        'in the shift. Idle hours are only measured on laptops running the idle reporter.'
    )
    lines.append(
        f"Shift completed = at least {report.get('required_active_hours', 8):g} active hours in the shift; "
        'anything less is Shift incomplete.'
    )
    lines.append(
        'Outside shift = the rest of each day\'s 24 hours (the shift plus half the gap to the next and previous '
        'shift), or the whole day on a non-shift day. Without the idle reporter, "active" outside shift means '
        f"the device was online. \"Worked outside shift\" = active for {report.get('outside_work_minutes', 30)}+ minutes."
    )
    if report['first_recorded_date'] and report['first_recorded_date'] > report['period']['start']:
        lines.append(f"Note: activity is recorded from {report['first_recorded_date']}; earlier days have no data.")
    return lines


def _value(row, key):
    value = row.get(key)
    return '' if value is None else value


# --- Excel --------------------------------------------------------------------

HEADER_FILL = PatternFill('solid', fgColor='4F46E5')
HEADER_FONT = Font(bold=True, color='FFFFFF')
TOTAL_FONT = Font(bold=True)
TOTAL_FILL = PatternFill('solid', fgColor='EEF2FF')
THIN = Side(style='thin', color='D1D5DB')


def _write_table(sheet, start_row, columns, rows, total_row=None):
    for col, (_, header) in enumerate(columns, start=1):
        cell = sheet.cell(row=start_row, column=col, value=header)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(wrap_text=True, vertical='center')
    sheet.row_dimensions[start_row].height = 32
    row_number = start_row
    for row in rows:
        row_number += 1
        for col, (key, _) in enumerate(columns, start=1):
            sheet.cell(row=row_number, column=col, value=_value(row, key)).border = Border(bottom=THIN)
    if total_row is not None:
        row_number += 1
        for col, (key, _) in enumerate(columns, start=1):
            cell = sheet.cell(row=row_number, column=col, value=_value(total_row, key))
            cell.font = TOTAL_FONT
            cell.fill = TOTAL_FILL
    last_data_row = row_number - (1 if total_row is not None else 0)
    if rows:
        sheet.auto_filter.ref = f'A{start_row}:{get_column_letter(len(columns))}{last_data_row}'
    sheet.freeze_panes = sheet.cell(row=start_row + 1, column=2)
    for col, (key, header) in enumerate(columns, start=1):
        longest = max([len(str(header)) * 0.7] + [len(str(_value(r, key))) for r in rows[:500]])
        sheet.column_dimensions[get_column_letter(col)].width = max(9, min(40, longest + 2))


def to_xlsx(report, filters=()):
    workbook = Workbook()
    summary = workbook.active
    summary.title = 'Summary'
    summary.cell(row=1, column=1, value=report_title(report)).font = Font(bold=True, size=14)
    lines = filter_lines(report, filters)
    for index, line in enumerate(lines, start=2):
        summary.cell(row=index, column=1, value=line).font = Font(color='6B7280')
    columns = summary_columns(report)
    total = {**report['totals'], 'label': 'Total'}
    _write_table(summary, len(lines) + 3, columns, report['groups'], total_row=total)

    details = workbook.create_sheet('Daily detail')
    _write_table(details, 1, DAY_COLUMNS, report['days'])

    alerts = workbook.create_sheet('Alerts')
    _write_table(alerts, 1, ALERT_COLUMNS, report['alerts'])

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


# --- PDF ------------------------------------------------------------------------

def _pdf_table(columns, rows, total_row=None, font_size=7):
    styles = getSampleStyleSheet()
    cell_style = styles['BodyText'].clone('cell', fontSize=font_size, leading=font_size + 2)
    head_style = cell_style.clone('head', textColor=colors.white, fontName='Helvetica-Bold')
    data = [[Paragraph(escape(header), head_style) for _, header in columns]]
    for row in rows:
        data.append([Paragraph(escape(str(_value(row, key))), cell_style) for key, _ in columns])
    if total_row is not None:
        bold = cell_style.clone('bold', fontName='Helvetica-Bold')
        data.append([Paragraph(escape(str(_value(total_row, key))), bold) for key, _ in columns])
    table = LongTable(data, repeatRows=1)
    style = [
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#4F46E5')),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LINEBELOW', (0, 0), (-1, -1), 0.25, colors.HexColor('#D1D5DB')),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#F9FAFB')]),
        ('LEFTPADDING', (0, 0), (-1, -1), 3),
        ('RIGHTPADDING', (0, 0), (-1, -1), 3),
    ]
    if total_row is not None:
        style.append(('BACKGROUND', (0, -1), (-1, -1), colors.HexColor('#EEF2FF')))
    table.setStyle(TableStyle(style))
    return table


def _page_number(canvas, doc):
    canvas.saveState()
    canvas.setFont('Helvetica', 7)
    canvas.setFillColor(colors.grey)
    canvas.drawRightString(doc.pagesize[0] - 10 * mm, 7 * mm, f'Page {doc.page}')
    canvas.restoreState()


def to_pdf(report, filters=()):
    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=landscape(A4), leftMargin=10 * mm, rightMargin=10 * mm,
        topMargin=10 * mm, bottomMargin=12 * mm, title=report_title(report),
    )
    styles = getSampleStyleSheet()
    note = styles['BodyText'].clone('note', fontSize=8, leading=10, textColor=colors.HexColor('#6B7280'))
    story = [Paragraph(escape(report_title(report)), styles['Title'])]
    story += [Paragraph(escape(line), note) for line in filter_lines(report, filters)]
    story.append(Spacer(1, 4 * mm))

    story.append(Paragraph('Summary', styles['Heading2']))
    if report['groups']:
        story.append(_pdf_table(summary_columns(report), report['groups'], {**report['totals'], 'label': 'Total'}, font_size=6.5))
    else:
        story.append(Paragraph('No recorded shift days match these filters.', note))

    days = report['days']
    if days:
        story += [PageBreak(), Paragraph('Daily detail', styles['Heading2'])]
        if len(days) > PDF_MAX_DAY_ROWS:
            story.append(Paragraph(
                f'{len(days)} employee days: too many for a PDF. Download the Excel report for the daily detail.', note,
            ))
        else:
            pdf_days = [c for c in DAY_COLUMNS if c[0] not in ('devices', 'outside_inactive_hours', 'outside_note', 'shift_time')]
            story.append(_pdf_table(pdf_days, days, font_size=6))

    alerts = report['alerts']
    if alerts:
        story += [Spacer(1, 6 * mm), Paragraph('Inactivity alerts', styles['Heading2'])]
        if len(alerts) > PDF_MAX_ALERT_ROWS:
            story.append(Paragraph(f'{len(alerts)} alerts: download the Excel report for the full list.', note))
        else:
            story.append(_pdf_table(ALERT_COLUMNS, alerts, font_size=6.5))

    doc.build(story, onFirstPage=_page_number, onLaterPages=_page_number)
    return buffer.getvalue()
