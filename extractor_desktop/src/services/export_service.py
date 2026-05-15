"""Generazione export Excel multi-sheet."""

from collections import defaultdict
from decimal import Decimal
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet
from sqlmodel import Session, select

from src.db.models import Category, Invoice, ProcessingStatus


HEADER_FONT = Font(bold=True, color="FFFFFF", size=11)
HEADER_FILL = PatternFill(start_color="2563EB", end_color="2563EB", fill_type="solid")
HEADER_ALIGN = Alignment(horizontal="center", vertical="center", wrap_text=True)
TOTAL_FONT = Font(bold=True)
TOTAL_FILL = PatternFill(start_color="F3F4F6", end_color="F3F4F6", fill_type="solid")

FMT_EUR = '#,##0.00 "€"'
FMT_PCT = '0.00 "%"'
FMT_QTY = '#,##0.0000'
FMT_CONF = '0.000'
FMT_DATE = "DD/MM/YYYY"


def _style_header(ws: Worksheet, n_cols: int) -> None:
    for col in range(1, n_cols + 1):
        cell = ws.cell(row=1, column=col)
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = HEADER_ALIGN
    ws.row_dimensions[1].height = 32
    ws.freeze_panes = "A2"


def _set_col_format(ws: Worksheet, col_idx: int, fmt: str) -> None:
    for row in range(2, ws.max_row + 1):
        ws.cell(row=row, column=col_idx).number_format = fmt


def _autofit(
    ws: Worksheet,
    headers: list[str],
    sample_rows: list[list],
    min_width: int = 10,
    max_width: int = 60,
) -> None:
    for col_idx, header in enumerate(headers, start=1):
        max_len = len(str(header))
        for row in sample_rows:
            if col_idx - 1 < len(row):
                v = row[col_idx - 1]
                if v is not None:
                    ln = len(str(v))
                    if ln > max_len:
                        max_len = ln
        width = min(max(max_len + 2, min_width), max_width)
        ws.column_dimensions[get_column_letter(col_idx)].width = width


def _float_or_none(v) -> float | None:
    if v is None:
        return None
    return float(v)


def build_invoices_workbook(
    session: Session,
    invoice_id: int | None = None,
) -> tuple[BytesIO, int]:
    """Genera il workbook in memoria. Ritorna (BytesIO, n_invoices_incluse)."""
    wb = Workbook()

    # Query: solo fatture estratte (le altre non hanno data)
    q = select(Invoice).where(Invoice.processing_status == ProcessingStatus.EXTRACTED)
    if invoice_id is not None:
        q = q.where(Invoice.id == invoice_id)
    invoices = list(session.exec(q.order_by(Invoice.uploaded_at.desc())).all())

    # Lookup categoria id → (codice, nome)
    cat_lookup: dict[int, tuple[str, str]] = {
        c.id: (c.codice, c.nome) for c in session.exec(select(Category)).all()
    }

    _build_sheet_fatture(wb, invoices)
    _build_sheet_scadenze(wb, invoices)
    _build_sheet_righe(wb, invoices, cat_lookup)
    _build_sheet_riepilogo(wb, invoices, cat_lookup)

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return output, len(invoices)


def _build_sheet_fatture(wb: Workbook, invoices: list[Invoice]) -> None:
    ws = wb.active
    ws.title = "Fatture"

    headers = [
        "ID", "File", "Tipo", "Numero", "Data emissione",
        "Prima scadenza", "Ultima scadenza", "N. rate",
        "Emittente", "P.IVA emittente",
        "Destinatario", "P.IVA destinatario",
        "Imponibile", "IVA", "Totale documento",
        "Ritenuta acconto", "Bollo", "Netto a pagare",
        "Modalità pag.", "IBAN",
        "Split", "Reverse", "Forfettario",
        "Note",
    ]
    ws.append(headers)
    _style_header(ws, len(headers))

    rows_data: list[list] = []
    for inv in invoices:
        d = inv.data
        if d is None:
            continue
        dates = sorted(dl.data for dl in inv.deadlines)
        first_due = dates[0] if dates else None
        last_due = dates[-1] if dates else None
        n_rate = len(dates)
        row = [
            inv.id, inv.filename, d.tipo_documento, d.numero,
            d.data_emissione,
            first_due, last_due, n_rate,
            d.emittente_ragione_sociale, d.emittente_partita_iva,
            d.destinatario_ragione_sociale, d.destinatario_partita_iva,
            _float_or_none(d.totale_imponibile),
            _float_or_none(d.totale_iva),
            _float_or_none(d.totale_documento),
            _float_or_none(d.ritenuta_acconto_importo),
            _float_or_none(d.bollo_importo),
            _float_or_none(d.netto_a_pagare),
            d.modalita_pagamento_tipo, d.modalita_pagamento_iban,
            "Sì" if d.split_payment else "No",
            "Sì" if d.reverse_charge else "No",
            "Sì" if d.regime_forfettario else "No",
            d.note,
        ]
        rows_data.append(row)
        ws.append(row)

    # Format colonne monetarie (M-R = 13-18)
    for col in range(13, 19):
        _set_col_format(ws, col, FMT_EUR)
    # Date (E, F, G = 5, 6, 7)
    for col in (5, 6, 7):
        _set_col_format(ws, col, FMT_DATE)

    _autofit(ws, headers, rows_data[:20])


