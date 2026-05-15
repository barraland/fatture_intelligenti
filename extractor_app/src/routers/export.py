"""API export Excel."""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from loguru import logger
from sqlmodel import Session

from src.db.models import Invoice
from src.db.session import get_session
from src.services.export_service import build_invoices_workbook


router = APIRouter(prefix="/api/export", tags=["export"])

XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@router.post("/excel")
@router.get("/excel")  # supporto anche GET per consentire bookmark/link
def export_excel(
    invoice_id: int | None = None,
    session: Session = Depends(get_session),
) -> Response:
    """Genera un workbook Excel multi-sheet.

    - Senza `invoice_id`: esporta TUTTE le fatture estratte
    - Con `invoice_id`: esporta solo quella specifica
    """
    if invoice_id is not None:
        if session.get(Invoice, invoice_id) is None:
            raise HTTPException(404, "Fattura non trovata")

    output, n_invoices = build_invoices_workbook(session, invoice_id=invoice_id)

    if invoice_id:
        filename = f"fattura_{invoice_id}.xlsx"
    else:
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"fatture_export_{ts}.xlsx"

    logger.info(f"Export Excel generato: {filename} ({n_invoices} fatture)")

    return Response(
        content=output.getvalue(),
        media_type=XLSX_MIME,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
