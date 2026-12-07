"""Render an immutable signed clinical-note document as a Vietnamese PDF."""

from __future__ import annotations

import html
import os
import re
import threading
from functools import partial
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import CondPageBreak, LongTable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from src.services.note_document import SignedNoteDocument

PDF_TEMPLATE_VERSION = "6.0"
LOCAL_TIMEZONE = ZoneInfo("Asia/Ho_Chi_Minh")

_INK = colors.black
_DOTTED_PLACEHOLDER = "." * 42
_FONT_LOCK = threading.Lock()
_REGISTERED_FONTS: tuple[str, str] | None = None


class PDFRenderError(RuntimeError):
    pass


def _font_candidates(filename: str) -> list[Path]:
    repo_root = Path(__file__).resolve().parents[2]
    configured = os.getenv("CLINICAL_PDF_FONT_DIR")
    candidates = [repo_root / "assets" / "fonts" / filename]
    if configured:
        candidates.append(Path(configured) / filename)
    candidates.extend(
        [
            Path("/usr/share/fonts/truetype/msttcorefonts") / filename,
            Path("/usr/share/fonts/truetype/liberation2") / filename,
            Path("/usr/share/fonts/truetype/dejavu") / filename,
            Path("/usr/share/fonts/dejavu") / filename,
            Path("C:/Windows/Fonts") / filename,
        ]
    )
    return candidates


def _find_font(*filenames: str) -> Path:
    for filename in filenames:
        for candidate in _font_candidates(filename):
            if candidate.is_file():
                return candidate
    requested = ", ".join(filenames)
    raise PDFRenderError(f"Không tìm thấy font PDF phù hợp ({requested}); đặt CLINICAL_PDF_FONT_DIR")


def _register_fonts() -> tuple[str, str]:
    global _REGISTERED_FONTS
    with _FONT_LOCK:
        if _REGISTERED_FONTS is not None:
            return _REGISTERED_FONTS
        regular_name = "ClinicalTimes"
        bold_name = "ClinicalTimesBold"
        regular_path = _find_font("times.ttf", "Times New Roman.ttf", "LiberationSerif-Regular.ttf", "DejaVuSerif.ttf")
        bold_path = _find_font(
            "timesbd.ttf", "Times New Roman Bold.ttf", "LiberationSerif-Bold.ttf", "DejaVuSerif-Bold.ttf"
        )
        pdfmetrics.registerFont(TTFont(regular_name, str(regular_path)))
        pdfmetrics.registerFont(TTFont(bold_name, str(bold_path)))
        pdfmetrics.registerFontFamily(
            "ClinicalTimes",
            normal=regular_name,
            bold=bold_name,
            italic=regular_name,
            boldItalic=bold_name,
        )
        _REGISTERED_FONTS = (regular_name, bold_name)
        return _REGISTERED_FONTS


def _safe_text(value: str | None, *, empty: str = _DOTTED_PLACEHOLDER) -> str:
    text = (value or "").strip()
    return html.escape(text or empty).replace("\n", "<br/>")


def _format_date(value) -> str:
    return value.strftime("%d/%m/%Y") if value else "." * 12


def _local_datetime(value):
    return value.astimezone(LOCAL_TIMEZONE) if value.tzinfo is not None else value


def _format_datetime(value) -> str:
    return _local_datetime(value).strftime("%d/%m/%Y %H:%M")


def _format_signing_date(value) -> str:
    local_value = _local_datetime(value)
    return f"Ngày {local_value.day:02d} tháng {local_value.month:02d} năm {local_value.year}"


def _age_on(date_of_birth, occurred_at) -> str:
    if date_of_birth is None:
        return "." * 8
    encounter_date = _local_datetime(occurred_at).date()
    age = encounter_date.year - date_of_birth.year
    if (encounter_date.month, encounter_date.day) < (date_of_birth.month, date_of_birth.day):
        age -= 1
    return str(max(age, 0))


def _gender_checkboxes(value: str) -> str:
    standard = "   ".join(
        f"[{'X' if value == code else ' '}] {label}" for code, label in (("male", "Nam"), ("female", "Nữ"))
    )
    return f"{standard}   Khác" if value == "other" else standard


def _format_note_type(value: str) -> str:
    return {
        "initial": "Ghi chú ban đầu",
        "follow_up": "Ghi chú tái khám",
        "addendum": "Ghi chú bổ sung",
        "correction": "Ghi chú đính chính",
    }.get(value, value)


