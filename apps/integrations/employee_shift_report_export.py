"""PDF and Excel files for per-employee shift activity reports.

One file per employee (employee_shift_report.build_employee_reports); several
employees are downloaded together as a ZIP of separate files. Written for
non-technical readers: an information block, headline figures, plain-language
summary, charts, then the day-by-day detail and a "how to read" glossary.
"""
import re
import zipfile
from io import BytesIO
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.chart import BarChart, PieChart, Reference
from openpyxl.chart.label import DataLabelList
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.charts.legends import Legend
from reportlab.graphics.charts.piecharts import Pie
from reportlab.graphics.shapes import Drawing, Line, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    CondPageBreak,
    KeepTogether,
    LongTable,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from .employee_shift_report import chart_buckets
from .shift_reports import hours_minutes

XLSX_MIME_TYPE = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
PDF_MIME_TYPE = 'application/pdf'
ZIP_MIME_TYPE = 'application/zip'

GREEN = colors.HexColor('#16A34A')
GREEN_LIGHT = colors.HexColor('#DCFCE7')
RED = colors.HexColor('#DC2626')
RED_LIGHT = colors.HexColor('#FEE2E2')
AMBER = colors.HexColor('#D97706')
BLUE = colors.HexColor('#2563EB')
INDIGO = colors.HexColor('#4F46E5')
GREY = colors.HexColor('#6B7280')
GREY_LIGHT = colors.HexColor('#F3F4F6')
BORDER = colors.HexColor('#E5E7EB')

STATUS_COLORS = {
    'completed': (GREEN, GREEN_LIGHT),
    'incomplete': (RED, RED_LIGHT),
    'day_off': (GREY, GREY_LIGHT),
    'no_device': (AMBER, colors.HexColor('#FEF3C7')),
    'no_data': (GREY, colors.white),
}


def glossary(report):
    required = f"{report['required_active_hours']:g}"
    threshold = report['threshold_minutes']
    idle = report['totals']['idle_tracking']
    return [
        ('Active time', 'Time in the shift when the employee\'s laptop was switched on and connected'
         + (' and the keyboard or mouse was being used.' if idle else '. (Keyboard and mouse use is not measured on this laptop yet.)')),
        ('Inactive time', 'Time in the shift when the laptop was asleep, shut down or disconnected'
         + (', or on but not used.' if idle else '.')),
        ('Shift Completed', f'The shift had at least {required} hours of active time.'),
        ('Shift Incomplete', f'The shift had less than {required} hours of active time.'),
        ('Inactive break', f'An inactive stretch of {threshold} minutes or more during the shift, with its start and end time (IST).'),
        ('Outside shift', 'Activity before or after the shift hours (the rest of that day), or on a day that is not a shift day.'),
        ('Not a shift day', 'A day the employee is not scheduled to work (for example a weekend). Activity on it is shown as outside shift.'),
        ('No MDM device', 'No laptop managed by the company\'s device management (SureMDM) was assigned, so nothing could be measured.'),
        ('No data', 'Nothing was recorded for this day (for example before tracking began).'),
    ]


def file_stem(report):
    name = re.sub(r'[^A-Za-z0-9]+', '-', report['employee']['full_name']).strip('-') or 'employee'
    code = re.sub(r'[^A-Za-z0-9]+', '', report['employee']['employee_id'] or '')
    period = report['period']['start'] if report['period']['single_day'] else f"{report['period']['start']}-to-{report['period']['end']}"
    return f"shift-report-{name}{'-' + code if code else ''}-{period}"


# --- PDF ----------------------------------------------------------------------

