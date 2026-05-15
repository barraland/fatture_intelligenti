"""Route che restituiscono pagine HTML complete."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlmodel import Session, select

from src.db.models import (
    Category,
    Invoice,
    InvoiceOrderMatch,
    MatchStatus,
    MatchType,
    ProcessingStatus,
    PurchaseOrder,
)
from src.db.session import get_session
from src.routers.reconcile import get_reconciliation_buckets
from src.services.billing import bucket_counts, get_orders_billing
from src.services.classification import get_leaf_categories


router = APIRouter(tags=["pages"])


def build_category_tree(categories: list[Category]) -> list[dict]:
    """Costruisce un albero ricorsivo a partire dalla lista piatta delle categorie."""
    by_id = {c.id: {"obj": c, "children": []} for c in categories}
    roots: list[dict] = []
    for c in categories:
        node = by_id[c.id]
        if c.parent_id is None:
            roots.append(node)
        else:
            parent = by_id.get(c.parent_id)
            if parent is not None:
                parent["children"].append(node)
    return roots


@router.get("/", response_class=HTMLResponse)
def home(request: Request, session: Session = Depends(get_session)) -> HTMLResponse:
    invoices = session.exec(select(Invoice).order_by(Invoice.uploaded_at.desc())).all()
    any_processing = any(
        inv.processing_status in (ProcessingStatus.UPLOADED, ProcessingStatus.PROCESSING)
        for inv in invoices
    )
    return request.app.state.templates.TemplateResponse(
        "index.html",
        {"request": request, "invoices": invoices, "any_processing": any_processing},
    )


@router.get("/invoice/{invoice_id}", response_class=HTMLResponse)
def invoice_detail(
    invoice_id: int,
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    invoice = session.get(Invoice, invoice_id)
    if invoice is None:
        raise HTTPException(status_code=404, detail="Fattura non trovata")
    # SQLModel lazy-load di invoice.data e invoice.lines avviene qui (session aperta)
    confidence: dict = {}
    if invoice.data and invoice.data.confidence_scores:
        confidence = invoice.data.confidence_scores

    leaves = get_leaf_categories(session)
    # Lookup id→Category per mostrare nome categoria assegnata sulle righe senza
    # bisogno di altre query (le righe hanno solo categoria_id).
    cat_by_id = {c.id: c for c in leaves}

    return request.app.state.templates.TemplateResponse(
        "invoice_detail.html",
        {
            "request": request,
            "invoice": invoice,
            "data": invoice.data,
            "lines": invoice.lines,
            "deadlines": invoice.deadlines,
            "confidence": confidence,
            "leaf_categories": leaves,
            "cat_by_id": cat_by_id,
        },
    )


@router.get("/reconciliation", response_class=HTMLResponse)
def reconciliation_page(
    request: Request,
    bucket: str = "all",
    session: Session = Depends(get_session),
) -> HTMLResponse:
    """Pagina dedicata al matching invoice ↔ PO. Filtri per bucket via query param."""
    buckets = get_reconciliation_buckets(session)

    # Query base: solo invoice estratte
    stmt = select(Invoice).where(Invoice.processing_status == ProcessingStatus.EXTRACTED)

    # Filtri per bucket
    if bucket == "certi":
        invoices = []
        for inv in session.exec(stmt.where(Invoice.match_status == MatchStatus.MATCHED)).all():
            top = inv.matches[0] if inv.matches else None
            if top and (top.confirmed_by_user or top.match_status in (MatchType.AUTO_CERTAIN, MatchType.MANUAL)):
                if top.match_status != MatchType.AUTO_PARTIAL:
                    invoices.append(inv)
    elif bucket == "rivedere":
        invoices = []
        for inv in session.exec(stmt.where(Invoice.match_status == MatchStatus.MATCHED)).all():
            top = inv.matches[0] if inv.matches else None
            if top and not top.confirmed_by_user and top.match_status == MatchType.AUTO_PROBABLE:
                invoices.append(inv)
        invoices += list(session.exec(stmt.where(Invoice.match_status == MatchStatus.AMBIGUOUS)).all())
    elif bucket == "parziali":
        invoices = []
        for inv in session.exec(stmt.where(Invoice.match_status == MatchStatus.MATCHED)).all():
            top = inv.matches[0] if inv.matches else None
            if top and top.match_status == MatchType.AUTO_PARTIAL:
                invoices.append(inv)
    elif bucket == "no_match":
        invoices = list(session.exec(stmt.where(Invoice.match_status == MatchStatus.NO_MATCH)).all())
    elif bucket == "na":
        invoices = list(session.exec(stmt.where(Invoice.match_status == MatchStatus.NA)).all())
    else:  # all
        bucket = "all"
        invoices = list(session.exec(stmt.order_by(Invoice.uploaded_at.desc())).all())

    return request.app.state.templates.TemplateResponse(
        "reconciliation.html",
        {
            "request": request,
            "buckets": buckets,
            "active": bucket,
            "invoices": invoices,
        },
    )


@router.get("/orders", response_class=HTMLResponse)
def orders_page(
    request: Request,
    bucket: str = "all",
    session: Session = Depends(get_session),
) -> HTMLResponse:
    """Pagina ordini con filtro per stato fatturazione."""
    all_pos = list(session.exec(
        select(PurchaseOrder).order_by(PurchaseOrder.data_ordine.desc(), PurchaseOrder.id.desc())
    ).all())
    billing = get_orders_billing(all_pos)
    counts = bucket_counts(billing)

    if bucket not in ("all", "non_fatturato", "parziale", "completo", "sovra_fatturato"):
        bucket = "all"

    if bucket == "all":
        orders = all_pos
    else:
        orders = [po for po in all_pos if billing[po.id]["status"] == bucket]

    return request.app.state.templates.TemplateResponse(
        "orders.html",
        {
            "request": request,
            "orders": orders,
            "billing": billing,
            "counts": counts,
            "active": bucket,
        },
    )


@router.get("/settings", response_class=HTMLResponse)
def settings_page(
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    cats = session.exec(select(Category).order_by(Category.codice)).all()
    tree = build_category_tree(list(cats))
    return request.app.state.templates.TemplateResponse(
        "settings.html",
        {"request": request, "tree": tree, "total": len(cats)},
    )
