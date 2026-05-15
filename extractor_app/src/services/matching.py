"""Algoritmo di matching invoice ↔ purchase_order.

Header-level (sempre attivo):
- Fornitore: max 50 pts (P.IVA esatta = pieno; fuzzy ragione sociale altrimenti)
- Importo: max 30 pts (entro ±tolerance = pieno; oltre = decadimento lineare)
- Data: max 20 pts (decadimento lineare entro finestra mesi)
- Override "match diretto" → 100 se il numero PO è citato in riferimento_ordine,
  note o causale della fattura

Line-level (eseguito DOPO l'header match, per ogni PO matchato sopra una soglia):
- Per ogni invoice_line cerca la PO line più simile (fuzzy descrizione + tolleranze
  numeriche su quantità e prezzo)

Parametri hardcoded (Step 7 li sposta in DB).
"""

from dataclasses import dataclass
from decimal import Decimal

from loguru import logger
from rapidfuzz import fuzz
from sqlmodel import Session, select

from src.db.models import (
    Invoice,
    InvoiceData,
    InvoiceLine,
    InvoiceLineOrderLineMatch,
    InvoiceOrderMatch,
    LineMatchType,
    MatchStatus,
    MatchType,
    ProcessingStatus,
    PurchaseOrder,
    PurchaseOrderLine,
)
from src.db.session import engine


# -------------------- Parametri matching header-level --------------------

TOLERANCE_PCT = Decimal("2.0")
DATE_WINDOW_MONTHS = 24
SCORE_CERTO = Decimal("90")
SCORE_PROBABILE = Decimal("70")
SCORE_MIN = Decimal("50")
PARTIAL_FACTOR = Decimal("0.5")
AMBIGUOUS_DIFF = Decimal("5")

W_SUPPLIER = Decimal("50")
W_AMOUNT = Decimal("30")
W_DATE = Decimal("20")

FUZZY_MIN = 60

# -------------------- Parametri matching line-level --------------------

LINE_FUZZY_MIN = 50          # sotto questo, salto
LINE_QTY_TOLERANCE = Decimal("0.05")     # ±5% quantità
LINE_PRICE_TOLERANCE = Decimal("0.05")   # ±5% prezzo
LINE_W_DESC = Decimal("60")
LINE_W_QTY = Decimal("20")
LINE_W_PRICE = Decimal("20")


# ==================================================================
# HEADER-LEVEL MATCHING
# ==================================================================


@dataclass
class Candidate:
    po: PurchaseOrder
    score: Decimal
    supplier_pts: Decimal
    amount_pts: Decimal
    date_pts: Decimal
    is_partial: bool
    is_direct_reference: bool


def _normalize_company(s: str | None) -> str:
    if not s:
        return ""
    s = s.lower()
    for stop in [
        "s.r.l.", "srl", "s.p.a.", "spa", "s.a.s.", "sas", "s.n.c.", "snc",
        "studio", "ditta individuale", "soc. coop.", "soc.coop.",
        "&", "+", ".", ",", "-", "  ",
    ]:
        s = s.replace(stop, " ")
    return " ".join(s.split())


def _supplier_score(invoice_data: InvoiceData, po: PurchaseOrder) -> Decimal:
    if (
        invoice_data.emittente_partita_iva
        and po.fornitore_piva
        and invoice_data.emittente_partita_iva.strip() == po.fornitore_piva.strip()
    ):
        return W_SUPPLIER

    inv_name = _normalize_company(invoice_data.emittente_ragione_sociale)
    po_name = _normalize_company(po.fornitore_ragione_sociale)
    if not inv_name or not po_name:
        return Decimal("0")
    ratio = fuzz.token_set_ratio(inv_name, po_name)
    if ratio < FUZZY_MIN:
        return Decimal("0")
    return (Decimal(str(ratio)) / Decimal("100") * W_SUPPLIER).quantize(Decimal("0.01"))