def _styles():
    base = getSampleStyleSheet()
    return {
        'title': ParagraphStyle('t', parent=base['Title'], fontSize=18, leading=22, alignment=0, spaceAfter=2, textColor=colors.HexColor('#111827')),
        'subtitle': ParagraphStyle('s', parent=base['BodyText'], fontSize=9.5, textColor=GREY, spaceAfter=8),
        'h2': ParagraphStyle('h2', parent=base['Heading2'], fontSize=12.5, leading=16, spaceBefore=10, spaceAfter=5, textColor=INDIGO),
        'body': ParagraphStyle('b', parent=base['BodyText'], fontSize=9.5, leading=13.5),
        'small': ParagraphStyle('sm', parent=base['BodyText'], fontSize=8, leading=10.5, textColor=GREY),
        'cell': ParagraphStyle('c', parent=base['BodyText'], fontSize=7.5, leading=9.5),
        'cell_b': ParagraphStyle('cb', parent=base['BodyText'], fontSize=7.5, leading=9.5, fontName='Helvetica-Bold'),
        'head': ParagraphStyle('h', parent=base['BodyText'], fontSize=7.5, leading=9.5, fontName='Helvetica-Bold', textColor=colors.white),
        'label': ParagraphStyle('l', parent=base['BodyText'], fontSize=9, leading=12, textColor=GREY),
        'value': ParagraphStyle('v', parent=base['BodyText'], fontSize=10, leading=13, fontName='Helvetica-Bold'),
        'kpi_value': ParagraphStyle('kv', parent=base['BodyText'], fontSize=15, leading=18, fontName='Helvetica-Bold', alignment=1),
        'kpi_label': ParagraphStyle('kl', parent=base['BodyText'], fontSize=7.5, leading=9.5, alignment=1, textColor=GREY),
    }


def _p(text, style):
    """A paragraph; line breaks in the text are kept."""
    return Paragraph(escape(str(text)).replace('\n', '<br/>'), style)


def _info_table(report, st):
    e, period = report['employee'], report['period']
    rows = [
        ('Employee full name', e['full_name']),
        ('Alias name', e['alias_name']),
        ('Employee ID', e['employee_id']),
        ('Core process', e['core_process']),
        ('Shift', e['shift']),
        ('Report duration', period['duration'] + ('' if period['single_day'] else f"  ({period['label']})")),
    ]
    table = Table([[_p(k, st['label']), _p(v, st['value'])] for k, v in rows], colWidths=[42 * mm, None])
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), GREY_LIGHT),
        ('BOX', (0, 0), (-1, -1), 0.5, BORDER),
        ('LINEBELOW', (0, 0), (-1, -2), 0.25, BORDER),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('LEFTPADDING', (0, 0), (-1, -1), 7),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
    ]))
    return table


