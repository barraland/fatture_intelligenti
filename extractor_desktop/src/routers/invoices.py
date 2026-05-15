"""API per fatture."""

import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from loguru import logger
from sqlmodel import Session, select

from src.config import settings
from src.db.models import Category, Invoice, InvoiceDeadline, InvoiceLine, ProcessingStatus
from src.db.session import get_session
from src.services import worker_pool
from src.services.classification import classify_invoice_lines
from src.services.extraction import process_invoice


# Mappa: nome_campo → "kind" (tipo per la coercion). _opt indica nullable.
EDITABLE_DATA_FIELDS: dict[str, str] = {
    "tipo_documento": "str",
    "numero": "str",
    "data_emissione": "date",
    "emittente_ragione_sociale": "str",
    "emittente_partita_iva": "str_opt",
    "emittente_codice_fiscale": "str_opt",
    "emittente_indirizzo": "str",
    "destinatario_ragione_sociale": "str",
    "destinatario_partita_iva": "str_opt",
    "destinatario_codice_fiscale": "str_opt",
    "destinatario_indirizzo": "str",
    "totale_imponibile": "decimal",
    "totale_iva": "decimal",
    "totale_documento": "decimal",
    "ritenuta_acconto_importo": "decimal_opt",
    "bollo_importo": "decimal_opt",
    "netto_a_pagare": "decimal",
    "note": "str_opt",
    "modalita_pagamento_tipo": "str_opt",
    "modalita_pagamento_iban": "str_opt",
    "modalita_pagamento_causale": "str_opt",
    "split_payment": "bool",
    "reverse_charge": "bool",
    "regime_forfettario": "bool",
}


def _coerce(kind: str, raw: str):
    """Converte una stringa form-encoded nel tipo Python richiesto.
    Solleva ValueError se il valore non è valido."""
    s = (raw or "").strip()
    nullable = kind.endswith("_opt")
    if nullable and s == "":
        return None

    if kind in ("str", "str_opt"):
        return s
    if kind in ("date", "date_opt"):
        return date.fromisoformat(s)
    if kind in ("decimal", "decimal_opt"):
        # Accetto sia virgola che punto come separatore decimale
        s = s.replace(",", ".")
        try:
            return Decimal(s)
        except InvalidOperation as e:
            raise ValueError(f"valore non numerico: {raw!r}") from e
    if kind == "bool":
        return s.lower() in ("true", "1", "on", "yes", "si", "sì")
    return s


router = APIRouter(prefix="/api/invoices", tags=["invoices"])


def _render_table(request: Request, session: Session) -> HTMLResponse:
    """Renderizza il partial completo della tabella (tbody) con polling se serve."""
    invoices = session.exec(select(Invoice).order_by(Invoice.uploaded_at.desc())).all()
    any_processing = any(
        inv.processing_status in (ProcessingStatus.UPLOADED, ProcessingStatus.PROCESSING)
        for inv in invoices
    )
    return request.app.state.templates.TemplateResponse(
        "partials/invoices_table.html",
        {
            "request": request,
            "invoices": invoices,
            "any_processing": any_processing,
        },
    )


def _toast(request: Request, level: str, message: str) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(
        "partials/toast.html",
        {"request": request, "level": level, "message": message},
    )


