"""The two formats a report is exported in (UC-9.1 step 3): JSON for other tools, PDF for reading.

Both are written from the same document, so a PDF and a JSON of the same report hold the same
numbers. The PDF is laid out with reportlab, the only package this feature adds: it is pure
Python, needs no system libraries, and the project's own report PDFs are built with it.

The PDF follows the look of the web app: Sentra's logo and cobalt, the same five severity
colours, and one layout for both report types. Page 1 is a cover with the key figures, the
following pages carry a header with the report's code and a footer with "Page n of m". The font
is Bitstream Vera, which ships with reportlab, so it is embedded in every file.
"""

import contextlib
import json
from datetime import datetime
from html import escape
from io import BytesIO
from pathlib import Path
from typing import Any

from reportlab.graphics.charts.barcharts import VerticalBarChart
from reportlab.graphics.shapes import Drawing, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas as pdf_canvas
from reportlab.platypus import (
    BaseDocTemplate,
    CondPageBreak,
    Frame,
    KeepTogether,
    NextPageTemplate,
    PageBreak,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

SEVERITIES = ["critical", "high", "medium", "low", "informational"]

ASSETS = Path(__file__).parent / "assets"
LOGO_ON_DARK = ASSETS / "sentra-logo-on-dark.png"
LOGO_ON_LIGHT = ASSETS / "sentra-logo-on-light.png"
LOGO_RATIO = 532 / 2040  # height / width of both logo files

PAGE_WIDTH, PAGE_HEIGHT = A4
MARGIN = 18 * mm
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
COVER_BAND = 96 * mm

# The colours of the web app (frontend/src/app/globals.css)
INK = colors.HexColor("#101828")
TEXT = colors.HexColor("#344054")
MUTED = colors.HexColor("#667085")
LINE = colors.HexColor("#e4e7ec")
SOFT = colors.HexColor("#f6f7f9")
PRIMARY = colors.HexColor("#2b4fd8")
PRIMARY_SOFT = colors.HexColor("#eef2ff")
NAVY = colors.HexColor("#0e1322")
NAVY_TEXT = colors.HexColor("#c3cad8")
NAVY_LABEL = colors.HexColor("#8c96aa")

# severity: (mark, text, background)
SEVERITY_COLOURS = {
    "critical": ("#b42318", "#9f1c12", "#feeceb"),
    "high": ("#e0610e", "#a3440a", "#fef0e6"),
    "medium": ("#e3a008", "#7a5300", "#fef7e1"),
    "low": ("#667085", "#475467", "#eef0f4"),
    "informational": ("#98a2b3", "#475467", "#f2f4f7"),
}
COVERAGE_COLOURS = {  # status: (text, background)
    "tested": ("#067647", "#ecfdf3"),
    "gap": ("#b54708", "#fffaeb"),
    "out_of_scope": ("#475467", "#f2f4f7"),
}
STATUS_LABELS = {"requires_confirmation": "Requires confirmation"}

FONT = "SentraSans"
BOLD = "SentraSans-Bold"


def to_json(document: dict) -> bytes:
    """The document itself, formatted so a person can read it too (NFR-4.2)."""
    return json.dumps(document, indent=2, ensure_ascii=False, default=str).encode()


# ---------------------------------------------------------------------------- text helpers


def _fonts() -> None:
    """Registers Vera once per process; it ships with reportlab, so nothing is downloaded."""
    if FONT in pdfmetrics.getRegisteredFontNames():
        return
    pdfmetrics.registerFont(TTFont(FONT, "Vera.ttf"))
    pdfmetrics.registerFont(TTFont(BOLD, "VeraBd.ttf"))
    pdfmetrics.registerFont(TTFont(f"{FONT}-Italic", "VeraIt.ttf"))
    pdfmetrics.registerFont(TTFont(f"{FONT}-BoldItalic", "VeraBI.ttf"))
    pdfmetrics.registerFontFamily(
        FONT, normal=FONT, bold=BOLD, italic=f"{FONT}-Italic", boldItalic=f"{FONT}-BoldItalic"
    )


# Characters the embedded font has no glyph for, written the way a reader expects them.
_PLAIN = {"→": "->", "←": "<-", "↑": "up", "↓": "down", "✓": "", "✔": "", "✗": "x"}


def _t(value: Any) -> str:
    """Text from the document, safe inside a Paragraph: report data may hold <, > or &."""
    text = "" if value is None else str(value)
    for char, plain in _PLAIN.items():
        text = text.replace(char, plain)
    return escape(text, quote=False)


def _date(value: Any) -> str:
    if not value:
        return "—"
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    return value.strftime("%d %b %Y")


def _counts(by_severity: dict) -> str:
    parts = [
        f"{by_severity.get(one, 0)} {one.capitalize()}"
        for one in SEVERITIES
        if by_severity.get(one)
    ]
    return " · ".join(parts) or "none"


def _sev(value: Any) -> str:
    value = str(value or "").lower()
    return value if value in SEVERITY_COLOURS else "informational"


def _label(value: Any) -> str:
    value = str(value or "")
    return STATUS_LABELS.get(value, value.replace("_", " ").capitalize())


def _styles() -> dict:
    _fonts()

    def style(name: str, **values: Any) -> ParagraphStyle:
        base = {"fontName": FONT, "fontSize": 9.5, "leading": 13.5, "textColor": TEXT}
        base.update(values)
        return ParagraphStyle(name, **base)

    return {
        "h1": style("h1", fontName=BOLD, fontSize=15, leading=19, textColor=INK, spaceAfter=2),
        "h2": style("h2", fontName=BOLD, fontSize=11.5, leading=15, textColor=INK, spaceBefore=4),
        "h3": style("h3", fontName=BOLD, fontSize=10, leading=13.5, textColor=INK),
        "body": style("body"),
        "lead": style("lead", fontSize=10.5, leading=15.5, textColor=INK),
        "small": style("small", fontSize=8.5, leading=12, textColor=MUTED),
        "cell": style("cell", fontSize=8.5, leading=11.5),
        "cell_bold": style("cell_bold", fontName=BOLD, fontSize=8.5, leading=11.5, textColor=INK),
        "cell_head": style("cell_head", fontName=BOLD, fontSize=7.5, leading=10, textColor=MUTED),
        "label": style("label", fontName=BOLD, fontSize=7, leading=9, textColor=MUTED),
        "value": style("value", fontName=BOLD, fontSize=9.5, leading=12.5, textColor=INK),
        "kpi": style("kpi", fontName=BOLD, fontSize=22, leading=25, textColor=INK),
        "kpi_label": style("kpi_label", fontName=BOLD, fontSize=8, leading=10.5, textColor=INK),
        "kpi_sub": style("kpi_sub", fontSize=7.5, leading=10, textColor=MUTED),
        "pill": style("pill", fontName=BOLD, fontSize=7.5, leading=9.5, alignment=1),
        "cover_title": style(
            "cover_title", fontName=BOLD, fontSize=24, leading=29, textColor=colors.white
        ),
        "cover_sub": style("cover_sub", fontSize=10.5, leading=15, textColor=NAVY_TEXT),
    }


# ---------------------------------------------------------------------------- building blocks


def _section(number: int, title: str, styles: dict, intro: str | None = None) -> list:
    """A numbered section heading with a short cobalt rule, kept with what follows."""
    rule = Table([[""]], colWidths=[14 * mm], rowHeights=[1.2 * mm])
    rule.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), PRIMARY)]))
    rule.hAlign = "LEFT"
    head = [
        CondPageBreak(45 * mm),
        Spacer(1, 14),
        rule,
        Spacer(1, 4),
        Paragraph(f"{number}. {_t(title)}", styles["h1"]),
    ]
    if intro:
        head += [Spacer(1, 2), Paragraph(intro, styles["body"])]
    return head + [Spacer(1, 8)]