def _kpi_tiles(report, st):
    t = report['totals']
    tiles = [
        (str(t['shift_days']), 'Shift days', colors.HexColor('#111827')),
        (str(t['completed']), 'Shifts completed', GREEN),
        (str(t['incomplete']), 'Shifts incomplete', RED),
        (f"{t['active_pct']}%", 'Of shift time active', GREEN if t['active_pct'] >= 85 else (AMBER if t['active_pct'] >= 70 else RED)),
        (hours_minutes(t['active_minutes']), 'Total active time', GREEN),
        (hours_minutes(t['inactive_minutes']), 'Total inactive time', RED),
        (hours_minutes(t['avg_active_minutes']), 'Average active per shift', colors.HexColor('#111827')),
        (hours_minutes(t['outside_active_minutes']), 'Active outside shift hours', BLUE),
    ]
    cells = []
    for value, label, color in tiles:
        value_style = ParagraphStyle('kv2', parent=st['kpi_value'], textColor=color)
        cells.append([Paragraph(escape(value), value_style), _p(label, st['kpi_label'])])
    data = [cells[:4], cells[4:]]
    table = Table(data, colWidths=[45.5 * mm] * 4)
    table.setStyle(TableStyle([
        ('BOX', (0, 0), (-1, -1), 0.5, BORDER),
        ('INNERGRID', (0, 0), (-1, -1), 0.5, BORDER),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    return table


def _nice_max(value, minimum):
    top = max(value, minimum)
    step = 2 if top <= 12 else (4 if top <= 30 else (10 if top <= 120 else 50))
    return (int(top // step) + 1) * step, step


def _bar_chart(report, width=182 * mm, height=72 * mm):
    """Stacked active/inactive bars per day (or week/month), with the required-hours line."""
    unit, buckets = chart_buckets(report['days'])
    drawing = Drawing(width, height)
    chart = VerticalBarChart()
    chart.x, chart.y = 30, 38
    chart.width, chart.height = width - 45, height - 62
    chart.data = [
        [round(b['active_hours'], 2) for b in buckets],
        [round(b['inactive_hours'], 2) for b in buckets],
    ]
    chart.categoryAxis.categoryNames = [b['label'] for b in buckets]
    chart.categoryAxis.style = 'stacked'
    chart.categoryAxis.labels.fontSize = 6
    chart.categoryAxis.labels.angle = 90 if len(buckets) > 14 else 0
    chart.categoryAxis.labels.boxAnchor = 'e' if len(buckets) > 14 else 'n'
    chart.categoryAxis.labels.dy = -2
    totals = [a + b for a, b in zip(*chart.data)] or [0]
    per_unit_required = report['required_active_hours'] if unit == 'day' else None
    top, step = _nice_max(max(totals), (per_unit_required or 0) + 1)
    chart.valueAxis.valueMin, chart.valueAxis.valueMax, chart.valueAxis.valueStep = 0, top, step
    chart.valueAxis.labels.fontSize = 7
    chart.valueAxis.visibleGrid = True
    chart.valueAxis.gridStrokeColor = BORDER
    chart.bars[0].fillColor = GREEN
    chart.bars[1].fillColor = RED
    chart.bars.strokeColor = None
    chart.barSpacing = 1
    drawing.add(chart)
    if per_unit_required:
        y = chart.y + chart.height * per_unit_required / top
        drawing.add(Line(chart.x, y, chart.x + chart.width, y, strokeColor=colors.HexColor('#111827'), strokeDashArray=[3, 2], strokeWidth=0.8))
        drawing.add(String(chart.x + chart.width - 2, y + 2, f"{per_unit_required:g} h needed to complete a shift", fontSize=6.5, textAnchor='end', fillColor=colors.HexColor('#111827')))
    drawing.add(String(0, height - 10, 'Hours', fontSize=7, fillColor=GREY))
    legend = Legend()
    legend.x, legend.y = chart.x, height - 4
    legend.alignment = 'right'
    legend.columnMaximum = 1
    legend.fontSize = 7.5
    legend.colorNamePairs = [(GREEN, 'Active hours'), (RED, 'Inactive hours (in shift)')]
    legend.dxTextSpace = 4
    legend.deltax = 110
    drawing.add(legend)
    return unit, drawing


def _pie(slices, width=85 * mm, height=58 * mm):
    """Donut with a legend: slices = [(label, value, color)]."""
    slices = [s for s in slices if s[1] > 0]
    drawing = Drawing(width, height)
    if not slices:
        drawing.add(String(width / 2, height / 2, 'No data', textAnchor='middle', fontSize=9, fillColor=GREY))
        return drawing
    total = sum(s[1] for s in slices)
    pie = Pie()
    pie.x, pie.y, pie.width, pie.height = 4, 6, height - 14, height - 14
    pie.data = [s[1] for s in slices]
    pie.labels = None
    pie.innerRadiusFraction = 0.55
    pie.slices.strokeColor = colors.white
    pie.slices.strokeWidth = 1
    for i, s in enumerate(slices):
        pie.slices[i].fillColor = s[2]
    drawing.add(pie)
    legend = Legend()
    legend.x, legend.y = height + 2, height - 12
    legend.fontSize = 7.5
    legend.alignment = 'right'
    legend.columnMaximum = 6
    legend.dy = 9
    legend.colorNamePairs = [(s[2], f'{s[0]}: {round(s[1] / total * 100)}%') for s in slices]
    drawing.add(legend)
    return drawing


def _weekday_chart(report, width=95 * mm, height=58 * mm):
    rows = report['totals']['by_weekday']
    drawing = Drawing(width, height)
    if not rows:
        return drawing
    chart = VerticalBarChart()
    chart.x, chart.y, chart.width, chart.height = 24, 18, width - 32, height - 30
    chart.data = [[round(r['avg_active_minutes'] / 60, 2) for r in rows]]
    chart.categoryAxis.categoryNames = [r['weekday'][:3] for r in rows]
    chart.categoryAxis.labels.fontSize = 7
    top, step = _nice_max(max(chart.data[0] + [0]), report['required_active_hours'] + 1)
    chart.valueAxis.valueMin, chart.valueAxis.valueMax, chart.valueAxis.valueStep = 0, top, step
    chart.valueAxis.labels.fontSize = 7
    chart.valueAxis.visibleGrid = True
    chart.valueAxis.gridStrokeColor = BORDER
    chart.bars[0].fillColor = INDIGO
    chart.bars.strokeColor = None
    chart.barLabelFormat = '%.1f'
    chart.barLabels.fontSize = 6.5
    chart.barLabels.nudge = 6
    drawing.add(chart)
    y = chart.y + chart.height * report['required_active_hours'] / top
    drawing.add(Line(chart.x, y, chart.x + chart.width, y, strokeColor=colors.HexColor('#111827'), strokeDashArray=[3, 2], strokeWidth=0.8))
    drawing.add(String(0, height - 8, 'Average active hours', fontSize=7, fillColor=GREY))
    return drawing


def _outside_chart(report, width=182 * mm, height=50 * mm):
    unit, buckets = chart_buckets(report['days'])
    drawing = Drawing(width, height)
    chart = VerticalBarChart()
    chart.x, chart.y, chart.width, chart.height = 30, 30, width - 45, height - 42
    chart.data = [[round(b['outside_hours'], 2) for b in buckets]]
    chart.categoryAxis.categoryNames = [b['label'] for b in buckets]
    chart.categoryAxis.labels.fontSize = 6
    chart.categoryAxis.labels.angle = 90 if len(buckets) > 14 else 0
    chart.categoryAxis.labels.boxAnchor = 'e' if len(buckets) > 14 else 'n'
    top, step = _nice_max(max(chart.data[0] + [0]), 2)
    chart.valueAxis.valueMin, chart.valueAxis.valueMax, chart.valueAxis.valueStep = 0, top, step
    chart.valueAxis.labels.fontSize = 7
    chart.valueAxis.visibleGrid = True
    chart.valueAxis.gridStrokeColor = BORDER
    chart.bars[0].fillColor = BLUE
    chart.bars.strokeColor = None
    drawing.add(chart)
    drawing.add(String(0, height - 8, 'Hours outside shift', fontSize=7, fillColor=GREY))
    return drawing


def _day_table(report, st):
    head = ['Date', 'Day', 'Status', 'Shift time', 'Active', 'Inactive', 'Active %', 'Inactive break-up (IST)', 'Outside shift', 'Alerts']
    data = [[_p(h, st['head']) for h in head]]
    style = [
        ('BACKGROUND', (0, 0), (-1, 0), INDIGO),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LINEBELOW', (0, 0), (-1, -1), 0.25, BORDER),
        ('LEFTPADDING', (0, 0), (-1, -1), 3),
        ('RIGHTPADDING', (0, 0), (-1, -1), 3),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]
    for i, row in enumerate(report['days'], start=1):
        measured = row['status'] in ('completed', 'incomplete')
        text_color, fill = STATUS_COLORS.get(row['status'], (GREY, colors.white))
        status_style = ParagraphStyle('st', parent=st['cell_b'], textColor=text_color)
        data.append([
            _p(row['date_text'], st['cell']),
            _p(row['weekday'], st['cell']),
            Paragraph(escape(row['status_label']), status_style),
            _p(hours_minutes(row['shift_minutes']) if measured else '—', st['cell']),
            Paragraph(escape(hours_minutes(row['active_minutes']) if measured else '—'), ParagraphStyle('a', parent=st['cell_b'], textColor=GREEN)),
            Paragraph(escape(hours_minutes(row['inactive_minutes']) if measured else '—'), ParagraphStyle('i', parent=st['cell_b'], textColor=RED)),
            _p(f"{row['active_pct']}%" if row['active_pct'] is not None else '—', st['cell']),
            _p(row['stretch_text'] or ('None' if measured else ''), st['cell']),
            _p(row['outside_text'], st['cell']),
            _p(row['alerts'] or '', st['cell']),
        ])
        style.append(('BACKGROUND', (2, i), (2, i), fill))
    table = LongTable(
        data, repeatRows=1,
        colWidths=[16 * mm, 8 * mm, 19 * mm, 12 * mm, 12 * mm, 12 * mm, 10 * mm, 47 * mm, 37 * mm, 9 * mm],
    )
    table.setStyle(TableStyle(style))
    return table


def _simple_table(head, rows, st, widths):
    data = [[_p(h, st['head']) for h in head]] + [[_p(c, st['cell']) for c in row] for row in rows]
    table = LongTable(data, repeatRows=1, colWidths=widths)
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), INDIGO),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LINEBELOW', (0, 0), (-1, -1), 0.25, BORDER),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, GREY_LIGHT]),
    ]))
    return table


