"""PDF reports with ReportLab — generated in memory on request, never stored.

* Local only: no external service, no network, no file is written.
* Unicode: a TrueType font with Latin, Russian and Tajik letters
  (ӣ ӯ ҳ қ ҷ ғ) is embedded (subset). Font paths: ``REPORT_FONT_REGULAR`` /
  ``REPORT_FONT_BOLD`` settings, else common system fonts (Arial on macOS,
  DejaVu Sans on Linux).
* Safety: every user/record text is XML-escaped before it reaches a
  Paragraph (ReportLab's mini-markup), and Paragraph images are never used,
  so no external resource can be loaded from report content.
* A4, MY HEALTH header, "Page X of Y" footer, repeated table headers,
  automatic page breaks, vector charts (no images).
"""

import io
import os
from xml.sax.saxutils import escape

from django.conf import settings
from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.shapes import Drawing, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as rl_canvas
from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from django.utils.translation import gettext
from apps.core.i18n import ldate

NAVY = colors.HexColor('#0b2a5b')
MUTED = colors.HexColor('#5b6b82')
BORDER = colors.HexColor('#e3e9f2')
SOFT = colors.HexColor('#f5f8fc')
AMBER = colors.HexColor('#fdf1dc')
SERIES = [colors.HexColor('#1f6fd1'), colors.HexColor('#d98a12'), colors.HexColor('#2fbf8f')]

FONT_CANDIDATES = {
    'regular': ['/System/Library/Fonts/Supplemental/Arial.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
                '/usr/share/fonts/dejavu/DejaVuSans.ttf', '/System/Library/Fonts/Supplemental/Tahoma.ttf',
                'C:/Windows/Fonts/arial.ttf'],
    'bold': ['/System/Library/Fonts/Supplemental/Arial Bold.ttf', '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',
             '/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf', '/System/Library/Fonts/Supplemental/Tahoma Bold.ttf',
             'C:/Windows/Fonts/arialbd.ttf'],
}
REQUIRED_GLYPHS = 'АаЯяЁёӢӣӮӯҲҳҚқҶҷҒғ'


class FontUnavailable(RuntimeError):
    pass


_FONTS = {}


def _find(kind):
    configured = getattr(settings, 'REPORT_FONT_REGULAR' if kind == 'regular' else 'REPORT_FONT_BOLD', '')
    for path in ([configured] if configured else []) + FONT_CANDIDATES[kind]:
        if path and os.path.exists(path):
            try:
                font = TTFont(f'MH-{kind}', path)
            except Exception:
                continue
            if all(ord(c) in font.face.charToGlyph for c in REQUIRED_GLYPHS):
                return font
    return None


def fonts():
    if not _FONTS:
        regular, bold = _find('regular'), _find('bold')
        if regular is None:
            raise FontUnavailable(gettext('No Unicode font with Russian and Tajik letters was found. '
                                  'Set REPORT_FONT_REGULAR / REPORT_FONT_BOLD to a TTF font (e.g. DejaVu Sans).'))
        pdfmetrics.registerFont(regular)
        if bold is not None:
            pdfmetrics.registerFont(bold)
        _FONTS.update(regular=regular.fontName, bold=(bold or regular).fontName)
    return _FONTS


def t(value):
    """Escape any text for ReportLab Paragraph markup."""
    return escape('' if value is None else str(value))


class NumberedCanvas(rl_canvas.Canvas):
    """Two-pass canvas → "Page X of Y"."""

    def __init__(self, *args, **kwargs):
        self._meta = kwargs.pop('meta')
        super().__init__(*args, **kwargs)
        self._pages = []

    def showPage(self):
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._pages)
        for state in self._pages:
            self.__dict__.update(state)
            self._decorate(total)
            super().showPage()
        super().save()

    def _decorate(self, total):
        f = fonts()
        width, height = A4
        self.setFillColor(NAVY)
        self.setFont(f['bold'], 11)
        self.drawString(18 * mm, height - 14 * mm, gettext('MY HEALTH'))
        self.setFont(f['regular'], 8)
        self.setFillColor(MUTED)
        self.drawRightString(width - 18 * mm, height - 14 * mm, self._meta['header'])
        self.setStrokeColor(BORDER)
        self.line(18 * mm, height - 16.5 * mm, width - 18 * mm, height - 16.5 * mm)
        self.line(18 * mm, 15 * mm, width - 18 * mm, 15 * mm)
        self.drawString(18 * mm, 10 * mm, gettext('Not an official medical certificate. Generated ') + self._meta['generated'])
        self.drawRightString(width - 18 * mm, 10 * mm, gettext('Page {pageNumber} of {total}').format(pageNumber=self._pageNumber, total=total))