@router.get("", response_class=HTMLResponse)
def list_invoices_partial(
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    return _render_table(request, session)


@router.post("/upload", response_class=HTMLResponse)
async def upload_invoice(
    request: Request,
    files: list[UploadFile] = File(...),
    session: Session = Depends(get_session),
) -> HTMLResponse:
    """Riceve uno o più PDF, salva su disco, crea record Invoice, lancia il
    processing in background. Risponde con il tbody aggiornato."""
    max_size = settings.max_pdf_size_mb * 1024 * 1024
    errors: list[str] = []
    accepted = 0

    for f in files:
        if not f.filename:
            errors.append("File senza nome ignorato")
            continue
        if not f.filename.lower().endswith(".pdf"):
            errors.append(f"{f.filename}: non è un PDF")
            continue

        content = await f.read()
        if len(content) > max_size:
            errors.append(f"{f.filename}: troppo grande ({len(content) // (1024*1024)} MB > {settings.max_pdf_size_mb} MB)")
            continue
        if len(content) == 0:
            errors.append(f"{f.filename}: file vuoto")
            continue

        # Salva su disco con nome univoco
        uid = uuid.uuid4().hex[:12]
        safe_name = Path(f.filename).name  # protezione path traversal
        dest = settings.uploads_dir / f"{uid}_{safe_name}"
        with open(dest, "wb") as out:
            out.write(content)

        invoice = Invoice(
            filename=safe_name,
            file_path=str(dest),
            processing_status=ProcessingStatus.UPLOADED,
        )
        session.add(invoice)
        session.commit()
        session.refresh(invoice)
        logger.info(f"Upload OK: invoice id={invoice.id} file={safe_name} bytes={len(content)}")

        # Sottometto al worker pool: gira in parallelo agli altri upload
        # senza aspettare il termine della response HTTP.
        worker_pool.submit(process_invoice, invoice.id)
        accepted += 1

    # Costruisco la risposta: tbody aggiornato (replace outerHTML) + eventuali toast OOB
    response = _render_table(request, session)

    if errors or accepted:
        # Aggiungo toast in coda al body della response (HTMX li intercetta come OOB)
        message_parts = []
        if accepted:
            message_parts.append(f"{accepted} fattura/e in elaborazione")
        if errors:
            message_parts.extend(errors)
        level = "warning" if errors else "success"
        toast_html = _toast(request, level, " · ".join(message_parts)).body.decode()
        response_html = response.body.decode() + toast_html
        return HTMLResponse(content=response_html)

    return response


@router.post("/{invoice_id}/reprocess")
async def reprocess_invoice(
    invoice_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    invoice = session.get(Invoice, invoice_id)
    if invoice is None:
        raise HTTPException(status_code=404, detail="Fattura non trovata")
    invoice.processing_status = ProcessingStatus.PROCESSING
    invoice.error_message = None
    session.add(invoice)
    session.commit()
    worker_pool.submit(process_invoice, invoice_id)

    # Se la chiamata viene dalla pagina di dettaglio, refresh full page (più semplice).
    # Altrimenti, ritorno la tabella aggiornata per la home.
    referer = request.headers.get("referer", "")
    if "/invoice/" in referer:
        return Response(status_code=204, headers={"HX-Refresh": "true"})
    return _render_table(request, session)


@router.get("/{invoice_id}/pdf")
def serve_pdf(
    invoice_id: int,
    session: Session = Depends(get_session),
) -> FileResponse:
    """Serve il PDF originale per la preview inline (<embed>)."""
    invoice = session.get(Invoice, invoice_id)
    if invoice is None:
        raise HTTPException(status_code=404)
    path = Path(invoice.file_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail="File PDF non trovato su disco")
    return FileResponse(
        str(path),
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{invoice.filename}"'},
    )


@router.patch("/{invoice_id}/data")
async def update_invoice_data(
    invoice_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    """Aggiorna uno o più campi di InvoiceData. Risposta 204 No Content se tutto ok.
    Lanciato da HTMX su blur/change di ogni input."""
    invoice = session.get(Invoice, invoice_id)
    if invoice is None or invoice.data is None:
        raise HTTPException(status_code=404, detail="Dati fattura non trovati")

    form = await request.form()
    if not form:
        raise HTTPException(status_code=400, detail="Nessun campo da aggiornare")

    for name, value in form.multi_items():
        if name not in EDITABLE_DATA_FIELDS:
            logger.warning(f"PATCH: campo non editabile ignorato: {name}")
            continue
        kind = EDITABLE_DATA_FIELDS[name]
        try:
            coerced = _coerce(kind, value if isinstance(value, str) else "")
        except ValueError as e:
            raise HTTPException(status_code=422, detail=f"{name}: {e}") from e
        setattr(invoice.data, name, coerced)
        logger.debug(f"PATCH invoice {invoice_id}: {name} = {coerced!r}")

    session.add(invoice.data)
    session.commit()
    return Response(status_code=204)


@router.post("/{invoice_id}/classify")
async def classify_invoice(
    invoice_id: int,
    session: Session = Depends(get_session),
):
    """Avvia la classificazione delle righe in background."""
    invoice = session.get(Invoice, invoice_id)
    if invoice is None:
        raise HTTPException(status_code=404, detail="Fattura non trovata")
    if invoice.processing_status != ProcessingStatus.EXTRACTED:
        raise HTTPException(
            status_code=400,
            detail="La fattura deve essere stata estratta prima di poter essere classificata",
        )
    if not invoice.lines:
        raise HTTPException(status_code=400, detail="Nessuna riga da classificare")

    worker_pool.submit(classify_invoice_lines, invoice_id)
    return Response(status_code=204)


@router.patch("/{invoice_id}/lines/{line_id}/category")
async def update_line_category(
    invoice_id: int,
    line_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    """Override manuale della categoria assegnata a una riga.

    Riceve form-encoded `categoria_codice=...` (stringa vuota = rimuovi assegnazione).
    """
    line = session.get(InvoiceLine, line_id)
    if line is None or line.invoice_id != invoice_id:
        raise HTTPException(status_code=404, detail="Riga non trovata")

    form = await request.form()
    cat_code = (form.get("categoria_codice") or "").strip()

    if cat_code == "":
        line.categoria_id = None
        line.categoria_confidence = None
        line.categoria_motivazione = None
    else:
        cat = session.exec(select(Category).where(Category.codice == cat_code)).first()
        if cat is None:
            raise HTTPException(status_code=422, detail=f"Categoria {cat_code!r} inesistente")
        line.categoria_id = cat.id
        line.categoria_confidence = Decimal("1.000")  # override manuale = fiducia massima
        line.categoria_motivazione = "Modifica manuale dell'utente"

    session.add(line)
    session.commit()
    logger.info(f"Line {line_id}: categoria → {cat_code or '(rimossa)'}")
    return Response(status_code=204)


# ----------------------------- Scadenze (deadlines) -----------------------------

EDITABLE_DEADLINE_FIELDS: dict[str, str] = {
    "data": "date",
    "importo": "decimal",
    "note": "str_opt",
}


def _render_deadlines_section(request: Request, invoice: Invoice) -> HTMLResponse:
    """Renderizza l'intera sezione scadenze (per re-render dopo create/delete)."""
    return request.app.state.templates.TemplateResponse(
        "partials/deadlines_section.html",
        {"request": request, "invoice": invoice, "deadlines": invoice.deadlines},
    )


@router.post("/{invoice_id}/deadlines", response_class=HTMLResponse)
async def add_deadline(
    invoice_id: int,
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    """Aggiunge una scadenza vuota (data oggi, importo 0) che l'utente può
    poi editare inline."""
    invoice = session.get(Invoice, invoice_id)
    if invoice is None:
        raise HTTPException(status_code=404, detail="Fattura non trovata")

    from datetime import date as _date
    next_numero = (max((d.numero for d in invoice.deadlines), default=0)) + 1
    dl = InvoiceDeadline(
        invoice_id=invoice_id,
        numero=next_numero,
        data=_date.today(),
        importo=Decimal("0.00"),
        note=None,
    )
    session.add(dl)
    session.commit()
    session.refresh(invoice)
    logger.info(f"Invoice {invoice_id}: nuova scadenza #{next_numero}")
    return _render_deadlines_section(request, invoice)


@router.patch("/{invoice_id}/deadlines/{deadline_id}")
async def update_deadline(
    invoice_id: int,
    deadline_id: int,
    request: Request,
    session: Session = Depends(get_session),
):
    """Update inline di un singolo campo della scadenza."""
    dl = session.get(InvoiceDeadline, deadline_id)
    if dl is None or dl.invoice_id != invoice_id:
        raise HTTPException(status_code=404, detail="Scadenza non trovata")

    form = await request.form()
    if not form:
        raise HTTPException(status_code=400, detail="Nessun campo da aggiornare")

    for name, value in form.multi_items():
        if name not in EDITABLE_DEADLINE_FIELDS:
            continue
        kind = EDITABLE_DEADLINE_FIELDS[name]
        try:
            coerced = _coerce(kind, value if isinstance(value, str) else "")
        except ValueError as e:
            raise HTTPException(status_code=422, detail=f"{name}: {e}") from e
        setattr(dl, name, coerced)

    session.add(dl)
    session.commit()
    return Response(status_code=204)


@router.delete("/{invoice_id}/deadlines/{deadline_id}", response_class=HTMLResponse)
def delete_deadline(
    invoice_id: int,
    deadline_id: int,
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    dl = session.get(InvoiceDeadline, deadline_id)
    if dl is None or dl.invoice_id != invoice_id:
        raise HTTPException(status_code=404, detail="Scadenza non trovata")
    session.delete(dl)
    session.commit()
    invoice = session.get(Invoice, invoice_id)
    return _render_deadlines_section(request, invoice)  # type: ignore[arg-type]


@router.post("/delete-all", response_class=HTMLResponse)
def delete_all_invoices(
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    """Cancella TUTTE le fatture (cascade su data/lines/deadlines/matches) + i PDF dal disco.
    Operazione distruttiva non reversibile."""
    invoices = list(session.exec(select(Invoice)).all())
    n = len(invoices)
    for inv in invoices:
        try:
            Path(inv.file_path).unlink(missing_ok=True)
        except Exception as e:
            logger.warning(f"Impossibile cancellare {inv.file_path}: {e}")
        session.delete(inv)
    session.commit()
    logger.warning(f"DELETE-ALL fatture: eliminate {n} fatture + PDF dal disco")

    table_html = _render_table(request, session).body.decode()
    toast = _toast(request, "warning", f"Eliminate {n} fatture e tutti i dati collegati.").body.decode()
    return HTMLResponse(table_html + toast)


@router.delete("/{invoice_id}", response_class=HTMLResponse)
def delete_invoice(
    invoice_id: int,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    invoice = session.get(Invoice, invoice_id)
    if invoice is None:
        raise HTTPException(status_code=404, detail="Fattura non trovata")
    # Cancello anche il PDF dal disco
    try:
        Path(invoice.file_path).unlink(missing_ok=True)
    except Exception as e:
        logger.warning(f"Impossibile cancellare il file {invoice.file_path}: {e}")
    session.delete(invoice)
    session.commit()
    logger.info(f"Fattura {invoice_id} eliminata")
    # Ritorno empty: HTMX swap="outerHTML" sulla riga la fa sparire
    return HTMLResponse("")