def _section(title, flowables, st):
    return KeepTogether([Paragraph(escape(title), st['h2'])] + flowables)


def to_pdf(report):
    buffer = BytesIO()
    e = report['employee']
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm, topMargin=16 * mm, bottomMargin=14 * mm,
        title=f"Shift activity report — {e['full_name']}", author='IT Support Portal',
    )
    st = _styles()

    def decorate(canvas, doc_):
        canvas.saveState()
        canvas.setFillColor(INDIGO)
        canvas.rect(0, A4[1] - 7 * mm, A4[0], 7 * mm, stroke=0, fill=1)
        canvas.setFillColor(colors.white)
        canvas.setFont('Helvetica-Bold', 8)
        canvas.drawString(14 * mm, A4[1] - 4.7 * mm, 'Shift Activity Report')
        canvas.setFont('Helvetica', 8)
        canvas.drawRightString(A4[0] - 14 * mm, A4[1] - 4.7 * mm, f"{e['full_name']} · {report['period']['duration']}")
        canvas.setFillColor(GREY)
        canvas.setFont('Helvetica', 7)
        canvas.drawString(14 * mm, 8 * mm, f"Generated {report['generated_at']} · times in IST")
        canvas.drawRightString(A4[0] - 14 * mm, 8 * mm, f'Page {doc_.page}')
        canvas.restoreState()

    t = report['totals']
    story = [
        _p(f"Shift activity report: {e['full_name']}", st['title']),
        _p(f"Report duration: {report['period']['duration']}", st['subtitle']),
        _info_table(report, st),
        Spacer(1, 5 * mm),
        _section('At a glance', [_kpi_tiles(report, st)], st),
        _section('Summary', [Paragraph('• ' + escape(line), st['body']) for line in report['summary']], st),
    ]

    if t['tracked_days'] or t['outside_active_minutes']:
        unit, bars = _bar_chart(report)
        unit_text = {'day': 'each day', 'week': 'each week', 'month': 'each month'}[unit]
        story.append(_section(
            f'Active and inactive hours, {unit_text}',
            [_p('Green is time the laptop was in use during the shift, red is shift time it was not. '
                + (f"The dashed line is the {report['required_active_hours']:g} active hours needed to complete a shift."
                   if unit == 'day' else ''), st['small']), bars],
            st,
        ))
        split = [('Active', t['active_minutes'], GREEN)]
        if t['idle_tracking']:
            split += [('Idle (on, not used)', t['idle_minutes'], AMBER), ('Offline', t['offline_minutes'], RED)]
        else:
            split += [('Inactive (offline)', t['inactive_minutes'], RED)]
        result = [('Completed', t['completed'], GREEN), ('Incomplete', t['incomplete'], RED), ('No device', t['no_device_days'], AMBER)]
        pies = Table(
            [[_p('How shift time was spent', st['cell_b']), _p('Shift results', st['cell_b'])],
             [_pie(split), _pie(result)]],
            colWidths=[91 * mm, 91 * mm],
        )
        pies.setStyle(TableStyle([('VALIGN', (0, 0), (-1, -1), 'TOP'), ('LEFTPADDING', (0, 0), (-1, -1), 0)]))
        story.append(CondPageBreak(75 * mm))
        story.append(_section('Shift time and results', [pies], st))
        if len(t['by_weekday']) > 1:
            story.append(_section(
                'Average active hours by day of the week',
                [_p('Shows whether some weekdays are usually more or less active. The dashed line is the '
                    f"{report['required_active_hours']:g}-hour target.", st['small']), _weekday_chart(report, width=182 * mm)],
                st,
            ))
        if t['outside_active_minutes']:
            word = 'in use' if t['idle_tracking'] else 'switched on and connected'
            story.append(_section(
                'Activity outside shift hours',
                [_p(f"Time the laptop was {word} before or after the shift, or on non-shift days: "
                    f"{hours_minutes(t['outside_before_minutes'])} before shifts, {hours_minutes(t['outside_after_minutes'])} after shifts, "
                    f"{t['days_worked_outside']} day(s) with 30+ minutes.", st['small']), _outside_chart(report)],
                st,
            ))

    story += [PageBreak(), Paragraph('Day-by-day detail', st['h2']),
              _p('Every date in the report duration. Times are IST; "Inactive break-up" lists each inactive stretch of '
                 f"{report['threshold_minutes']}+ minutes in the shift.", st['small']), Spacer(1, 2 * mm),
              _day_table(report, st)]

    if report['alerts']:
        story += [Spacer(1, 4 * mm), Paragraph('Inactivity alerts', st['h2']),
                  _simple_table(['Shift date', 'Reason', 'From', 'To', 'Minutes', 'How it ended'],
                                [[a['date'], a['reason'], a['from'], a['to'], a['minutes'], a['ended_by']] for a in report['alerts']],
                                st, [25 * mm, 45 * mm, 20 * mm, 20 * mm, 18 * mm, 54 * mm])]

    story += [CondPageBreak(70 * mm), Paragraph('How to read this report', st['h2']),
              _simple_table(['Term', 'Meaning'], glossary(report), st, [38 * mm, 144 * mm])]

    doc.build(story, onFirstPage=decorate, onLaterPages=decorate)
    return buffer.getvalue()