def _diagnosis_text(value: str | None) -> str:
    """Remove a redundant assessment heading without changing clinical prose."""

    lines = [line.strip() for line in (value or "").splitlines() if line.strip()]
    while lines:
        candidate = re.sub(r"^A(?:\s*[.):\-]|\s+)\s*", "", lines[0], flags=re.IGNORECASE)
        marker = candidate.strip(r" *#.:\-").casefold()
        if marker not in {"đánh giá", "assessment"}:
            break
        lines.pop(0)
    return "\n".join(lines)


def _chunk_words(text: str, *, limit: int) -> list[str]:
    chunks: list[str] = []
    current: list[str] = []
    current_length = 0
    for word in text.split():
        added = len(word) + (1 if current else 0)
        if current and current_length + added > limit:
            chunks.append(" ".join(current))
            current = [word]
            current_length = len(word)
        else:
            current.append(word)
            current_length += added
    if current:
        chunks.append(" ".join(current))
    return chunks


def _is_soap_subheading(value: str) -> bool:
    letters = [character for character in value if character.isalpha()]
    return 1 < len(letters) and len(value) <= 80 and value == value.upper()


def _soap_bullet_chunks(value: str | None, *, limit: int = 1100) -> list[str]:
    """Keep uppercase subheadings flush-left and indent only clinical facts."""

    source_lines = [line.strip() for line in (value or "").splitlines() if line.strip()]
    if not source_lines:
        return [f"&nbsp;&nbsp;&nbsp;- {_DOTTED_PLACEHOLDER}"]
    items: list[tuple[str, int]] = []
    for source_line in source_lines:
        chunks = _chunk_words(source_line, limit=limit)
        is_heading = _is_soap_subheading(source_line)
        for index, chunk in enumerate(chunks):
            escaped = html.escape(chunk)
            if is_heading:
                display = f"<b>{escaped}</b>" if index == 0 else escaped
            else:
                prefix = "&nbsp;&nbsp;&nbsp;- " if index == 0 else "&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;"
                display = f"{prefix}{escaped}"
            items.append((display, len(chunk) + 2))

    groups: list[str] = []
    current: list[str] = []
    current_length = 0
    for display, item_length in items:
        added = item_length + (1 if current else 0)
        if current and current_length + added > limit:
            groups.append("<br/>".join(current))
            current = [display]
            current_length = item_length
        else:
            current.append(display)
            current_length += added
    if current:
        groups.append("<br/>".join(current))
    return groups


def _styles(regular_font: str, bold_font: str) -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "brand": ParagraphStyle(
            "ClinicalBrand",
            parent=base["Normal"],
            fontName=bold_font,
            fontSize=12,
            leading=14,
            textColor=_INK,
        ),
        "title": ParagraphStyle(
            "ClinicalTitle",
            parent=base["Title"],
            fontName=bold_font,
            fontSize=15,
            leading=18,
            textColor=_INK,
            alignment=TA_CENTER,
        ),
        "subtitle": ParagraphStyle(
            "ClinicalSubtitle",
            parent=base["Normal"],
            fontName=regular_font,
            fontSize=9,
            leading=11,
            textColor=_INK,
            alignment=TA_CENTER,
        ),
        "section": ParagraphStyle(
            "ClinicalSection",
            parent=base["Heading2"],
            fontName=bold_font,
            fontSize=10,
            leading=13,
            textColor=_INK,
            spaceAfter=0,
        ),
        "body": ParagraphStyle(
            "ClinicalBody",
            parent=base["BodyText"],
            fontName=regular_font,
            fontSize=9.4,
            leading=13,
            textColor=_INK,
            alignment=TA_LEFT,
            splitLongWords=True,
        ),
        "label": ParagraphStyle(
            "ClinicalLabel",
            parent=base["BodyText"],
            fontName=bold_font,
            fontSize=8.5,
            leading=11,
            textColor=_INK,
        ),
        "value": ParagraphStyle(
            "ClinicalValue",
            parent=base["BodyText"],
            fontName=regular_font,
            fontSize=9.2,
            leading=12,
            textColor=_INK,
        ),
        "table_header": ParagraphStyle(
            "ClinicalTableHeader",
            parent=base["BodyText"],
            fontName=bold_font,
            fontSize=9,
            leading=11,
            textColor=_INK,
            alignment=TA_CENTER,
        ),
        "signature_title": ParagraphStyle(
            "ClinicalSignatureTitle",
            parent=base["BodyText"],
            fontName=bold_font,
            fontSize=10,
            leading=13,
            textColor=_INK,
            alignment=TA_CENTER,
        ),
        "signature_name": ParagraphStyle(
            "ClinicalSignatureName",
            parent=base["BodyText"],
            fontName=bold_font,
            fontSize=11,
            leading=14,
            textColor=_INK,
            alignment=TA_CENTER,
        ),
        "small": ParagraphStyle(
            "ClinicalSmall",
            parent=base["BodyText"],
            fontName=regular_font,
            fontSize=8,
            leading=10,
            textColor=_INK,
        ),
        "metadata": ParagraphStyle(
            "ClinicalMetadata",
            parent=base["BodyText"],
            fontName=regular_font,
            fontSize=6.6,
            leading=8,
            textColor=_INK,
        ),
        "small_center": ParagraphStyle(
            "ClinicalSmallCenter",
            parent=base["BodyText"],
            fontName=regular_font,
            fontSize=8,
            leading=10,
            textColor=_INK,
            alignment=TA_CENTER,
        ),
    }