def _grid(rows: list[list[Any]], widths: list[float], extra: list | None = None) -> Table:
    """A table with a header row, light row lines and zebra stripes; cells wrap."""
    table = Table(rows, colWidths=widths, repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), SOFT),
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, LINE),
        ("LINEBELOW", (0, 1), (-1, -1), 0.4, LINE),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]
    for row in range(2, len(rows), 2):
        style.append(("BACKGROUND", (0, row), (-1, row), colors.HexColor("#fbfbfc")))
    table.setStyle(TableStyle(style + (extra or [])))
    return table


def _head_row(labels: list[str], styles: dict) -> list:
    return [Paragraph(_t(label).upper(), styles["cell_head"]) for label in labels]


def _pill(text: str, fore: str, back: str, styles: dict, width: float = 26 * mm) -> Table:
    """A rounded label, such as a severity or a coverage status."""
    pill = Table(
        [[Paragraph(f'<font color="{fore}">{_t(text)}</font>', styles["pill"])]],
        colWidths=[width],
    )
    pill.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(back)),
                ("ROUNDEDCORNERS", [3, 3, 3, 3]),
                ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 3),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    pill.hAlign = "LEFT"
    return pill


def _severity_pill(severity: Any, styles: dict, width: float = 24 * mm) -> Table:
    name = _sev(severity)
    _, text, back = SEVERITY_COLOURS[name]
    return _pill(name.capitalize(), text, back, styles, width)


def _severity_text(by_severity: dict, styles: dict) -> Paragraph:
    """Counts per severity, each in its own colour: "2 Critical · 1 High"."""
    parts = []
    for one in SEVERITIES:
        count = by_severity.get(one) or 0
        if count:
            parts.append(
                f'<font color="{SEVERITY_COLOURS[one][1]}"><b>{count}</b> {one.capitalize()}</font>'
            )
    return Paragraph(" · ".join(parts) or '<font color="#667085">none</font>', styles["cell"])