def _amount_score(invoice_data: InvoiceData, po: PurchaseOrder) -> tuple[Decimal, bool, Decimal]:
    """Ritorna (score, is_partial, best_matching_invoice_amount)."""
    po_amount = po.importo_totale
    if not po_amount or po_amount <= 0:
        return Decimal("0"), False, Decimal("0")

    candidates = [
        (invoice_data.totale_imponibile, "imponibile"),
        (invoice_data.totale_documento, "documento"),
        (invoice_data.netto_a_pagare, "netto"),
    ]
    candidates = [(c, n) for c, n in candidates if c is not None and c > 0]
    if not candidates:
        return Decimal("0"), False, Decimal("0")

    best_amount = Decimal("0")
    best_diff_pct = Decimal("999")
    for amount, _ in candidates:
        diff = abs(amount - po_amount) / po_amount
        if diff < best_diff_pct:
            best_diff_pct = diff
            best_amount = amount

    tolerance = TOLERANCE_PCT / Decimal("100")
    score = Decimal("0")
    if best_diff_pct <= tolerance:
        score = W_AMOUNT * (Decimal("1") - best_diff_pct / tolerance / Decimal("2"))
    elif best_diff_pct <= tolerance * Decimal("5"):
        score = W_AMOUNT * Decimal("0.5") * (
            Decimal("1") - (best_diff_pct - tolerance) / (tolerance * Decimal("4"))
        )
        if score < 0:
            score = Decimal("0")

    invoice_main = max(c for c, _ in candidates)
    is_partial = invoice_main < po_amount * PARTIAL_FACTOR

    return score.quantize(Decimal("0.01")), is_partial, best_amount


def _date_score(invoice_data: InvoiceData, po: PurchaseOrder) -> Decimal:
    window_days = DATE_WINDOW_MONTHS * 30
    delta = (invoice_data.data_emissione - po.data_ordine).days
    if delta < 0:
        if delta < -7:
            return Decimal("0")
        return W_DATE * Decimal("0.5")
    if delta > window_days:
        return Decimal("0")
    return (W_DATE * (Decimal("1") - Decimal(delta) / Decimal(window_days))).quantize(Decimal("0.01"))


def _direct_reference_match(invoice_data: InvoiceData, po: PurchaseOrder) -> bool:
    po_num = po.numero_ordine.strip() if po.numero_ordine else ""
    if not po_num:
        return False
    ref = invoice_data.riferimento_ordine
    if ref:
        ref_clean = ref.strip()
        if po_num == ref_clean or po_num in ref_clean or ref_clean in po_num:
            return True
    for haystack in (invoice_data.note, invoice_data.modalita_pagamento_causale):
        if haystack and po_num in haystack:
            return True
    return False


def compute_candidates(invoice: Invoice, pos: list[PurchaseOrder]) -> list[Candidate]:
    if not invoice.data:
        return []

    window_days = DATE_WINDOW_MONTHS * 30
    candidates: list[Candidate] = []
    for po in pos:
        delta = (invoice.data.data_emissione - po.data_ordine).days
        if delta > window_days or delta < -7:
            continue

        if _direct_reference_match(invoice.data, po):
            candidates.append(Candidate(
                po=po, score=Decimal("100.00"),
                supplier_pts=Decimal("0"), amount_pts=Decimal("0"), date_pts=Decimal("0"),
                is_partial=False, is_direct_reference=True,
            ))
            continue

        sup = _supplier_score(invoice.data, po)
        amt, is_partial, _best = _amount_score(invoice.data, po)
        dt = _date_score(invoice.data, po)
        total = sup + amt + dt
        if total >= SCORE_MIN:
            candidates.append(Candidate(
                po=po, score=total.quantize(Decimal("0.01")),
                supplier_pts=sup, amount_pts=amt, date_pts=dt,
                is_partial=is_partial, is_direct_reference=False,
            ))

    candidates.sort(key=lambda c: c.score, reverse=True)
    return candidates


def classify_invoice(candidates: list[Candidate]) -> MatchStatus:
    if not candidates:
        return MatchStatus.NO_MATCH
    top = candidates[0]
    if len(candidates) >= 2 and (top.score - candidates[1].score) < AMBIGUOUS_DIFF:
        if top.score >= SCORE_PROBABILE:
            return MatchStatus.AMBIGUOUS
    if top.score >= SCORE_PROBABILE:
        return MatchStatus.MATCHED
    return MatchStatus.NO_MATCH


def _candidate_match_type(cand: Candidate) -> MatchType:
    """Mappa Candidate → MatchType per InvoiceOrderMatch.match_status."""
    if cand.is_direct_reference:
        return MatchType.AUTO_CERTAIN
    if cand.is_partial:
        return MatchType.AUTO_PARTIAL
    if cand.score >= SCORE_CERTO:
        return MatchType.AUTO_CERTAIN
    return MatchType.AUTO_PROBABLE


