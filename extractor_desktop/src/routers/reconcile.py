"""API riconciliazione invoice ↔ purchase_order.

Endpoint:
- POST /api/reconcile/run                            ricomputa tutto
- GET  /api/reconcile/panel/{invoice_id}             side-by-side viewer
- POST /api/reconcile/match/{match_id}/confirm       conferma match esistente
- POST /api/reconcile/match/{match_id}/reject        rifiuta/elimina match
- POST /api/reconcile/invoice/{id}/mark-na           marca come "non applicabile"
- POST /api/reconcile/invoice/{id}/unmark-na         rimuove flag NA + ri-riconcilia
- POST /api/reconcile/invoice/{id}/manual-match      crea match manuale verso PO scelto
- GET  /api/reconcile/search                         ricerca PO per override manuale
"""

from datetime import datetime
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from loguru import logger
from sqlalchemy import or_
from sqlmodel import Session, func, select

from src.db.models import (
    Invoice,
    InvoiceOrderMatch,
    MatchStatus,
    MatchType,
    ProcessingStatus,
    PurchaseOrder,
)
from src.db.session import get_session
from src.services.matching import (
    reconcile_all_pending,
    reconcile_invoice,
    reconcile_lines_for_match,
)


router = APIRouter(prefix="/api/reconcile", tags=["reconcile"])


# -------------------- Helpers --------------------


def get_reconciliation_buckets(session: Session) -> dict[str, int]:
    """Conta le fatture estratte per ogni bucket della pagina riconciliazione.

    Bucket non sono mutuamente esclusivi: `parziali` è un sottoinsieme di `certi`
    (top match auto_partial), ma per la UI è utile vederlo separato. La pagina
    /reconciliation li mostra come chip-filter.
    """
    extracted_q = select(Invoice).where(Invoice.processing_status == ProcessingStatus.EXTRACTED)

    all_count = session.exec(select(func.count(Invoice.id)).where(
        Invoice.processing_status == ProcessingStatus.EXTRACTED
    )).first() or 0

    certi = 0
    rivedere = 0
    parziali = 0
    for inv in session.exec(extracted_q.where(Invoice.match_status == MatchStatus.MATCHED)).all():
        top = inv.matches[0] if inv.matches else None
        if top is None:
            rivedere += 1
            continue
        if top.match_status == MatchType.AUTO_PARTIAL:
            parziali += 1
        elif top.confirmed_by_user or top.match_status in (MatchType.AUTO_CERTAIN, MatchType.MANUAL):
            certi += 1
        else:  # AUTO_PROBABLE
            rivedere += 1

    rivedere += session.exec(select(func.count(Invoice.id)).where(
        Invoice.processing_status == ProcessingStatus.EXTRACTED,
        Invoice.match_status == MatchStatus.AMBIGUOUS,
    )).first() or 0

    no_match = session.exec(select(func.count(Invoice.id)).where(
        Invoice.processing_status == ProcessingStatus.EXTRACTED,
        Invoice.match_status == MatchStatus.NO_MATCH,
    )).first() or 0
    na = session.exec(select(func.count(Invoice.id)).where(
        Invoice.processing_status == ProcessingStatus.EXTRACTED,
        Invoice.match_status == MatchStatus.NA,
    )).first() or 0

    return {
        "all": all_count,
        "certi": certi,
        "rivedere": rivedere,
        "parziali": parziali,
        "no_match": no_match,
        "na": na,
    }


def _render_panel(request: Request, invoice: Invoice, session: Session) -> HTMLResponse:
    """Side-by-side: dati invoice + candidati con line-match dettagliati."""
    # Tutti i match dell'invoice (top per primo)
    matches = list(invoice.matches)  # già ordinati per score DESC via relationship

    # Per il top match, recupero anche le line_matches collegate
    top_match = matches[0] if matches else None
    line_matches_by_pair: dict[tuple[int, int], object] = {}
    if top_match and top_match.purchase_order:
        for inv_line in invoice.lines:
            for lm in inv_line.line_matches:
                if lm.purchase_order_line and lm.purchase_order_line.purchase_order_id == top_match.purchase_order_id:
                    line_matches_by_pair[(inv_line.id, lm.purchase_order_line_id)] = lm

    return request.app.state.templates.TemplateResponse(
        "partials/reconciliation_panel.html",
        {
            "request": request,
            "invoice": invoice,
            "data": invoice.data,
            "matches": matches,
            "top_match": top_match,
            "line_matches_by_pair": line_matches_by_pair,
        },
    )