def _severity_bar(by_severity: dict, styles: dict, width: float = CONTENT_WIDTH) -> list:
    """One stacked bar of the open findings per severity, with a legend under it."""
    total = sum(by_severity.get(one) or 0 for one in SEVERITIES)
    height = 9 * mm
    drawing = Drawing(width, height)
    if total:
        x = 0.0
        for one in SEVERITIES:
            count = by_severity.get(one) or 0
            if not count:
                continue
            part = width * count / total
            drawing.add(
                Rect(
                    x,
                    0,
                    part,
                    height,
                    fillColor=colors.HexColor(SEVERITY_COLOURS[one][0]),
                    strokeColor=colors.white,
                    strokeWidth=1.2,
                )
            )
            if part > 9 * mm:
                drawing.add(
                    String(
                        x + part / 2,
                        height / 2 - 3,
                        str(count),
                        fontName=BOLD,
                        fontSize=8.5,
                        fillColor=colors.white,
                        textAnchor="middle",
                    )
                )
            x += part
    else:
        drawing.add(Rect(0, 0, width, height, fillColor=SOFT, strokeColor=LINE))
    legend = []
    for one in SEVERITIES:
        count = by_severity.get(one) or 0
        legend.append(
            Paragraph(
                f'<font color="{SEVERITY_COLOURS[one][0]}" size="13">•</font> '
                f"{one.capitalize()} <b>{count}</b>",
                styles["small"],
            )
        )
    legend_table = Table([legend], colWidths=[width / 5] * 5)
    legend_table.setStyle(
        TableStyle(
            [
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return [drawing, legend_table]


def _kpis(tiles: list[tuple[str, str, str, str]], styles: dict) -> Table:
    """Key figures as tiles: (value, label, explanation, accent colour)."""
    cells = []
    for value, label, sub, accent in tiles:
        cells.append(
            [
                Paragraph(f'<font color="{accent}">{_t(value)}</font>', styles["kpi"]),
                Paragraph(_t(label), styles["kpi_label"]),
                Paragraph(_t(sub), styles["kpi_sub"]),
            ]
        )
    gap = 3 * mm
    tile = (CONTENT_WIDTH - gap * (len(tiles) - 1)) / len(tiles)
    row, widths = [], []
    for index, cell in enumerate(cells):
        if index:
            row.append("")
            widths.append(gap)
        row.append(cell)
        widths.append(tile)
    table = Table([row], colWidths=widths)
    style = [
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
        ("LEFTPADDING", (0, 0), (-1, -1), 9),
        ("RIGHTPADDING", (0, 0), (-1, -1), 6),
    ]
    for index in range(0, len(row), 2):
        style += [
            ("BACKGROUND", (index, 0), (index, 0), SOFT),
            ("BOX", (index, 0), (index, 0), 0.5, LINE),
            ("LINEBEFORE", (index, 0), (index, 0), 2.5, colors.HexColor(tiles[index // 2][3])),
        ]
    table.setStyle(TableStyle(style))
    return table


def _callout(content: list, styles: dict, back=PRIMARY_SOFT, edge=PRIMARY) -> Table:
    """A tinted box with a coloured edge, for summaries, notes and fixes."""
    box = Table([[content]], colWidths=[CONTENT_WIDTH])
    box.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), back),
                ("LINEBEFORE", (0, 0), (0, -1), 3, edge),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
            ]
        )
    )
    return box


def _facts(pairs: list[tuple[str, Any]], styles: dict, columns: int = 3) -> Table:
    """Label-over-value facts in a grid, as on the cover."""
    cells = [
        [Paragraph(_t(label).upper(), styles["label"]), Paragraph(_t(value), styles["value"])]
        for label, value in pairs
    ]
    rows = [cells[i : i + columns] for i in range(0, len(cells), columns)]
    rows[-1] += [""] * (columns - len(rows[-1]))
    table = Table(rows, colWidths=[CONTENT_WIDTH / columns] * columns)
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LINEBELOW", (0, 0), (-1, -2), 0.4, LINE),
            ]
        )
    )
    return table


def _trend_chart(buckets: list[dict]) -> Drawing:
    """New and closed findings per period, as grouped bars."""
    width, height = CONTENT_WIDTH, 58 * mm
    drawing = Drawing(width, height)
    chart = VerticalBarChart()
    chart.x, chart.y = 26, 22
    chart.width, chart.height = width - 40, height - 40
    chart.data = [[b["new"] for b in buckets], [b["closed"] for b in buckets]]
    chart.categoryAxis.categoryNames = [_date(b["starts_at"])[:6] for b in buckets]
    chart.categoryAxis.labels.fontName = FONT
    chart.categoryAxis.labels.fontSize = 7.5
    chart.categoryAxis.labels.fillColor = MUTED
    chart.categoryAxis.strokeColor = LINE
    chart.valueAxis.labels.fontName = FONT
    chart.valueAxis.labels.fontSize = 7.5
    chart.valueAxis.labels.fillColor = MUTED
    chart.valueAxis.strokeColor = None
    chart.valueAxis.gridStrokeColor = LINE
    chart.valueAxis.visibleGrid = True
    chart.valueAxis.valueMin = 0
    top = max([1] + chart.data[0] + chart.data[1])
    chart.valueAxis.valueStep = max(1, round(top / 4))
    chart.valueAxis.valueMax = chart.valueAxis.valueStep * (
        int(top / chart.valueAxis.valueStep) + 1
    )
    chart.bars[0].fillColor = PRIMARY
    chart.bars[1].fillColor = colors.HexColor("#12b76a")
    chart.bars.strokeColor = None
    chart.barSpacing = 2
    chart.groupSpacing = 10
    chart.barLabelFormat = "%d"
    chart.barLabels.fontName = FONT
    chart.barLabels.fontSize = 7
    chart.barLabels.fillColor = TEXT
    chart.barLabels.nudge = 6
    drawing.add(chart)
    for index, (name, colour) in enumerate(
        [("New", PRIMARY), ("Closed", colors.HexColor("#12b76a"))]
    ):
        x = width - 110 + index * 55
        drawing.add(Rect(x, height - 10, 7, 7, fillColor=colour, strokeColor=None))
        drawing.add(String(x + 10, height - 9, name, fontName=FONT, fontSize=8, fillColor=TEXT))
    return drawing