def _compute_importo_match(invoice_data: InvoiceData, po: PurchaseOrder) -> Decimal:
    """Importo della fattura imputato al PO. Per match 1:1 usa il valore più vicino al PO."""
    _score, _is_partial, best_amount = _amount_score(invoice_data, po)
    if best_amount > 0:
        return best_amount
    # Fallback: usa il totale documento, o 0
    return invoice_data.totale_documento or Decimal("0")


def reconcile_invoice(
    session: Session,
    invoice: Invoice,
    pos: list[PurchaseOrder],
) -> MatchStatus:
    """Header-level reconcile + line-level su tutti i match salvati."""
    if invoice.match_status == MatchStatus.NA:
        return MatchStatus.NA
    if invoice.processing_status != ProcessingStatus.EXTRACTED or invoice.data is None:
        return invoice.match_status

    # Cancello match automatici precedenti (preservo i manual/confermati)
    for old in list(invoice.matches):
        if not old.confirmed_by_user and old.match_status != MatchType.MANUAL:
            # cancello anche le line_matches collegate (cascade via FK lato DB? meglio esplicito)
            session.delete(old)
    session.flush()

    candidates = compute_candidates(invoice, pos)

    # Salvo top-5 candidati come InvoiceOrderMatch
    for cand in candidates[:5]:
        m = InvoiceOrderMatch(
            invoice_id=invoice.id,
            purchase_order_id=cand.po.id,
            importo_match=_compute_importo_match(invoice.data, cand.po),
            match_status=_candidate_match_type(cand),
            score=cand.score,
            confirmed_by_user=False,
        )
        session.add(m)
    session.flush()

    # Line-level matching: solo per i match con score sopra SCORE_PROBABILE
    for cand in candidates[:5]:
        if cand.score < SCORE_PROBABILE and not cand.is_direct_reference:
            continue
        try:
            reconcile_lines_for_match(session, invoice, cand.po)
        except Exception as e:
            logger.warning(f"Line-level match invoice {invoice.id} ↔ PO {cand.po.id} fallito: {e}")

    confirmed = [m for m in invoice.matches if m.confirmed_by_user]
    new_status = MatchStatus.MATCHED if confirmed else classify_invoice(candidates)
    invoice.match_status = new_status
    session.add(invoice)
    return new_status


def reconcile_all_pending(session: Session) -> dict:
    pos = list(session.exec(select(PurchaseOrder)).all())
    invoices = list(session.exec(
        select(Invoice).where(Invoice.processing_status == ProcessingStatus.EXTRACTED)
    ).all())

    counters = {"matched": 0, "ambiguous": 0, "no_match": 0, "na": 0}
    if not pos:
        for inv in invoices:
            if inv.match_status == MatchStatus.NA:
                counters["na"] += 1
                continue
            inv.match_status = MatchStatus.NO_MATCH
            session.add(inv)
            counters["no_match"] += 1
        session.commit()
        return {"checked": len(invoices), "po_count": 0, "counters": counters}

    for inv in invoices:
        if inv.match_status == MatchStatus.NA:
            counters["na"] += 1
            continue
        status = reconcile_invoice(session, inv, pos)
        if status == MatchStatus.MATCHED:
            counters["matched"] += 1
        elif status == MatchStatus.AMBIGUOUS:
            counters["ambiguous"] += 1
        else:
            counters["no_match"] += 1

    session.commit()
    logger.info(
        f"Reconcile: {len(invoices)} invoice vs {len(pos)} PO → "
        f"matched={counters['matched']} ambig={counters['ambiguous']} "
        f"no_match={counters['no_match']} na={counters['na']}"
    )
    return {"checked": len(invoices), "po_count": len(pos), "counters": counters}


# ==================================================================
# LINE-LEVEL MATCHING (v1.5)
# ==================================================================