def _render_counters_oob(request: Request, session: Session) -> str:
    """Ritorna i counter con hx-swap-oob='true' per refresh automatico."""
    buckets = get_reconciliation_buckets(session)
    resp = request.app.state.templates.TemplateResponse(
        "partials/reconciliation_counters.html",
        {"request": request, "buckets": buckets, "active": "_oob_refresh", "oob": True},
    )
    return resp.body.decode()


def _render_row_oob(request: Request, invoice: Invoice) -> str:
    """Ritorna la riga della tabella invoice con OOB per aggiornarla in place."""
    resp = request.app.state.templates.TemplateResponse(
        "partials/reconciliation_row.html",
        {"request": request, "inv": invoice, "oob": True},
    )
    return resp.body.decode()


# -------------------- Endpoint --------------------


@router.post("/run")
def run_reconciliation(session: Session = Depends(get_session)) -> dict:
    return reconcile_all_pending(session)


@router.get("/panel/{invoice_id}", response_class=HTMLResponse)
def get_panel(
    invoice_id: int,
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    invoice = session.get(Invoice, invoice_id)
    if invoice is None:
        raise HTTPException(404)
    return _render_panel(request, invoice, session)


@router.post("/match/{match_id}/confirm", response_class=HTMLResponse)
def confirm_match(
    match_id: int,
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    match = session.get(InvoiceOrderMatch, match_id)
    if match is None:
        raise HTTPException(404, "Match non trovato")

    # Marco questo match come confermato; rimuovo gli altri auto per la stessa invoice
    # (non rimuovo eventuali altri match manual/confirmed)
    for other in list(match.invoice.matches):
        if other.id == match.id:
            continue
        if not other.confirmed_by_user and other.match_status != MatchType.MANUAL:
            session.delete(other)
    match.confirmed_by_user = True
    match.match_status = MatchType.MANUAL
    invoice = match.invoice
    invoice.match_status = MatchStatus.MATCHED
    session.add(match)
    session.add(invoice)
    session.commit()
    session.refresh(invoice)
    logger.info(f"Match {match_id} confermato dall'utente")

    panel = _render_panel(request, invoice, session).body.decode()
    return HTMLResponse(panel + _render_counters_oob(request, session) + _render_row_oob(request, invoice))


@router.post("/match/{match_id}/reject", response_class=HTMLResponse)
def reject_match(
    match_id: int,
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    match = session.get(InvoiceOrderMatch, match_id)
    if match is None:
        raise HTTPException(404, "Match non trovato")
    invoice = match.invoice
    session.delete(match)
    session.commit()
    session.refresh(invoice)

    # Ricomputo lo status invoice in base ai match rimasti
    remaining = list(invoice.matches)
    if any(m.confirmed_by_user for m in remaining):
        invoice.match_status = MatchStatus.MATCHED
    elif remaining:
        # se top score molto alto e unico, è matched; altrimenti ambiguous; sotto soglia, no_match
        top = remaining[0]
        if top.score >= Decimal("70"):
            invoice.match_status = MatchStatus.MATCHED
        else:
            invoice.match_status = MatchStatus.NO_MATCH
    else:
        invoice.match_status = MatchStatus.NO_MATCH
    session.add(invoice)
    session.commit()
    session.refresh(invoice)
    logger.info(f"Match {match_id} rigettato")

    panel = _render_panel(request, invoice, session).body.decode()
    return HTMLResponse(panel + _render_counters_oob(request, session) + _render_row_oob(request, invoice))


@router.post("/invoice/{invoice_id}/mark-na", response_class=HTMLResponse)
def mark_invoice_na(
    invoice_id: int,
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    invoice = session.get(Invoice, invoice_id)
    if invoice is None:
        raise HTTPException(404)
    invoice.match_status = MatchStatus.NA
    invoice.match_marked_na_at = datetime.utcnow()
    # Rimuovo i match auto (preservo eventuali confermati come storico)
    for m in list(invoice.matches):
        if not m.confirmed_by_user:
            session.delete(m)
    session.add(invoice)
    session.commit()
    session.refresh(invoice)
    logger.info(f"Invoice {invoice_id} marcata N/A")
    panel = _render_panel(request, invoice, session).body.decode()
    return HTMLResponse(panel + _render_counters_oob(request, session) + _render_row_oob(request, invoice))


@router.post("/invoice/{invoice_id}/unmark-na", response_class=HTMLResponse)
def unmark_invoice_na(
    invoice_id: int,
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    invoice = session.get(Invoice, invoice_id)
    if invoice is None:
        raise HTTPException(404)
    invoice.match_status = MatchStatus.PENDING
    invoice.match_marked_na_at = None
    session.add(invoice)
    session.commit()
    # ri-riconcilia subito
    pos = list(session.exec(select(PurchaseOrder)).all())
    if pos:
        reconcile_invoice(session, invoice, pos)
    session.commit()
    session.refresh(invoice)
    logger.info(f"Invoice {invoice_id} ripristinata da N/A")
    panel = _render_panel(request, invoice, session).body.decode()
    return HTMLResponse(panel + _render_counters_oob(request, session) + _render_row_oob(request, invoice))


@router.get("/search", response_class=HTMLResponse)
def search_pos(
    request: Request,
    q: str = "",
    invoice_id: int | None = None,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    """Ricerca PO per override manuale. Cerca su numero_ordine, ragione sociale, P.IVA.
    Esclude i PO già matchati per l'invoice indicata."""
    q = (q or "").strip()
    excluded_ids: set[int] = set()
    if invoice_id:
        inv = session.get(Invoice, invoice_id)
        if inv:
            excluded_ids = {m.purchase_order_id for m in inv.matches}

    if len(q) < 2:
        results: list[PurchaseOrder] = []
    else:
        like = f"%{q}%"
        stmt = select(PurchaseOrder).where(
            or_(
                PurchaseOrder.numero_ordine.ilike(like),
                PurchaseOrder.fornitore_ragione_sociale.ilike(like),
                PurchaseOrder.fornitore_piva.ilike(like),
            )
        ).order_by(PurchaseOrder.data_ordine.desc()).limit(20)
        results = [p for p in session.exec(stmt).all() if p.id not in excluded_ids]

    return request.app.state.templates.TemplateResponse(
        "partials/po_search_results.html",
        {"request": request, "results": results, "q": q, "invoice_id": invoice_id},
    )


@router.post("/invoice/{invoice_id}/manual-match", response_class=HTMLResponse)
async def manual_match(
    invoice_id: int,
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    """Crea un match manuale verso un PO scelto dall'utente (override completo)."""
    invoice = session.get(Invoice, invoice_id)
    if invoice is None or invoice.data is None:
        raise HTTPException(404, "Fattura non trovata o non estratta")

    form = await request.form()
    po_id_raw = (form.get("purchase_order_id") or "").strip()
    try:
        po_id = int(po_id_raw)
    except ValueError:
        raise HTTPException(422, "purchase_order_id non valido")
    po = session.get(PurchaseOrder, po_id)
    if po is None:
        raise HTTPException(404, "PO non trovato")

    # Se esiste già un match (es. auto) verso questo PO, lo aggiorno; altrimenti lo creo
    existing = next((m for m in invoice.matches if m.purchase_order_id == po_id), None)
    if existing is None:
        new_match = InvoiceOrderMatch(
            invoice_id=invoice.id,
            purchase_order_id=po.id,
            importo_match=invoice.data.totale_documento or Decimal("0"),
            match_status=MatchType.MANUAL,
            score=Decimal("100.00"),
            confirmed_by_user=True,
        )
        session.add(new_match)
    else:
        existing.confirmed_by_user = True
        existing.match_status = MatchType.MANUAL
        existing.score = Decimal("100.00")
        session.add(existing)

    # Rimuovo altri match auto NON confermati (l'utente ha scelto questo)
    for other in list(invoice.matches):
        if other.purchase_order_id == po_id:
            continue
        if not other.confirmed_by_user and other.match_status != MatchType.MANUAL:
            session.delete(other)

    invoice.match_status = MatchStatus.MATCHED
    session.add(invoice)
    session.commit()
    session.refresh(invoice)

    # Riconcilia anche le righe del PO scelto
    try:
        reconcile_lines_for_match(session, invoice, po)
        session.commit()
    except Exception as e:
        logger.warning(f"line-level dopo manual-match fallito: {e}")

    logger.info(f"Manual match: invoice {invoice_id} → PO {po_id}")

    panel = _render_panel(request, invoice, session).body.decode()
    return HTMLResponse(panel + _render_counters_oob(request, session) + _render_row_oob(request, invoice))