def _document_header(document: SignedNoteDocument, styles: dict[str, ParagraphStyle]) -> Table:
    ids = [
        Paragraph(f"<b>Mã phiếu:</b> {document.note_id}", styles["metadata"]),
        Paragraph(f"<b>Phiên bản:</b> {document.note_version_number}", styles["metadata"]),
        Paragraph(f"<b>Mã khám:</b> {document.encounter.id}", styles["metadata"]),
    ]
    table = Table(
        [
            [Paragraph("Soapy", styles["brand"]), "", ids],
            [
                [
                    Paragraph("PHIẾU GHI CHÚ LÂM SÀNG", styles["title"]),
                    Paragraph("Tóm tắt theo cấu trúc SOAP", styles["subtitle"]),
                ],
                "",
                "",
            ],
        ],
        colWidths=[33 * mm, 84 * mm, 51 * mm],
        hAlign="LEFT",
    )
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("SPAN", (0, 1), (2, 1)),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 1), (-1, 1), 6 * mm),
            ]
        )
    )
    return table


def _patient_fields(document: SignedNoteDocument, styles: dict[str, ParagraphStyle]) -> Table:
    patient = document.patient
    encounter = document.encounter
    rows = [
        [
            Paragraph("Họ và tên người bệnh:", styles["label"]),
            Paragraph(_safe_text(patient.legal_name), styles["value"]),
            Paragraph("Tuổi:", styles["label"]),
            Paragraph(_age_on(patient.date_of_birth, encounter.occurred_at), styles["value"]),
            Paragraph(_gender_checkboxes(patient.gender), styles["value"]),
            "",
        ],
        [
            Paragraph("Mã hồ sơ:", styles["label"]),
            Paragraph(_safe_text(patient.identifier), styles["value"]),
            Paragraph("Ngày sinh:", styles["label"]),
            Paragraph(_format_date(patient.date_of_birth), styles["value"]),
            "",
            "",
        ],
        [
            Paragraph("Khoa:", styles["label"]),
            Paragraph(_DOTTED_PLACEHOLDER[:28], styles["value"]),
            Paragraph("Phòng:", styles["label"]),
            Paragraph(_DOTTED_PLACEHOLDER[:14], styles["value"]),
            Paragraph("Giường:", styles["label"]),
            Paragraph(_DOTTED_PLACEHOLDER[:10], styles["value"]),
        ],
        [
            Paragraph("Loại khám:", styles["label"]),
            Paragraph(_safe_text(encounter.encounter_type), styles["value"]),
            Paragraph("Thời điểm:", styles["label"]),
            Paragraph(_format_datetime(encounter.occurred_at), styles["value"]),
            "",
            "",
        ],
        [
            Paragraph("Loại ghi chú:", styles["label"]),
            Paragraph(_format_note_type(document.note_type), styles["value"]),
            "",
            "",
            "",
            "",
        ],
        [
            Paragraph("Chẩn đoán:", styles["label"]),
            Paragraph(_safe_text(_diagnosis_text(document.soap.assessment)), styles["value"]),
            "",
            "",
            "",
            "",
        ],
        [
            Paragraph("Chẩn đoán phân biệt:", styles["label"]),
            Paragraph(_DOTTED_PLACEHOLDER + "." * 18, styles["value"]),
            "",
            "",
            "",
            "",
        ],
    ]
    table = Table(rows, colWidths=[42 * mm, 48 * mm, 20 * mm, 24 * mm, 17 * mm, 17 * mm], hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("SPAN", (4, 0), (5, 0)),
                ("SPAN", (4, 1), (5, 1)),
                ("SPAN", (3, 3), (5, 3)),
                ("SPAN", (1, 4), (5, 4)),
                ("SPAN", (1, 5), (5, 5)),
                ("SPAN", (1, 6), (5, 6)),
                ("VALIGN", (0, 0), (-1, -1), "BOTTOM"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 1.5 * mm),
                ("TOPPADDING", (0, 0), (-1, -1), 1.1 * mm),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1.1 * mm),
            ]
        )
    )
    return table