def _line_score(
    inv_line: InvoiceLine,
    po_line: PurchaseOrderLine,
) -> tuple[Decimal, LineMatchType]:
    """Calcola score 0-100 di un singolo abbinamento line↔line + tipo.

    Pesi: descrizione 60, quantità 20, prezzo 20.
    """
    # Descrizione: fuzzy su titolo+descrizione invoice vs descrizione PO line
    inv_desc = " ".join(filter(None, [inv_line.titolo, inv_line.descrizione]))
    po_desc = po_line.descrizione or ""
    if not inv_desc or not po_desc:
        desc_ratio = 0
    else:
        desc_ratio = fuzz.token_set_ratio(inv_desc.lower(), po_desc.lower())

    if desc_ratio < LINE_FUZZY_MIN:
        return Decimal("0"), LineMatchType.FUZZY_DESCRIPTION
    desc_pts = (Decimal(desc_ratio) / Decimal("100") * LINE_W_DESC).quantize(Decimal("0.01"))

    # Quantità
    qty_pts = Decimal("0")
    qty_ok = False
    if inv_line.quantita and po_line.quantita and po_line.quantita > 0:
        qty_diff = abs(inv_line.quantita - po_line.quantita) / po_line.quantita
        if qty_diff <= LINE_QTY_TOLERANCE:
            qty_pts = LINE_W_QTY * (Decimal("1") - qty_diff / LINE_QTY_TOLERANCE / Decimal("2"))
            qty_ok = True
        elif qty_diff <= LINE_QTY_TOLERANCE * Decimal("3"):
            qty_pts = LINE_W_QTY * Decimal("0.5")
        qty_pts = qty_pts.quantize(Decimal("0.01"))

    # Prezzo
    price_pts = Decimal("0")
    price_ok = False
    if inv_line.prezzo_unitario and po_line.prezzo_unitario and po_line.prezzo_unitario > 0:
        price_diff = abs(inv_line.prezzo_unitario - po_line.prezzo_unitario) / po_line.prezzo_unitario
        if price_diff <= LINE_PRICE_TOLERANCE:
            price_pts = LINE_W_PRICE * (Decimal("1") - price_diff / LINE_PRICE_TOLERANCE / Decimal("2"))
            price_ok = True
        elif price_diff <= LINE_PRICE_TOLERANCE * Decimal("3"):
            price_pts = LINE_W_PRICE * Decimal("0.5")
        price_pts = price_pts.quantize(Decimal("0.01"))

    total = (desc_pts + qty_pts + price_pts).quantize(Decimal("0.01"))

    # Tipo del match
    if qty_ok and price_ok and desc_ratio >= 85:
        mtype = LineMatchType.EXACT
    elif not qty_ok and price_ok:
        mtype = LineMatchType.PARTIAL_QTY
    elif qty_ok and not price_ok:
        mtype = LineMatchType.PARTIAL_PRICE
    else:
        mtype = LineMatchType.FUZZY_DESCRIPTION

    return total, mtype


def reconcile_lines_for_match(
    session: Session,
    invoice: Invoice,
    po: PurchaseOrder,
) -> int:
    """Per ogni invoice_line cerca la PO line migliore. Salva solo se score > SCORE_MIN.

    Ritorna numero di match line-level creati.
    """
    if not invoice.lines or not po.lines:
        return 0

    # Cancello eventuali line_matches precedenti tra queste righe specifiche
    for inv_line in invoice.lines:
        for old in list(inv_line.line_matches):
            if old.purchase_order_line and old.purchase_order_line.purchase_order_id == po.id:
                session.delete(old)
    session.flush()

    created = 0
    for inv_line in invoice.lines:
        best_score = Decimal("0")
        best_po_line = None
        best_type = LineMatchType.FUZZY_DESCRIPTION
        for po_line in po.lines:
            score, mtype = _line_score(inv_line, po_line)
            if score > best_score:
                best_score = score
                best_po_line = po_line
                best_type = mtype
        if best_po_line is not None and best_score >= SCORE_MIN:
            lm = InvoiceLineOrderLineMatch(
                invoice_line_id=inv_line.id,
                purchase_order_line_id=best_po_line.id,
                match_type=best_type,
                score=best_score,
            )
            session.add(lm)
            created += 1

    return created


# ==================================================================
# Wrappers per worker_pool (con session propria)
# ==================================================================


def reconcile_single_invoice_bg(invoice_id: int) -> None:
    with Session(engine) as session:
        invoice = session.get(Invoice, invoice_id)
        if not invoice:
            return
        pos = list(session.exec(select(PurchaseOrder)).all())
        if not pos:
            invoice.match_status = MatchStatus.NO_MATCH
            session.add(invoice)
            session.commit()
            return
        reconcile_invoice(session, invoice, pos)
        session.commit()


def reconcile_all_pending_bg() -> dict:
    with Session(engine) as session:
        return reconcile_all_pending(session)