def _styles():
    f = fonts()
    base = dict(fontName=f['regular'], fontSize=9.5, leading=13, textColor=colors.black, alignment=TA_LEFT)
    return {
        'title': ParagraphStyle('title', **{**base, 'fontName': f['bold'], 'fontSize': 18, 'leading': 22,
                                            'textColor': NAVY, 'spaceAfter': 4}),
        'h2': ParagraphStyle('h2', **{**base, 'fontName': f['bold'], 'fontSize': 13, 'leading': 17,
                                      'textColor': NAVY, 'spaceBefore': 10, 'spaceAfter': 4, 'keepWithNext': 1}),
        'body': ParagraphStyle('body', **base),
        'small': ParagraphStyle('small', **{**base, 'fontSize': 8, 'leading': 10.5, 'textColor': MUTED, 'keepWithNext': 1}),
        'cell': ParagraphStyle('cell', **{**base, 'fontSize': 8.5, 'leading': 11}),
        'cellb': ParagraphStyle('cellb', **{**base, 'fontName': f['bold'], 'fontSize': 8.5, 'leading': 11}),
        'note': ParagraphStyle('note', **{**base, 'fontSize': 8.5, 'leading': 11.5, 'backColor': AMBER,
                                          'borderPadding': 5, 'spaceBefore': 4, 'spaceAfter': 6}),
    }


def _table(header, rows, widths, s):
    data = [[Paragraph(t(h), s['cellb']) for h in header]]
    data += [[Paragraph(t(c).replace('\n', '<br/>'), s['cell']) for c in row] for row in rows]
    table = Table(data, colWidths=widths, repeatRows=1, hAlign='LEFT')
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), SOFT), ('LINEBELOW', (0, 0), (-1, 0), 0.6, NAVY),
        ('LINEBELOW', (0, 1), (-1, -1), 0.3, BORDER), ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('TOPPADDING', (0, 0), (-1, -1), 3), ('BOTTOMPADDING', (0, 0), (-1, -1), 3)]))
    return table


def _line_chart(title, series, unit):
    """series: [(label, [(x_index, value), ...])] — recorded points only."""
    f = fonts()
    d = Drawing(170 * mm, 62 * mm)
    d.add(String(0, 58 * mm, f'{title} ({unit})', fontName=f['bold'], fontSize=9, fillColor=NAVY))
    plot = LinePlot()
    plot.x, plot.y, plot.width, plot.height = 12 * mm, 8 * mm, 150 * mm, 44 * mm
    plot.data = [pts for _, pts in series]
    values = [v for _, pts in series for _, v in pts]
    plot.yValueAxis.valueMin = min(values) - 5
    plot.yValueAxis.valueMax = max(values) + 5
    plot.xValueAxis.visibleLabels = False
    plot.yValueAxis.labels.fontName = f['regular']
    plot.yValueAxis.labels.fontSize = 7
    for i, (label, _) in enumerate(series):
        plot.lines[i].strokeColor = SERIES[i % len(SERIES)]
        plot.lines[i].strokeWidth = 1.5
        from reportlab.graphics.widgets.markers import makeMarker
        plot.lines[i].symbol = makeMarker('Circle', size=2.5)
        d.add(String(12 * mm + i * 35 * mm, 2, f'■ {label}', fontName=f['regular'], fontSize=7.5,
                     fillColor=SERIES[i % len(SERIES)]))
    d.add(plot)
    return d


def _bar_chart(title, labels, values):
    f = fonts()
    d = Drawing(170 * mm, 58 * mm)
    d.add(String(0, 54 * mm, title, fontName=f['bold'], fontSize=9, fillColor=NAVY))
    chart = VerticalBarChart()
    chart.x, chart.y, chart.width, chart.height = 12 * mm, 10 * mm, 150 * mm, 38 * mm
    chart.data = [[v if v is not None else 0 for v in values]]
    chart.valueAxis.valueMin, chart.valueAxis.valueMax, chart.valueAxis.valueStep = 0, 100, 25
    chart.categoryAxis.categoryNames = labels
    chart.categoryAxis.labels.fontName = f['regular']
    chart.categoryAxis.labels.fontSize = 6.5
    chart.valueAxis.labels.fontName = f['regular']
    chart.valueAxis.labels.fontSize = 7
    chart.bars[0].fillColor = SERIES[0]
    d.add(chart)
    return d