def _soap_table(document: SignedNoteDocument, styles: dict[str, ParagraphStyle]) -> LongTable:
    rows: list[list[Paragraph]] = [
        [
            Paragraph("Mục", styles["table_header"]),
            Paragraph("Nội dung ghi chú lâm sàng", styles["table_header"]),
            Paragraph("Ghi chú / Chỉ định", styles["table_header"]),
        ]
    ]
    sections = (
        ("S", "CHỦ QUAN (SUBJECTIVE)", document.soap.subjective),
        ("O", "KHÁCH QUAN (OBJECTIVE)", document.soap.objective),
        ("A", "ĐÁNH GIÁ (ASSESSMENT)", document.soap.assessment),
        ("P", "KẾ HOẠCH (PLAN)", document.soap.plan),
    )
    section_end_rows: list[int] = []
    for letter, title, value in sections:
        for index, chunk in enumerate(_soap_bullet_chunks(value)):
            section_label = f"<b>{letter}</b><br/><font size='6'>{title}</font>" if index == 0 else ""
            rows.append(
                [
                    Paragraph(section_label, styles["table_header"]),
                    Paragraph(chunk, styles["body"]),
                    "",
                ]
            )
        section_end_rows.append(len(rows) - 1)
    table = LongTable(rows, colWidths=[31 * mm, 98 * mm, 39 * mm], repeatRows=1, hAlign="LEFT")
    commands = [
        ("BOX", (0, 0), (-1, -1), 0.8, _INK),
        ("LINEBELOW", (0, 0), (-1, 0), 0.8, _INK),
        ("LINEAFTER", (0, 0), (0, -1), 0.35, _INK),
        ("LINEAFTER", (1, 0), (1, -1), 0.35, _INK),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 2 * mm),
        ("RIGHTPADDING", (0, 0), (-1, -1), 2 * mm),
        ("TOPPADDING", (0, 0), (-1, -1), 2.2 * mm),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2 * mm),
    ]
    commands.extend(("LINEBELOW", (0, row), (-1, row), 0.35, _INK) for row in section_end_rows)
    table.setStyle(TableStyle(commands))
    return table


def _icd_table(document: SignedNoteDocument, styles: dict[str, ParagraphStyle]) -> LongTable:
    rows = [
        [
            Paragraph("STT", styles["table_header"]),
            Paragraph("Mã ICD", styles["table_header"]),
            Paragraph("Mô tả chẩn đoán", styles["table_header"]),
            Paragraph("Hệ mã", styles["table_header"]),
        ]
    ]
    if document.accepted_icd_codes:
        rows.extend(
            [
                Paragraph(str(index), styles["value"]),
                Paragraph(html.escape(item.code), styles["value"]),
                Paragraph(_safe_text(item.description), styles["value"]),
                Paragraph(html.escape(item.coding_system), styles["value"]),
            ]
            for index, item in enumerate(document.accepted_icd_codes, start=1)
        )
    else:
        rows.append(
            [
                Paragraph("1", styles["value"]),
                Paragraph(_DOTTED_PLACEHOLDER[:12], styles["value"]),
                Paragraph(_DOTTED_PLACEHOLDER, styles["value"]),
                Paragraph(_DOTTED_PLACEHOLDER[:12], styles["value"]),
            ]
        )
    table = LongTable(rows, colWidths=[14 * mm, 29 * mm, 96 * mm, 29 * mm], repeatRows=1, hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 0.8, _INK),
                ("INNERGRID", (0, 0), (-1, -1), 0.35, _INK),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("ALIGN", (0, 1), (0, -1), "CENTER"),
                ("LEFTPADDING", (0, 0), (-1, -1), 2 * mm),
                ("RIGHTPADDING", (0, 0), (-1, -1), 2 * mm),
                ("TOPPADDING", (0, 0), (-1, -1), 1.8 * mm),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1.8 * mm),
            ]
        )
    )
    return table