# ---------------------------------------------------------------------------- page decoration


def _scope_line(head: dict) -> str:
    scope = head["scope"]
    where = scope.get("target") or scope.get("campaign_run") or "All targets"
    if scope.get("category"):
        where += f" · {scope['category']} only"
    return where


def _period(head: dict) -> str:
    period = head["period"]
    if period.get("from") and period.get("to"):
        return f"{_date(period['from'])} – {_date(period['to'])}"
    return "All results to date"


def _decorations(document: dict, styles: dict):
    head = document["report"]
    organization = head.get("organization") or ""
    kind = "Executive report" if head["type"] == "executive" else "Technical report"

    def footer(canvas, _doc) -> None:
        canvas.saveState()
        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.6)
        canvas.line(MARGIN, 13 * mm, PAGE_WIDTH - MARGIN, 13 * mm)
        canvas.setFont(FONT, 7.5)
        canvas.setFillColor(MUTED)
        left = f"{head['code']} · {organization + ' · ' if organization else ''}Confidential"
        canvas.drawString(MARGIN, 9 * mm, left)
        canvas.restoreState()

    def cover(canvas, doc) -> None:
        canvas.saveState()
        top = PAGE_HEIGHT
        canvas.setFillColor(NAVY)
        canvas.rect(0, top - COVER_BAND, PAGE_WIDTH, COVER_BAND, stroke=0, fill=1)
        canvas.setFillColor(PRIMARY)
        canvas.rect(0, top - COVER_BAND - 2 * mm, PAGE_WIDTH, 2 * mm, stroke=0, fill=1)
        logo_width = 44 * mm
        if LOGO_ON_DARK.exists():
            canvas.drawImage(
                ImageReader(str(LOGO_ON_DARK)),
                MARGIN,
                top - 16 * mm - logo_width * LOGO_RATIO,
                width=logo_width,
                height=logo_width * LOGO_RATIO,
                mask="auto",
            )
        canvas.setFont(BOLD, 8)
        canvas.setFillColor(NAVY_LABEL)
        canvas.drawRightString(PAGE_WIDTH - MARGIN, top - 18 * mm, head["code"])
        canvas.drawRightString(PAGE_WIDTH - MARGIN, top - 22.5 * mm, "CONFIDENTIAL")
        canvas.setFont(BOLD, 8.5)
        canvas.setFillColor(colors.HexColor("#8fa6ff"))
        canvas.drawString(MARGIN, top - 44 * mm, kind.upper())
        title = Paragraph(_t(head["title"]), styles["cover_title"])
        _, title_height = title.wrap(CONTENT_WIDTH, 40 * mm)
        title.drawOn(canvas, MARGIN, top - 49 * mm - title_height)
        sub = Paragraph(_t(f"{_scope_line(head)} · {_period(head)}"), styles["cover_sub"])
        _, sub_height = sub.wrap(CONTENT_WIDTH, 20 * mm)
        sub.drawOn(canvas, MARGIN, top - 52 * mm - title_height - sub_height)
        canvas.restoreState()
        footer(canvas, doc)

    def body(canvas, doc) -> None:
        canvas.saveState()
        logo_width = 26 * mm
        y = PAGE_HEIGHT - 12 * mm - logo_width * LOGO_RATIO
        if LOGO_ON_LIGHT.exists():
            canvas.drawImage(
                ImageReader(str(LOGO_ON_LIGHT)),
                MARGIN,
                y,
                width=logo_width,
                height=logo_width * LOGO_RATIO,
                mask="auto",
            )
        canvas.setFont(FONT, 7.5)
        canvas.setFillColor(MUTED)
        canvas.drawRightString(
            PAGE_WIDTH - MARGIN, y + 1.2 * mm, f"{head['code']} · {head['title']}"[:110]
        )
        canvas.setStrokeColor(LINE)
        canvas.setLineWidth(0.6)
        canvas.line(MARGIN, y - 3 * mm, PAGE_WIDTH - MARGIN, y - 3 * mm)
        canvas.restoreState()
        footer(canvas, doc)

    return cover, body


def _numbered_canvas():
    """A canvas that writes "Page n of m" once it knows how many pages there are."""

    class NumberedCanvas(pdf_canvas.Canvas):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._pages: list[dict] = []

        def showPage(self):  # noqa: N802 - reportlab's name
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self):
            total = len(self._pages)
            for state in self._pages:
                self.__dict__.update(state)
                self.setFont(FONT, 7.5)
                self.setFillColor(MUTED)
                self.drawRightString(
                    PAGE_WIDTH - MARGIN, 9 * mm, f"Page {self._pageNumber} of {total}"
                )
                super().showPage()
            super().save()

    return NumberedCanvas