def _hours_chart(title, labels, values):
    """Stage 17.1: bars in hours (recorded days only — missing days are not drawn as 0)."""
    f = fonts()
    d = Drawing(170 * mm, 58 * mm)
    d.add(String(0, 54 * mm, title, fontName=f['bold'], fontSize=9, fillColor=NAVY))
    chart = VerticalBarChart()
    chart.x, chart.y, chart.width, chart.height = 12 * mm, 10 * mm, 150 * mm, 38 * mm
    chart.data = [values]
    top = max(values + [1])
    chart.valueAxis.valueMin, chart.valueAxis.valueMax = 0, int(top) + 2
    chart.valueAxis.valueStep = 2
    chart.categoryAxis.categoryNames = labels
    chart.categoryAxis.labels.fontName = f['regular']
    chart.categoryAxis.labels.fontSize = 5.5 if len(labels) > 20 else 6.5
    chart.valueAxis.labels.fontName = f['regular']
    chart.valueAxis.labels.fontSize = 7
    chart.bars[0].fillColor = SERIES[0]
    d.add(chart)
    return d


def _fmt(v, suffix=''):
    return '—' if v is None else f'{v:g}{suffix}' if isinstance(v, (int, float)) else str(v)


def render(data):
    """Return the PDF bytes for a report built by ``report.build``."""
    fonts()                                   # fails early with a clear message if no Unicode font exists
    s = _styles()
    period = data['period']
    meta = {'header': f'{data["profile_name"]} · {period.start:%d.%m.%Y} – {period.end:%d.%m.%Y}',
            'generated': data['generated_at'].strftime('%d.%m.%Y %H:%M') + f' ({period.tz})'}
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=22 * mm,
                            bottomMargin=20 * mm, title=gettext('MY HEALTH report'), author=gettext('MY HEALTH'),
                            subject=gettext('Personal health report (not a medical certificate)'))
    width = A4[0] - 36 * mm
    story = [Paragraph(gettext('Health report'), s['title']),
             Paragraph(t(gettext('Medical profile: {value}').format(value=data["profile_name"]) +
                         (gettext(' (family profile)') if data['is_family_profile'] else '')), s['body']),
             Paragraph(t(gettext('Period: {label} ({start} – {end}), time zone {tz}').format(label=period.label, start=ldate(period.start), end=ldate(period.end), tz=period.tz)), s['body']),
             Paragraph(t(gettext('Generated: {value}').format(value=meta['generated'])), s['body']),
             Paragraph(t(gettext('Sections: ') + ', '.join(str(data['section_labels'][k]) for k in data['sections'])), s['small']),
             Paragraph(t(gettext('This is a personal summary from MY HEALTH — NOT an official medical certificate.')), s['note'])]
    if data.get('has_demo'):
        story.append(Paragraph(t(gettext('DEMO: some appointments involve fictional DEMO providers. They are simulated and '
                                 'are NOT real medical visits.')), s['note']))

    if 'profile' in data:
        p = data['profile']
        story += [Paragraph(gettext('Profile information (entered by the user)'), s['h2']),
                  _table([gettext('Field'), gettext('Value')], [
                      (gettext('Date of birth'), p['birth_date'].strftime('%d.%m.%Y') if p['birth_date'] else gettext('Not entered')),
                      (gettext('Age'), p['age'] if p['age'] is not None else '—'), (gettext('Sex'), p['sex'] or '—'),
                      (gettext('Blood group'), p['blood_type'] or gettext('Not entered')), (gettext('Allergies'), p['allergies'] or gettext('None entered')),
                      (gettext('Chronic conditions'), p['chronic_conditions'] or gettext('None entered'))], [45 * mm, width - 45 * mm], s)]

    if 'blood_pressure' in data:
        bp = data['blood_pressure']
        story.append(Paragraph(gettext('Blood pressure and pulse'), s['h2']))
        story.append(Paragraph(t(gettext('Measurements entered by the user. Statistics below are calculated from these '
                                 'readings (count, mean, minimum, maximum) — not a medical assessment.')), s['small']))
        if bp['count'] or bp['pulse']['count']:
            story.append(_table(['', gettext('Readings'), gettext('Average'), gettext('Minimum'), gettext('Maximum'), gettext('Change of average vs previous period')], [
                (gettext('Systolic (mmHg)'), bp['count'], _fmt(bp['systolic']['avg']), _fmt(bp['systolic']['min']),
                 _fmt(bp['systolic']['max']), _fmt(bp['systolic']['change_vs_previous'])),
                (gettext('Diastolic (mmHg)'), bp['count'], _fmt(bp['diastolic']['avg']), _fmt(bp['diastolic']['min']),
                 _fmt(bp['diastolic']['max']), _fmt(bp['diastolic']['change_vs_previous'])),
                (gettext('Pulse (bpm)'), bp['pulse']['count'], _fmt(bp['pulse']['avg']), _fmt(bp['pulse']['min']),
                 _fmt(bp['pulse']['max']), _fmt(bp['pulse']['change_vs_previous']))],
                [32 * mm, 20 * mm, 22 * mm, 22 * mm, 22 * mm, width - 118 * mm], s))
            readings = bp['readings']
            if len(readings) >= 2:
                sys_pts = [(i, r['systolic']) for i, r in enumerate(readings)]
                dia_pts = [(i, r['diastolic']) for i, r in enumerate(readings) if r['diastolic'] is not None]
                story.append(Spacer(1, 4))
                story.append(_line_chart(gettext('Recorded blood pressure (points = readings, in date order)'),
                                         [(gettext('Systolic'), sys_pts), (gettext('Diastolic'), dia_pts)], 'mmHg'))
            if readings:
                story.append(Paragraph(gettext('Recorded readings'), s['body']))
                story.append(_table([gettext('Date and time'), gettext('Systolic'), gettext('Diastolic'), gettext('Unit')],
                                    [(r['measured_at'].astimezone(period.tz).strftime('%d.%m.%Y %H:%M'), r['systolic'],
                                      _fmt(r['diastolic']), 'mmHg') for r in readings[-200:]],
                                    [50 * mm, 30 * mm, 30 * mm, width - 110 * mm], s))
        else:
            story.append(Paragraph(gettext('No blood pressure or pulse readings in this period.'), s['body']))

    if 'sleep' in data:
        from backend_2.son.servisy import podpis_dlitelnosti
        sl, rec = data['sleep'], data.get('sleep_rec')
        story.append(Paragraph(gettext('Sleep & Recovery'), s['h2']))
        story.append(Paragraph(t(gettext('Sleep periods recorded by the user. Each record counts for the day of waking '
                                         '(profile time zone). Days without records are not counted as zero.')), s['small']))
        story.append(_table([gettext('Item'), gettext('Value')], [
            (gettext('General recommendation (age at end of period)'), rec.range_label() if rec else gettext('Not available (no date of birth)')),
            (gettext('Personal planning target (not a medical requirement)'), podpis_dlitelnosti(data.get('sleep_target'))),
            (gettext('Recorded days / days in period'), f"{sl['recorded_days']} / {sl['period_days']}"),
            (gettext('Average recorded sleep per recorded day'), podpis_dlitelnosti(sl['avg_minutes'])),
            (gettext('Minimum / maximum per recorded day'), f"{podpis_dlitelnosti(sl['min_day_minutes'])} / {podpis_dlitelnosti(sl['max_day_minutes'])}"),
            (gettext('Recorded days within / below / above the range'), f"{sl['within_days']} / {sl['below_days']} / {sl['above_days']}"),
            (gettext('Average subjective quality (1–5)'), _fmt(sl['quality_avg'])),
            (gettext('Naps recorded'), sl['naps'])], [80 * mm, width - 80 * mm], s))
        if sl['missing_days']:
            story.append(Paragraph(t(gettext('Data completeness: {n} day(s) in this period have no sleep record.').format(n=sl['missing_days'])), s['note']))
        recorded = [d for d in sl['days'] if d['minutes'] is not None][-60:]
        if len(recorded) >= 2:
            story.append(Spacer(1, 4))
            story.append(_hours_chart(gettext('Recorded sleep per day (hours)'),
                                      [d['date'].strftime('%d.%m') for d in recorded], [d['minutes'] / 60 for d in recorded]))
        if data.get('sleep_rows'):
            story.append(Paragraph(gettext('Recorded sleep periods'), s['body']))
            story.append(_table([gettext('Fell asleep'), gettext('Woke up'), gettext('Recorded'), gettext('Quality'), gettext('Type')],
                                [(r.sleep_start.astimezone(period.tz).strftime('%d.%m.%Y %H:%M'),
                                  r.woke_at.astimezone(period.tz).strftime('%d.%m.%Y %H:%M'), podpis_dlitelnosti(r.duration_minutes),
                                  f'{r.quality}/5' if r.quality else '—', r.get_sleep_type_display()) for r in data['sleep_rows'][:200]],
                                [38 * mm, 38 * mm, 30 * mm, 22 * mm, width - 128 * mm], s))

    if 'medications' in data:
        story.append(Paragraph(gettext('Medication schedules'), s['h2']))
        story.append(Paragraph(t(gettext('As entered in MY HEALTH. Medicines from prescriptions show whether the user confirmed '
                                 'the details against the prescription.')), s['small']))
        if data['medications']:
            story.append(_table([gettext('Medicine'), gettext('Status'), gettext('Source'), gettext('Dates'), gettext('Reminder times')], [
                (m['name'], m['status'], m['source'] + ({True: gettext(' (details confirmed)'), False: gettext(' (details not confirmed)')}
                                                         .get(m['details_confirmed'], '')),
                 f'{m["start"]:%d.%m.%Y} – {m["end"]:%d.%m.%Y}' if m['end'] else gettext('from {value:%d.%m.%Y}').format(value=m["start"]),
                 '\n'.join(m['times']) or '—') for m in data['medications']],
                [38 * mm, 20 * mm, 34 * mm, 30 * mm, width - 122 * mm], s))
        else:
            story.append(Paragraph(gettext('No medicines entered.'), s['body']))

    if 'adherence' in data and ('intake' in data or 'medications' in data):
        a = data['adherence']
        tot = a['totals']
        story.append(Paragraph(gettext('Medication intake summary'), s['h2']))
        story.append(Paragraph(t(gettext('Formula: taken share = taken ÷ (taken + skipped + not recorded) of doses whose time '
                                 'has passed; adherence among recorded doses = taken ÷ (taken + skipped). Upcoming '
                                 'doses are excluded. "Not recorded" is not counted as missed.')), s['small']))
        story.append(_table([gettext('Scheduled'), gettext('Taken'), gettext('Skipped (recorded)'), gettext('Not recorded'), gettext('Upcoming / due'),
                             gettext('Taken share'), gettext('Among recorded')],
                            [(tot['scheduled'], tot['taken'], tot['skipped'], tot['unrecorded'], tot['open'],
                              _fmt(tot['taken_share_pct'], ' %'), _fmt(tot['recorded_adherence_pct'], ' %'))],
                            [width / 7] * 7, s))
        if a['per_medication']:
            story.append(Spacer(1, 4))
            story.append(_table([gettext('Medicine'), gettext('Scheduled'), gettext('Taken'), gettext('Skipped'), gettext('Not recorded'), gettext('Taken share')],
                                [(m['name'], m['scheduled'], m['taken'], m['skipped'], m['unrecorded'],
                                  _fmt(m['taken_share_pct'], ' %')) for m in a['per_medication']],
                                [width - 100 * mm, 20 * mm, 20 * mm, 20 * mm, 20 * mm, 20 * mm], s))
        weeks = [b for b in a['buckets'] if b['completed']]
        if len(weeks) >= 2:
            story.append(_bar_chart(gettext('Taken share of completed doses by week (%)'),
                                    [b['bucket'].strftime('%d.%m') for b in weeks][-16:],
                                    [b['taken_share_pct'] for b in weeks][-16:]))

    if 'intake' in data:
        story.append(Paragraph(gettext('Medication intake history'), s['h2']))
        story.append(Paragraph(t(gettext('Doses as recorded by the user (newest first). MY HEALTH never records a dose '
                                 'automatically.')), s['small']))
        if data['intake']:
            story.append(_table([gettext('Planned time'), gettext('Medicine'), gettext('Record'), gettext('Recorded at')],
                                [(r['when'].strftime('%d.%m.%Y %H:%M'), r['medicine'], r['state'],
                                  r['recorded_at'].strftime('%d.%m.%Y %H:%M') if r['recorded_at'] else '—')
                                 for r in data['intake']],
                                [34 * mm, width - 102 * mm, 34 * mm, 34 * mm], s))
            if data['intake_truncated']:
                story.append(Paragraph(gettext('Only the newest 400 doses are listed. Use CSV export for all records.'), s['small']))
        else:
            story.append(Paragraph(gettext('No planned doses in this period.'), s['body']))

    if 'labs' in data:
        story.append(Paragraph(gettext('Laboratory results (confirmed)'), s['h2']))
        story.append(Paragraph(t(gettext('Only results from lab reports the user checked against the document and confirmed. '
                                 'Each result is compared only with the reference range printed by its laboratory; '
                                 'units are as printed and never converted. "Not compared" = no range printed or not '
                                 'comparable.')), s['small']))
        position = {'above': gettext('Above the lab’s range'), 'below': gettext('Below the lab’s range'),
                    'within': gettext('Within the lab’s range'), 'unknown': gettext('Not compared'), 'not_numeric': gettext('Text result')}
        if data['lab_rows']:
            story.append(_table([gettext('Collected'), gettext('Test'), gettext('Result'), gettext('Unit'), gettext('Lab’s reference range'), gettext('Compared')],
                                [(r.report.date.strftime('%d.%m.%Y') if r.report.date else '—', r.name, r.value_text,
                                  r.unit or '—', r.range_text or gettext('Not printed'), position.get(r.flag, gettext('Not compared')))
                                 for r in data['lab_rows']],
                                [22 * mm, width - 132 * mm, 22 * mm, 20 * mm, 32 * mm, 36 * mm], s))
            if data['lab_rows_truncated']:
                story.append(Paragraph(gettext('Only the first 600 results are listed. Use CSV export for all results.'), s['small']))
        else:
            story.append(Paragraph(gettext('No confirmed lab results in this period.'), s['body']))

    if 'prescriptions' in data:
        rx = data['prescriptions']
        story.append(Paragraph(gettext('Prescriptions (confirmed)'), s['h2']))
        story.append(Paragraph(t(gettext('{value} confirmed in this period. Unconfirmed scans ({value2}) are not included.').format(value=rx["confirmed_count"], value2=rx["awaiting_review"])), s['small']))
        if rx['history']:
            story.append(_table([gettext('Added'), gettext('Issued'), gettext('Prescription'), gettext('Checked items'), gettext('Linked medicines')],
                                [(p['created_at'].astimezone(period.tz).strftime('%d.%m.%Y'),
                                  p['issued_on'].strftime('%d.%m.%Y') if p['issued_on'] else '—',
                                  p['title'] + ('\n' + '\n'.join(p['items']) if p['items'] else ''),
                                  p['items_checked'], p['linked_medications']) for p in rx['history']],
                                [22 * mm, 22 * mm, width - 94 * mm, 25 * mm, 25 * mm], s))

    if 'appointments' in data:
        ap = data['appointments']
        story.append(Paragraph(gettext('Appointments'), s['h2']))
        c = ap['counts']
        story.append(Paragraph(t(gettext('Requested {value} · confirmed {value2} · completed {value3} · cancelled {value4} · declined {value5} (real providers). DEMO simulated: {value6} — not real medical visits.').format(value=c["requested"], value2=c["confirmed"], value3=c["completed"], value4=c["cancelled"], value5=c["rejected"], value6=c["simulated"])), s['small']))
        if ap['history']:
            story.append(_table([gettext('Date'), gettext('Doctor'), gettext('Specialty'), gettext('Status')],
                                [(a['starts_at'].astimezone(period.tz).strftime('%d.%m.%Y %H:%M'),
                                  (gettext('DEMO (simulated) — ') if a['demo'] else '') + a['doctor'],
                                  ', '.join(a['specialties']) or '—', a['status_label']) for a in ap['history']],
                                [32 * mm, width - 112 * mm, 45 * mm, 35 * mm], s))
        else:
            story.append(Paragraph(gettext('No appointments in this period.'), s['body']))

    story.append(KeepTogether([Paragraph(gettext('Limitations'), s['h2'])] +
                              [Paragraph(t('• ' + line), s['small']) for line in data['limitations']]))
    doc.build(story, canvasmaker=lambda *a, **k: NumberedCanvas(*a, meta=meta, **k))
    return buffer.getvalue()