def _signature_block(document: SignedNoteDocument, styles: dict[str, ParagraphStyle]) -> Table:
    signature_details = [
        Paragraph(_format_signing_date(document.attestation.signed_at), styles["small_center"]),
        Paragraph("BÁC SĨ KÝ DUYỆT", styles["signature_title"]),
        Spacer(1, 8 * mm),
        Paragraph("Ký điện tử", styles["small_center"]),
        Spacer(1, 3 * mm),
        Paragraph(_safe_text(document.attestation.signer_display_name), styles["signature_name"]),
    ]
    wrapper = Table([["", signature_details]], colWidths=[82 * mm, 86 * mm], hAlign="LEFT")
    wrapper.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )
    return wrapper


def _draw_page(
    pdf_canvas: canvas.Canvas,
    document_template: SimpleDocTemplate,
    *,
    document: SignedNoteDocument,
    regular_font: str,
) -> None:
    width, _height = A4
    pdf_canvas.saveState()
    pdf_canvas.setTitle(f"Phiếu ghi chú lâm sàng - {document.note_id}")
    pdf_canvas.setAuthor(document.attestation.signer_display_name)
    pdf_canvas.setSubject("Phiếu ghi chú lâm sàng SOAP đã ký duyệt trong hệ thống")
    pdf_canvas.setStrokeColor(_INK)
    pdf_canvas.setLineWidth(0.4)
    pdf_canvas.line(20 * mm, 15 * mm, width - 20 * mm, 15 * mm)
    pdf_canvas.setFont(regular_font, 6.6)
    pdf_canvas.setFillColor(_INK)
    pdf_canvas.drawString(20 * mm, 10.5 * mm, "Tài liệu chứa thông tin sức khỏe - chỉ sử dụng đúng phạm vi được phép.")
    pdf_canvas.drawRightString(width - 20 * mm, 10.5 * mm, f"Trang {document_template.page}")
    pdf_canvas.restoreState()


def render_signed_note_pdf(document: SignedNoteDocument) -> bytes:
    """Return a deterministic, self-contained PDF for a signed snapshot."""

    regular_font, bold_font = _register_fonts()
    styles = _styles(regular_font, bold_font)
    output = BytesIO()
    doc = SimpleDocTemplate(
        output,
        pagesize=A4,
        leftMargin=21 * mm,
        rightMargin=21 * mm,
        topMargin=16 * mm,
        bottomMargin=21 * mm,
        title=f"Phiếu ghi chú lâm sàng - {document.note_id}",
        author=document.attestation.signer_display_name,
    )
    story = [
        _document_header(document, styles),
        Spacer(1, 5 * mm),
        _patient_fields(document, styles),
        Spacer(1, 4 * mm),
        _soap_table(document, styles),
        Spacer(1, 5 * mm),
        CondPageBreak(32 * mm),
        Paragraph("BẢNG MÃ ICD ĐÃ XÁC NHẬN", styles["section"]),
        Spacer(1, 1.5 * mm),
        _icd_table(document, styles),
        Spacer(1, 5 * mm),
        CondPageBreak(48 * mm),
        _signature_block(document, styles),
        Spacer(1, 2 * mm),
        Paragraph(
            "Tên bác sĩ thể hiện thao tác ký duyệt trong ứng dụng; không thay thế chữ ký số hoặc chứng thư số theo quy định.",
            styles["small"],
        ),
    ]
    page_callback = partial(
        _draw_page,
        document=document,
        regular_font=regular_font,
    )
    try:
        doc.build(
            story,
            onFirstPage=page_callback,
            onLaterPages=page_callback,
            canvasmaker=partial(canvas.Canvas, invariant=1),
        )
    except Exception as error:
        raise PDFRenderError(f"Không dựng được PDF note đã ký: {type(error).__name__}") from error
    return output.getvalue()


__all__ = ["PDFRenderError", "PDF_TEMPLATE_VERSION", "render_signed_note_pdf"]