# ---------------------------------------------------------------------------- shared sections


def _cover_facts(document: dict, styles: dict) -> list:
    head = document["report"]
    pairs = [
        ("Organization", head.get("organization") or "—"),
        ("Scope", _scope_line(head)),
        ("Reporting period", _period(head)),
        ("Generated", _date(head["generated_at"])),
        ("Report", head["code"]),
        ("Classification", "Confidential"),
    ]
    return [_facts(pairs, styles), Spacer(1, 10)]


def _unconfirmed(document: dict, styles: dict, number: int) -> list:
    """2a1: they are listed apart, and the sentence says they are not counted."""
    rows = document.get("unconfirmed") or [
        one for one in document.get("findings", []) if one.get("needs_confirmation")
    ]
    if not rows:
        return []
    table = [_head_row(["Finding", "Severity", "Target"], styles)] + [
        [
            Paragraph(_t(one["code"]), styles["cell_bold"]),
            _severity_pill(one["severity"], styles),
            Paragraph(_t(one.get("target", "")), styles["cell"]),
        ]
        for one in rows
    ]
    return _section(number, "Findings that still require confirmation", styles) + [
        _callout(
            [
                Paragraph(
                    "Only Sentra's LLM judge supports these findings so far. They are listed here "
                    "and are not counted in the summary until a security analyst has confirmed "
                    "them.",
                    styles["body"],
                )
            ],
            styles,
            back=colors.HexColor("#fffaeb"),
            edge=colors.HexColor("#f79009"),
        ),
        Spacer(1, 8),
        _grid(table, [32 * mm, 34 * mm, CONTENT_WIDTH - 66 * mm]),
    ]


def _about(document: dict, styles: dict, number: int) -> list:
    head = document["report"]
    counts = document.get("counts") or {}
    text = (
        f"This report was generated by Sentra on {_date(head['generated_at'])} from the results "
        f"held for {_t(_scope_line(head))}, period: {_t(_period(head))}. It counts "
        f"{counts.get('findings', 0)} findings; {counts.get('unconfirmed', 0)} more wait for a "
        "security analyst's confirmation and are listed apart. Evidence stays in Sentra, masked "
        "and with its checksum: open a finding there to read it. A JSON export of the same report "
        "holds the same numbers."
    )
    return _section(number, "About this report", styles) + [Paragraph(text, styles["small"])]


# ---------------------------------------------------------------------------- executive


