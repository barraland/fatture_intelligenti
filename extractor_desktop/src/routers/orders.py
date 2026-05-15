"""API per ordini di acquisto (header + line items)."""

import uuid
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse
from loguru import logger
from sqlmodel import Session, select

from src.config import settings
from src.db.models import (
    CsvMappingTemplate,
    CsvUpload,
    PoStatus,
    PurchaseOrder,
    PurchaseOrderLine,
)
from src.db.session import get_session
from src.services import worker_pool
from src.services.billing import compute_billing_status
from src.services.csv_import import (
    HEADER_FIELDS,
    LINE_FIELDS,
    headers_signature,
    parse_orders,
    read_csv_preview,
)
from src.services.matching import reconcile_all_pending_bg


router = APIRouter(prefix="/api/orders", tags=["orders"])


def _csv_temp_dir() -> Path:
    return settings.csv_uploads_dir


def _render_orders_table(request: Request, session: Session, oob: bool = False) -> HTMLResponse:
    orders = list(session.exec(
        select(PurchaseOrder).order_by(PurchaseOrder.data_ordine.desc(), PurchaseOrder.id.desc())
    ).all())
    # Calcolo billing per la nuova colonna "Stato fatturazione"
    from src.services.billing import get_orders_billing
    billing = get_orders_billing(orders)
    return request.app.state.templates.TemplateResponse(
        "partials/orders_table.html",
        {"request": request, "orders": orders, "billing": billing, "oob": oob},
    )


def _render_upload_zone(request: Request) -> str:
    return request.app.state.templates.TemplateResponse(
        "partials/orders_upload_zone.html",
        {"request": request},
    ).body.decode()


def _toast(request: Request, level: str, message: str) -> str:
    resp = request.app.state.templates.TemplateResponse(
        "partials/toast.html",
        {"request": request, "level": level, "message": message},
    )
    return resp.body.decode()


@router.get("", response_class=HTMLResponse)
def list_orders_partial(
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    return _render_orders_table(request, session)


@router.post("/upload-csv", response_class=HTMLResponse)
async def upload_csv(
    request: Request,
    file: UploadFile = File(...),
    session: Session = Depends(get_session),
) -> HTMLResponse:
    """Riceve CSV, salva temp, ritorna form di mapping (sezioni header + line).
    Il mapping viene auto-applicato se già esiste un template per quelle colonne."""
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=400, detail="Carica un file .csv")

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="File vuoto")

    try:
        headers, sample, encoding, delimiter = read_csv_preview(content, max_rows=5)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Impossibile leggere CSV: {e}") from e

    if not headers:
        raise HTTPException(status_code=400, detail="CSV senza intestazioni di colonna")

    uid = uuid.uuid4().hex
    temp_path = _csv_temp_dir() / f"{uid}.csv"
    temp_path.write_bytes(content)

    sig = headers_signature(headers)
    template = session.exec(
        select(CsvMappingTemplate).where(CsvMappingTemplate.headers_signature == sig)
    ).first()
    auto_mapping: dict = template.mapping_json if template else {}

    logger.info(
        f"CSV preview: {file.filename} ({len(content)} bytes, enc={encoding}, "
        f"delim={delimiter!r}, {len(headers)} colonne, template={'auto' if template else 'no'})"
    )

    return request.app.state.templates.TemplateResponse(
        "partials/csv_mapping_form.html",
        {
            "request": request,
            "uid": uid,
            "filename": file.filename,
            "headers": headers,
            "sample": sample,
            "encoding": encoding,
            "delimiter": delimiter,
            "header_fields": HEADER_FIELDS,
            "line_fields": LINE_FIELDS,
            "auto_mapping": auto_mapping,
            "auto_template_name": template.name if template else None,
        },
    )