def _build_sheet_scadenze(wb: Workbook, invoices: list[Invoice]) -> None:
    ws = wb.create_sheet("Scadenze")

    headers = [
        "Invoice ID", "Numero fattura", "Emittente",
        "Rata #", "Data", "Importo", "Nota",
    ]
    ws.append(headers)
    _style_header(ws, len(headers))

    rows_data: list[list] = []
    for inv in invoices:
        if inv.data is None:
            continue
        for dl in inv.deadlines:
            row = [
                inv.id, inv.data.numero, inv.data.emittente_ragione_sociale,
                dl.numero, dl.data,
                _float_or_none(dl.importo),
                dl.note,
            ]
            rows_data.append(row)
            ws.append(row)

    _set_col_format(ws, 5, FMT_DATE)
    _set_col_format(ws, 6, FMT_EUR)

    _autofit(ws, headers, rows_data[:20])


def _build_sheet_righe(
    wb: Workbook,
    invoices: list[Invoice],
    cat_lookup: dict[int, tuple[str, str]],
) -> None:
    ws = wb.create_sheet("Righe")

    headers = [
        "Invoice ID", "Numero fattura", "Riga #",
        "Codice", "Titolo", "Descrizione",
        "U.M.", "Quantità", "Prezzo unit.", "Sconto %", "Aliquota IVA %", "Imponibile",
        "Categoria codice", "Categoria nome", "Confidence", "Motivazione",
    ]
    ws.append(headers)
    _style_header(ws, len(headers))

    rows_data: list[list] = []
    for inv in invoices:
        if inv.data is None:
            continue
        for ln in inv.lines:
            cat_code, cat_name = cat_lookup.get(ln.categoria_id, (None, None)) if ln.categoria_id else (None, None)
            row = [
                inv.id, inv.data.numero, ln.riga_numero,
                ln.codice, ln.titolo, ln.descrizione,
                ln.unita_misura,
                _float_or_none(ln.quantita),
                _float_or_none(ln.prezzo_unitario),
                _float_or_none(ln.sconto_percentuale),
                _float_or_none(ln.aliquota_iva),
                _float_or_none(ln.importo_imponibile),
                cat_code, cat_name,
                _float_or_none(ln.categoria_confidence),
                ln.categoria_motivazione,
            ]
            rows_data.append(row)
            ws.append(row)

    # Formatting (qty=8, prezzo=9, sconto=10, iva=11, imp=12, conf=15)
    _set_col_format(ws, 8, FMT_QTY)
    _set_col_format(ws, 9, FMT_EUR)
    _set_col_format(ws, 10, FMT_PCT)
    _set_col_format(ws, 11, FMT_PCT)
    _set_col_format(ws, 12, FMT_EUR)
    _set_col_format(ws, 15, FMT_CONF)

    _autofit(ws, headers, rows_data[:20])


def _build_sheet_riepilogo(
    wb: Workbook,
    invoices: list[Invoice],
    cat_lookup: dict[int, tuple[str, str]],
) -> None:
    ws = wb.create_sheet("Riepilogo categoria")

    headers = ["Categoria codice", "Categoria nome", "Numero righe", "Totale imponibile", "Aliquote IVA usate"]
    ws.append(headers)
    _style_header(ws, len(headers))

    # Aggrego
    agg: dict[int | None, dict] = defaultdict(lambda: {"count": 0, "imponibile": Decimal("0"), "ivas": set()})
    for inv in invoices:
        if inv.data is None:
            continue
        for ln in inv.lines:
            entry = agg[ln.categoria_id]
            entry["count"] += 1
            if ln.importo_imponibile is not None:
                entry["imponibile"] += ln.importo_imponibile
            if ln.aliquota_iva is not None:
                entry["ivas"].add(float(ln.aliquota_iva))

    # Ordino per codice categoria (le non classificate in fondo)
    def sort_key(item):
        cat_id = item[0]
        if cat_id is None:
            return (1, "")
        code, _ = cat_lookup.get(cat_id, ("ZZZ", ""))
        return (0, code)

    rows_data: list[list] = []
    for cat_id, info in sorted(agg.items(), key=sort_key):
        if cat_id is None:
            cat_code, cat_name = "—", "(non classificate)"
        else:
            cat_code, cat_name = cat_lookup.get(cat_id, (str(cat_id), ""))
        iva_str = ", ".join(f"{v:g}%" for v in sorted(info["ivas"]))
        row = [cat_code, cat_name, info["count"], float(info["imponibile"]), iva_str]
        rows_data.append(row)
        ws.append(row)

    _set_col_format(ws, 4, FMT_EUR)

    # Riga totale
    if rows_data:
        total_count = sum(r[2] for r in rows_data)
        total_imp = sum(r[3] for r in rows_data)
        ws.append(["TOTALE", "", total_count, total_imp, ""])
        last_row = ws.max_row
        for col in range(1, len(headers) + 1):
            cell = ws.cell(row=last_row, column=col)
            cell.font = TOTAL_FONT
            cell.fill = TOTAL_FILL
        ws.cell(row=last_row, column=4).number_format = FMT_EUR

    _autofit(ws, headers, rows_data[:20])