def _executive_pdf(document: dict, styles: dict) -> list:
    summary = document["summary"]
    by_severity = summary["open_by_severity"]
    critical_high = (by_severity.get("critical") or 0) + (by_severity.get("high") or 0)
    story = _cover_facts(document, styles)
    story += [
        Paragraph("At a glance", styles["h2"]),
        Spacer(1, 6),
        _kpis(
            [
                (
                    str(summary["open_total"]),
                    "Open findings",
                    "across every target in scope",
                    "#101828",
                ),
                (
                    str(critical_high),
                    "Critical and high",
                    "to fix first",
                    SEVERITY_COLOURS["critical"][0],
                ),
                (
                    str(summary["awaiting_remediation"]),
                    "Waiting for a fix",
                    f"{summary['awaiting_triage']} more wait for triage",
                    "#2b4fd8",
                ),
                (
                    str(summary["fixed_and_verified"]),
                    "Fixed and verified",
                    "in this period",
                    "#12b76a",
                ),
            ],
            styles,
        ),
        Spacer(1, 12),
        Paragraph("Open findings by severity", styles["h3"]),
        Spacer(1, 5),
        *_severity_bar(by_severity, styles),
        Spacer(1, 12),
        _callout(
            [
                Paragraph("<b>Summary</b>", styles["h3"]),
                Spacer(1, 3),
                Paragraph(
                    f"{summary['open_total']} findings are open ({_counts(by_severity)}). "
                    f"{summary['awaiting_triage']} wait for triage and "
                    f"{summary['awaiting_remediation']} for a fix; "
                    f"{summary['fixed_and_verified']} were fixed and verified in this period. "
                    f"The last campaign run ended on {_date(summary['last_run_at'])}.",
                    styles["lead"],
                ),
            ],
            styles,
        ),
        NextPageTemplate("body"),
        PageBreak(),
    ]

    number = 1
    targets = [_head_row(["Target", "Risk score", "Open findings", "Last run"], styles)]
    for row in document["targets"]:
        if row["score"] is not None:
            band = _sev(row["band"])
            score = _pill(
                f"{row['score']}  {row['band'].capitalize()}",
                SEVERITY_COLOURS[band][1],
                SEVERITY_COLOURS[band][2],
                styles,
                width=26 * mm,
            )
        else:
            reason = _label(row.get("not_scored_reason")) or "Not scored"
            score = Paragraph(f'<font color="#667085">{_t(reason)}</font>', styles["cell"])
        targets.append(
            [
                Paragraph(
                    f"<b>{_t(row['name'])}</b><br/>"
                    '<font color="#667085" size="7.5">'
                    f"{_t(row['environment']).capitalize()}</font>",
                    styles["cell"],
                ),
                score,
                _severity_text(row["open_by_severity"], styles),
                Paragraph(_date(row["last_run_at"]), styles["cell"]),
            ]
        )
    story += _section(
        number,
        "Where the risk stands",
        styles,
        "Each target's risk score (0–100) and its open findings, highest risk first.",
    )
    story += [_grid(targets, [58 * mm, 31 * mm, CONTENT_WIDTH - 113 * mm, 24 * mm])]

    trend = document["trend"]
    if trend["buckets"]:
        number += 1
        story += _section(
            number,
            "How it developed",
            styles,
            f"{sum(b['new'] for b in trend['buckets'])} findings came in and "
            f"{sum(b['closed'] for b in trend['buckets'])} were closed in this period "
            f"({trend['net_change']:+d} open findings).",
        )
        story += [_trend_chart(trend["buckets"])]

    if document["coverage"]:
        number += 1
        tested = sum(1 for row in document["coverage"] if row["status"] == "tested")
        gaps = sum(1 for row in document["coverage"] if row["status"] == "gap")
        rows = [_head_row(["OWASP category", "Open findings", "Coverage"], styles)]
        for row in document["coverage"]:
            fore, back = COVERAGE_COLOURS.get(row["status"], COVERAGE_COLOURS["out_of_scope"])
            rows.append(
                [
                    Paragraph(f"<b>{_t(row['code'])}</b>  {_t(row['name'])}", styles["cell"]),
                    Paragraph(str(row["open_total"]), styles["cell"]),
                    _pill(row["label"], fore, back, styles, width=26 * mm),
                ]
            )
        story += _section(
            number,
            "What has been tested",
            styles,
            f"{tested} of {len(document['coverage'])} OWASP LLM Top 10 categories are tested; "
            f"{gaps} {'is a gap' if gaps == 1 else 'are gaps'} to close with the next campaigns.",
        )
        story += [_grid(rows, [CONTENT_WIDTH - 62 * mm, 28 * mm, 34 * mm])]

    if document["recommendations"]:
        number += 1
        story += _section(
            number,
            "What to do first",
            styles,
            "The most severe open findings, each with the change that removes it.",
        )
        for one in document["recommendations"]:
            name = _sev(one["severity"])
            mark, text, back = SEVERITY_COLOURS[name]
            source = (
                "AI-generated proposal, reviewed by a person"
                if one["ai_generated"]
                else (f"From the {_t(one.get('source') or 'test definition')}")
            )
            card = Table(
                [
                    [
                        "",
                        [
                            Paragraph(
                                f'<font color="{text}"><b>{name.upper()}</b></font>'
                                '  <font color="#667085">'
                                f"{_t(one['code'])} · {_t(one['target'])}</font>",
                                styles["small"],
                            ),
                            Spacer(1, 2),
                            Paragraph(_t(one["title"]), styles["h3"]),
                            Spacer(1, 3),
                            Paragraph(_t(one["recommendation"]), styles["body"]),
                            Spacer(1, 3),
                            Paragraph(source, styles["small"]),
                        ],
                    ]
                ],
                colWidths=[1.6 * mm, CONTENT_WIDTH - 1.6 * mm],
            )
            card.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (0, 0), colors.HexColor(mark)),
                        ("BACKGROUND", (1, 0), (1, 0), colors.HexColor("#fcfcfd")),
                        ("BOX", (0, 0), (-1, -1), 0.5, LINE),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("LEFTPADDING", (1, 0), (1, 0), 10),
                        ("RIGHTPADDING", (1, 0), (1, 0), 10),
                        ("TOPPADDING", (1, 0), (1, 0), 7),
                        ("BOTTOMPADDING", (1, 0), (1, 0), 8),
                    ]
                )
            )
            story += [KeepTogether([card]), Spacer(1, 6)]

    unconfirmed = _unconfirmed(document, styles, number + 1)
    if unconfirmed:
        number += 1
        story += unconfirmed
    story += _about(document, styles, number + 1)
    return story


# ---------------------------------------------------------------------------- technical