@router.post("/import", response_class=HTMLResponse)
async def import_csv(
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    """Applica il mapping confermato, raggruppa per numero_ordine, inserisce
    PurchaseOrder + PurchaseOrderLine. Trigger riconciliazione in background."""
    form = await request.form()
    uid = (form.get("uid") or "").strip()
    filename = (form.get("filename") or "csv_upload.csv").strip()
    save_template = form.get("save_template") == "on"
    template_name = (form.get("template_name") or "").strip()

    if not uid:
        raise HTTPException(400, "Identificativo upload mancante")

    temp_path = _csv_temp_dir() / f"{uid}.csv"
    if not temp_path.exists():
        raise HTTPException(400, "File temporaneo scaduto, ricarica il CSV")

    # Mapping dal form: copre sia HEADER_FIELDS che LINE_FIELDS (stesso namespace)
    mapping: dict[str, str] = {}
    for field_name in (*HEADER_FIELDS.keys(), *LINE_FIELDS.keys()):
        col = (form.get(f"mapping_{field_name}") or "").strip()
        if col:
            mapping[field_name] = col

    # Validazione campi required
    missing_h = [m["label"] for f, m in HEADER_FIELDS.items() if m["required"] and f not in mapping]
    missing_l = [m["label"] for f, m in LINE_FIELDS.items() if m["required"] and f not in mapping]
    missing = missing_h + missing_l
    if missing:
        raise HTTPException(422, f"Mapping mancante per campi obbligatori: {', '.join(missing)}")

    content = temp_path.read_bytes()
    orders_data, parse_errors = parse_orders(content, mapping)

    if not orders_data:
        msg = "Nessun ordine valido nel CSV."
        if parse_errors:
            msg += " Primi errori: " + " / ".join(parse_errors[:3])
        raise HTTPException(400, msg)

    # CsvUpload tracking
    csv_upload = CsvUpload(
        filename=filename,
        row_count=sum(len(o["lines"]) for o in orders_data),
        mapping_json=mapping,
    )
    session.add(csv_upload)
    session.flush()

    # Template salvato (o aggiornato)
    if save_template and template_name:
        headers, _, _, _ = read_csv_preview(content, max_rows=1)
        sig = headers_signature(headers)
        existing_tpl = session.exec(
            select(CsvMappingTemplate).where(CsvMappingTemplate.headers_signature == sig)
        ).first()
        if existing_tpl:
            existing_tpl.mapping_json = mapping
            existing_tpl.name = template_name
            existing_tpl.last_used_at = datetime.utcnow()
            session.add(existing_tpl)
            session.flush()
            csv_upload.applied_template_id = existing_tpl.id
        else:
            tpl = CsvMappingTemplate(
                name=template_name,
                headers_signature=sig,
                mapping_json=mapping,
            )
            session.add(tpl)
            session.flush()
            csv_upload.applied_template_id = tpl.id

    # Inserimento PO + righe
    stato_lookup = {s.value: s for s in PoStatus}
    n_orders = 0
    n_lines = 0
    for od in orders_data:
        stato_str = (od.get("stato_ordine") or "").lower().strip()
        stato = stato_lookup.get(stato_str, PoStatus.IGNOTO)
        po = PurchaseOrder(
            numero_ordine=od["numero_ordine"],
            data_ordine=od["data_ordine"],
            fornitore_ragione_sociale=od["fornitore_ragione_sociale"],
            fornitore_piva=od.get("fornitore_piva"),
            fornitore_indirizzo=od.get("fornitore_indirizzo"),
            importo_totale=od["importo_totale"],
            stato_ordine=stato,
            riferimento_interno=od.get("riferimento_interno"),
            note=od.get("note_ordine"),
            csv_upload_id=csv_upload.id,
        )
        session.add(po)
        session.flush()  # serve l'id per le righe

        for ln in od["lines"]:
            pol = PurchaseOrderLine(
                purchase_order_id=po.id,
                riga_numero=ln["riga_numero"],
                codice_articolo=ln.get("codice_articolo"),
                descrizione=ln["descrizione"],
                unita_misura=ln.get("unita_misura"),
                quantita=ln["quantita"],
                prezzo_unitario=ln["prezzo_unitario"],
                sconto_percentuale=ln.get("sconto_percentuale"),
                aliquota_iva=ln["aliquota_iva"],
                importo_riga=ln["importo_riga"],
            )
            session.add(pol)
            n_lines += 1

        n_orders += 1

    session.commit()

    try:
        temp_path.unlink()
    except OSError:
        pass

    logger.info(
        f"CSV import OK: {n_orders} PO con {n_lines} righe da {filename} "
        f"({len(parse_errors)} righe scartate)"
    )

    # Trigger riconciliazione automatica
    worker_pool.submit(reconcile_all_pending_bg)

    # Response composta da 3 pezzi:
    #  1. Reset della dropzone (sostituisce #upload-zone-wrap, target principale del form)
    #  2. Tabella ordini aggiornata via OOB-swap su #orders-table-body
    #  3. Toast di conferma via OOB-append su #toast-container
    reset_upload = _render_upload_zone(request)
    table_oob = _render_orders_table(request, session, oob=True).body.decode()
    level = "warning" if parse_errors else "success"
    msg = f"Importati {n_orders} ordini ({n_lines} righe totali) da {filename}. Riconciliazione automatica avviata."
    if parse_errors:
        msg += f" {len(parse_errors)} righe CSV scartate."
    toast = _toast(request, level, msg)
    return HTMLResponse(reset_upload + table_oob + toast)


@router.get("/{order_id}/panel", response_class=HTMLResponse)
def get_order_panel(
    order_id: int,
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    """Side panel dettaglio PO: header + lines + fatture collegate."""
    po = session.get(PurchaseOrder, order_id)
    if po is None:
        raise HTTPException(404)
    billing = compute_billing_status(po)
    return request.app.state.templates.TemplateResponse(
        "partials/order_panel.html",
        {
            "request": request,
            "po": po,
            "billing": billing,
            "matches": list(po.matches),
        },
    )


@router.post("/delete-all", response_class=HTMLResponse)
def delete_all_orders(
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    """Cancella TUTTI gli ordini (cascade su righe + match). Operazione distruttiva."""
    orders = list(session.exec(select(PurchaseOrder)).all())
    n = len(orders)
    for po in orders:
        session.delete(po)
    session.commit()
    logger.warning(f"DELETE-ALL ordini: eliminati {n} PO + righe + match")

    table_html = _render_orders_table(request, session).body.decode()
    toast = _toast(request, "warning", f"Eliminati {n} ordini e tutti i match collegati.")
    return HTMLResponse(table_html + toast)


@router.delete("/{order_id}", response_class=HTMLResponse)
def delete_order(
    order_id: int,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    po = session.get(PurchaseOrder, order_id)
    if po is None:
        raise HTTPException(404, "Ordine non trovato")
    session.delete(po)
    session.commit()
    logger.info(f"Ordine {order_id} eliminato")
    return HTMLResponse("")