# --- Excel --------------------------------------------------------------------

X_HEAD_FILL = PatternFill('solid', fgColor='4F46E5')
X_HEAD_FONT = Font(bold=True, color='FFFFFF')
X_LABEL_FONT = Font(color='6B7280')
X_THIN = Border(bottom=Side(style='thin', color='E5E7EB'))
X_STATUS = {
    'completed': ('166534', 'DCFCE7'),
    'incomplete': ('991B1B', 'FEE2E2'),
    'day_off': ('374151', 'F3F4F6'),
    'no_device': ('92400E', 'FEF3C7'),
    'no_data': ('6B7280', 'FFFFFF'),
}


def _x_header(sheet, row, headers):
    for col, header in enumerate(headers, start=1):
        cell = sheet.cell(row=row, column=col, value=header)
        cell.fill, cell.font = X_HEAD_FILL, X_HEAD_FONT
        cell.alignment = Alignment(wrap_text=True, vertical='center')
    sheet.row_dimensions[row].height = 30


def to_xlsx(report):
    e, t = report['employee'], report['totals']
    wb = Workbook()

    # Day-wise data first: the charts on the Summary sheet read from it.
    days = wb.active
    days.title = 'Day-wise'
    headers = [
        'Date', 'Day', 'Status', 'Shift', 'Shift hours', 'Active hours', 'Inactive hours', 'Active (h m)', 'Inactive (h m)',
        'Active %', 'Inactive break-up (IST)', 'Outside shift: active hours', 'Outside shift', 'Worked outside shift', 'Alerts', 'Devices',
    ]
    _x_header(days, 1, headers)
    for r, row in enumerate(report['days'], start=2):
        measured = row['status'] in ('completed', 'incomplete')
        values = [
            row['date_text'], row['weekday'], row['status_label'], row['shift'],
            round(row['shift_minutes'] / 60, 2) if measured else None,
            round(row['active_minutes'] / 60, 2) if measured else None,
            round(row['inactive_minutes'] / 60, 2) if measured else None,
            hours_minutes(row['active_minutes']) if measured else '',
            hours_minutes(row['inactive_minutes']) if measured else '',
            (row['active_pct'] / 100) if row['active_pct'] is not None else None,
            row['stretch_text'], round(row['outside_active_minutes'] / 60, 2), row['outside_text'],
            'Yes' if row['worked_outside'] else '', row['alerts'] or None, row['devices'],
        ]
        for c, value in enumerate(values, start=1):
            cell = days.cell(row=r, column=c, value=value)
            cell.border = X_THIN
            cell.alignment = Alignment(vertical='top', wrap_text=c in (11, 13))
        days.cell(row=r, column=10).number_format = '0%'
        lines = max(row['stretch_text'].count('\n'), row['outside_text'].count('\n')) + 1
        if lines > 1:
            days.row_dimensions[r].height = 15 * lines
        font_color, fill = X_STATUS.get(row['status'], ('000000', 'FFFFFF'))
        status_cell = days.cell(row=r, column=3)
        status_cell.font = Font(bold=True, color=font_color)
        status_cell.fill = PatternFill('solid', fgColor=fill)
        days.cell(row=r, column=6).font = Font(color='166534')
        days.cell(row=r, column=7).font = Font(color='991B1B')
    for col, width in zip(range(1, 17), [12, 6, 17, 24, 9, 9, 9, 11, 11, 8, 40, 11, 46, 10, 7, 22]):
        days.column_dimensions[get_column_letter(col)].width = width
    days.freeze_panes = 'C2'
    last = len(report['days']) + 1
    if last > 1:
        days.auto_filter.ref = f'A1:P{last}'

    summary = wb.create_sheet('Summary', 0)
    summary.column_dimensions['A'].width = 30
    summary.column_dimensions['B'].width = 48
    summary['A1'] = f"Shift activity report: {e['full_name']}"
    summary['A1'].font = Font(bold=True, size=16)
    summary['A2'] = f"Generated {report['generated_at']}"
    summary['A2'].font = X_LABEL_FONT
    info = [
        ('Employee full name', e['full_name']),
        ('Alias name', e['alias_name']),
        ('Employee ID', e['employee_id']),
        ('Core process', e['core_process']),
        ('Shift', e['shift']),
        ('Report duration', report['period']['duration']),
    ]
    row = 4
    for label, value in info:
        summary.cell(row=row, column=1, value=label).font = X_LABEL_FONT
        summary.cell(row=row, column=2, value=value).font = Font(bold=True)
        row += 1

    row += 1
    summary.cell(row=row, column=1, value='At a glance').font = Font(bold=True, size=13, color='4F46E5')
    row += 1
    kpis = [
        ('Shift days', t['shift_days'], None),
        ('Shifts completed', t['completed'], '166534'),
        ('Shifts incomplete', t['incomplete'], '991B1B'),
        ('Share of shift time active', f"{t['active_pct']}%", None),
        ('Total active time', hours_minutes(t['active_minutes']), '166534'),
        ('Total inactive time', hours_minutes(t['inactive_minutes']), '991B1B'),
        ('Average active per shift', hours_minutes(t['avg_active_minutes']), None),
        ('Inactive breaks (30+ min)', t['stretch_count'], None),
        ('Longest inactive break', hours_minutes(t['longest_stretch_minutes']), None),
        ('Active outside shift hours', hours_minutes(t['outside_active_minutes']), '1D4ED8'),
        ('Days worked outside shift', t['days_worked_outside'], None),
        ('Inactivity alerts', t['alerts'], None),
    ]
    for label, value, color in kpis:
        summary.cell(row=row, column=1, value=label).font = X_LABEL_FONT
        summary.cell(row=row, column=2, value=value).font = Font(bold=True, color=color or '111827')
        summary.cell(row=row, column=2).alignment = Alignment(horizontal='left')
        row += 1

    row += 1
    summary.cell(row=row, column=1, value='Summary').font = Font(bold=True, size=13, color='4F46E5')
    row += 1
    for line in report['summary']:
        summary.cell(row=row, column=1, value=f'• {line}').alignment = Alignment(wrap_text=True, vertical='top')
        summary.merge_cells(start_row=row, start_column=1, end_row=row, end_column=2)
        summary.row_dimensions[row].height = 30
        row += 1

    # Chart data for the pie (kept beside the summary, labelled).
    pie_row = row + 1
    summary.cell(row=pie_row, column=1, value='Shift time').font = Font(bold=True)
    summary.cell(row=pie_row, column=2, value='Hours').font = Font(bold=True)
    split = [('Active', t['active_minutes'])]
    if t['idle_tracking']:
        split += [('Idle (on, not used)', t['idle_minutes']), ('Offline', t['offline_minutes'])]
    else:
        split += [('Inactive (offline)', t['inactive_minutes'])]
    for i, (label, minutes) in enumerate(split, start=1):
        summary.cell(row=pie_row + i, column=1, value=label)
        summary.cell(row=pie_row + i, column=2, value=round(minutes / 60, 2))

    if last > 1 and t['tracked_days']:
        bar = BarChart()
        bar.type, bar.grouping, bar.overlap = 'col', 'stacked', 100
        bar.title = 'Active and inactive hours per day'
        bar.y_axis.title = 'Hours'
        bar.height, bar.width = 9, 26
        bar.add_data(Reference(days, min_col=6, max_col=7, min_row=1, max_row=last), titles_from_data=True)
        bar.set_categories(Reference(days, min_col=1, min_row=2, max_row=last))
        bar.series[0].graphicalProperties.solidFill = '16A34A'
        bar.series[1].graphicalProperties.solidFill = 'DC2626'
        summary.add_chart(bar, 'D4')

        pie = PieChart()
        pie.title = 'How shift time was spent'
        pie.height, pie.width = 8, 12
        pie.add_data(Reference(summary, min_col=2, min_row=pie_row, max_row=pie_row + len(split)), titles_from_data=True)
        pie.set_categories(Reference(summary, min_col=1, min_row=pie_row + 1, max_row=pie_row + len(split)))
        pie.dataLabels = DataLabelList()
        pie.dataLabels.showPercent = True
        summary.add_chart(pie, 'D23')

    if report['alerts']:
        alerts = wb.create_sheet('Alerts')
        _x_header(alerts, 1, ['Shift date', 'Reason', 'From (IST)', 'To (IST)', 'Minutes', 'How it ended'])
        for r, a in enumerate(report['alerts'], start=2):
            for c, value in enumerate([a['date'], a['reason'], a['from'], a['to'], a['minutes'], a['ended_by']], start=1):
                alerts.cell(row=r, column=c, value=value)
        for col, width in zip('ABCDEF', [13, 26, 11, 11, 9, 28]):
            alerts.column_dimensions[col].width = width

    guide = wb.create_sheet('How to read')
    guide.column_dimensions['A'].width = 20
    guide.column_dimensions['B'].width = 100
    _x_header(guide, 1, ['Term', 'Meaning'])
    for r, (term, meaning) in enumerate(glossary(report), start=2):
        guide.cell(row=r, column=1, value=term).font = Font(bold=True)
        guide.cell(row=r, column=2, value=meaning).alignment = Alignment(wrap_text=True)

    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


# --- One file per employee ------------------------------------------------------

def build_download(reports, file_type, period):
    """(content, filename, mime): one employee's file, or a ZIP with one file each."""
    render, extension, mime = (to_pdf, 'pdf', PDF_MIME_TYPE) if file_type == 'pdf' else (to_xlsx, 'xlsx', XLSX_MIME_TYPE)
    if len(reports) == 1:
        return render(reports[0]), f'{file_stem(reports[0])}.{extension}', mime
    buffer = BytesIO()
    used = set()
    with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
        for report in reports:
            name = file_stem(report)
            while name in used:
                name += '-' + str(report['employee']['id'])
            used.add(name)
            archive.writestr(f'{name}.{extension}', render(report))
    span = period['start'] if period['start'] == period['end'] else f"{period['start']}-to-{period['end']}"
    return buffer.getvalue(), f'employee-shift-reports-{span}-{extension}.zip', ZIP_MIME_TYPE