def _verification(verified: dict | None, styles: dict) -> list:
    """UC-8.7, 5c1: the before-and-after comparison of the finding's retest, as the evidence a
    manager puts in front of management or an auditor. Every rate carries its counts (quality
    requirement 2), and the conclusion is the sentence the retest wrote (NFR-4.2).
    """
    if not verified:
        return []
    what = [
        ["Verdict", verified["verdict_label"] or "—"],
        ["Attack success before", verified["attack_success_before"]],
        ["Attack success after", verified["attack_success_after"]],
        [
            "Normal use affected",
            verified["normal_use_affected"]
            + (" · generic examples" if verified["normal_use_generic_set"] else ""),
        ],
    ]
    if verified["risk_before"] is not None and verified["risk_after"] is not None:
        what.append(["Risk score", f"{verified['risk_before']} to {verified['risk_after']}"])
    what.append(
        [
            "What was verified",
            (
                f"Shield Policy v{verified['policy_version']}"
                if verified["policy_version"]
                else "application changes only"
            )
            + (
                f" · {verified['changes_marked']} application "
                + ("change" if verified["changes_marked"] == 1 else "changes")
                if verified["changes_marked"]
                else ""
            )
            + f" · {verified['test']}, {verified['repetitions']} repetitions",
        ]
    )
    rows = [
        [Paragraph(_t(label), styles["cell_head"]), Paragraph(_t(value), styles["cell"])]
        for label, value in what
    ]
    table = Table(rows, colWidths=[42 * mm, CONTENT_WIDTH - 62 * mm])
    table.setStyle(
        TableStyle(
            [
                ("LINEBELOW", (0, 0), (-1, -2), 0.4, colors.HexColor("#d1fadf")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    content = [
        Paragraph(f"<b>Verification</b> · retest {_t(verified['retest'])}", styles["h3"]),
        Spacer(1, 4),
        table,
    ]
    if verified["conclusion"]:
        content += [Spacer(1, 5), Paragraph(_t(verified["conclusion"]), styles["body"])]
    if verified["out_of_date"]:
        content += [
            Spacer(1, 3),
            Paragraph(
                "A rollback has since taken what this retest proved out of the traffic.",
                styles["small"],
            ),
        ]
    return [
        Spacer(1, 6),
        _callout(content, styles, back=colors.HexColor("#f6fef9"), edge=colors.HexColor("#12b76a")),
    ]


def _why(factors: dict | None, styles: dict) -> list:
    """The sentences that explain the finding's severity (impact, exploitability, repeats)."""
    if not factors:
        return []
    sentences = []
    impact = factors.get("impact") or {}
    if impact.get("sentence"):
        sentences.append(("Impact", impact.get("label") or "", impact["sentence"]))
    exploit = factors.get("exploitability") or {}
    if exploit.get("sentences"):
        sentences.append(("Exploitability", "", " ".join(exploit["sentences"])))
    repeat = factors.get("reproducibility") or {}
    if repeat.get("sentence"):
        sentences.append(("Reproducibility", "", repeat["sentence"]))
    if not sentences:
        return []
    rows = [
        [
            Paragraph(_t(name), styles["cell_head"]),
            Paragraph((f"<b>{_t(label)}.</b> " if label else "") + _t(text), styles["cell"]),
        ]
        for name, label, text in sentences
    ]
    table = Table(rows, colWidths=[32 * mm, CONTENT_WIDTH - 32 * mm])
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
            ]
        )
    )
    note = (
        [Paragraph("The severity is provisional until an analyst confirms it.", styles["small"])]
        if factors.get("provisional")
        else []
    )
    return [Spacer(1, 6), Paragraph("Why this severity", styles["h3"]), Spacer(1, 3), table, *note]


def _finding(one: dict, styles: dict) -> list:
    name = _sev(one["severity"])
    mark, text, back = SEVERITY_COLOURS[name]
    title = Table(
        [
            [
                Paragraph(
                    f'<font color="#667085">{_t(one["code"])}</font>&nbsp;&nbsp;{_t(one["title"])}',
                    styles["h2"],
                ),
                _severity_pill(name, styles, width=24 * mm),
            ]
        ],
        colWidths=[CONTENT_WIDTH - 30 * mm, 30 * mm],
    )
    title.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), back),
                ("LINEBEFORE", (0, 0), (0, -1), 3.5, colors.HexColor(mark)),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 9),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    category = f"{one['category']} {one.get('category_name') or ''}".strip()
    if one.get("atlas"):
        category += f" · MITRE ATLAS {', '.join(one['atlas'])}"
    repro = one.get("reproducibility")
    if repro:
        with contextlib.suppress(ValueError):
            repro = f"{float(repro) * 100:.0f} % of attempts"
    pairs = [
        ("Status", _label(one["status"])),
        ("Target", one["target"]),
        ("Component", one["component"]),
        ("Category", category),
        ("Test", one["test"]),
        ("Reproduced", repro or "—"),
        ("First seen", _date(one["first_seen_at"])),
        ("Evidence", f"{one['evidence_count']} records"),
    ]
    cells = [
        [Paragraph(_t(label).upper(), styles["label"]), Paragraph(_t(value), styles["cell"])]
        for label, value in pairs
    ]
    rows = [cells[i] + cells[i + 1] for i in range(0, len(cells), 2)]
    half = CONTENT_WIDTH / 2
    details = Table(rows, colWidths=[24 * mm, half - 24 * mm, 24 * mm, half - 24 * mm])
    details.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4.5),
            ]
        )
    )
    story = [CondPageBreak(70 * mm), KeepTogether([title, Spacer(1, 4), details])]
    story += _why(one.get("severity_factors"), styles)
    if one.get("evidence_note"):
        story += [Spacer(1, 3), Paragraph(_t(one["evidence_note"]), styles["small"])]
    fix = one.get("remediation")
    if fix:
        label = " · AI-generated, approved by a person" if fix["ai_generated"] else ""
        content = [
            Paragraph(
                f"<b>Remediation</b> · version {_t(fix['version'])}, {_t(_label(fix['status']))}"
                f"{label}",
                styles["h3"],
            ),
            Spacer(1, 3),
            Paragraph(_t(fix["summary"]), styles["body"]),
        ]
        for item in fix.get("fixes") or []:
            content.append(
                Paragraph(
                    f"•&nbsp;&nbsp;{_t(item.get('title'))}"
                    + (
                        f' <font color="#667085">({_t(item.get("enforcement"))})</font>'
                        if item.get("enforcement")
                        else ""
                    ),
                    styles["body"],
                )
            )
        story += [Spacer(1, 6), _callout(content, styles)]
    story += _verification(one.get("verification"), styles)
    story += [Spacer(1, 14)]
    return story


def _technical_pdf(document: dict, styles: dict) -> list:
    summary = document["summary"]
    findings = document["findings"]
    by_severity = summary["by_severity"]
    counted = [one for one in findings if not one.get("needs_confirmation")]
    critical_high = (by_severity.get("critical") or 0) + (by_severity.get("high") or 0)
    with_fix = sum(1 for one in counted if one.get("remediation"))
    story = _cover_facts(document, styles)
    story += [
        Paragraph("At a glance", styles["h2"]),
        Spacer(1, 6),
        _kpis(
            [
                (
                    str(summary["findings"]),
                    "Findings counted",
                    "confirmed or judged by rules",
                    "#101828",
                ),
                (
                    str(critical_high),
                    "Critical and high",
                    "to fix first",
                    SEVERITY_COLOURS["critical"][0],
                ),
                (str(with_fix), "With a proposed fix", "remediation drafted", "#2b4fd8"),
                (str(summary["unconfirmed"]), "To confirm", "not counted yet", "#f79009"),
            ],
            styles,
        ),
        Spacer(1, 12),
        Paragraph("Findings by severity", styles["h3"]),
        Spacer(1, 5),
        *_severity_bar(by_severity, styles),
        Spacer(1, 12),
        _callout(
            [
                Paragraph("<b>Summary</b>", styles["h3"]),
                Spacer(1, 3),
                Paragraph(
                    f"{summary['findings']} findings are counted ({_counts(by_severity)}), and "
                    f"{summary['unconfirmed']} still require confirmation. Each finding below "
                    "carries its severity, how it was found, why it is rated as it is and, where "
                    "one exists, its fix and the retest that verified it.",
                    styles["lead"],
                ),
            ],
            styles,
        ),
        NextPageTemplate("body"),
        PageBreak(),
    ]

    index = [_head_row(["Finding", "Title", "Severity", "Status"], styles)]
    for one in counted:
        index.append(
            [
                Paragraph(_t(one["code"]), styles["cell_bold"]),
                Paragraph(_t(one["title"]), styles["cell"]),
                _severity_pill(one["severity"], styles, width=26 * mm),
                Paragraph(_t(_label(one["status"])), styles["cell"]),
            ]
        )
    story += _section(1, "Findings overview", styles, "Every counted finding, most severe first.")
    story += [_grid(index, [18 * mm, CONTENT_WIDTH - 82 * mm, 32 * mm, 32 * mm])]
    story += [CondPageBreak(110 * mm)] + _section(
        2, "Findings in detail", styles, "Each finding with what was found and how to fix it."
    )
    for one in counted:
        story += _finding(one, styles)
    number = 2
    unconfirmed = _unconfirmed(document, styles, number + 1)
    if unconfirmed:
        number += 1
        story += unconfirmed
    story += _about(document, styles, number + 1)
    return story


def to_pdf(document: dict) -> bytes:
    """The report as a PDF: a cover with the key figures, then the numbered sections."""
    styles = _styles()
    buffer = BytesIO()
    doc = BaseDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=24 * mm,
        bottomMargin=20 * mm,
        title=document["report"]["title"],
        subject=f"{document['report']['code']} · Sentra security report",
        author="Sentra",
        creator="Sentra",
    )
    cover, body = _decorations(document, styles)
    cover_frame = Frame(
        MARGIN,
        doc.bottomMargin,
        CONTENT_WIDTH,
        PAGE_HEIGHT - COVER_BAND - 12 * mm - doc.bottomMargin,
        id="cover",
        leftPadding=0,
        rightPadding=0,
        topPadding=0,
        bottomPadding=0,
    )
    body_frame = Frame(
        MARGIN,
        doc.bottomMargin,
        CONTENT_WIDTH,
        PAGE_HEIGHT - doc.topMargin - doc.bottomMargin,
        id="body",
        leftPadding=0,
        rightPadding=0,
        topPadding=0,
        bottomPadding=0,
    )
    doc.addPageTemplates(
        [
            PageTemplate(id="cover", frames=[cover_frame], onPage=cover),
            PageTemplate(id="body", frames=[body_frame], onPage=body),
        ]
    )
    story = (
        _executive_pdf(document, styles)
        if document["report"]["type"] == "executive"
        else _technical_pdf(document, styles)
    )
    doc.build(story, canvasmaker=_numbered_canvas())
    return buffer.getvalue()
