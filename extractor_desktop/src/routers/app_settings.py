"""API per settings dell'app (API key, backup, info)."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from loguru import logger
from sqlmodel import Session

from src.db.session import get_session
from src.services.app_settings_svc import (
    KEY_LAST_BACKUP_AT,
    get_setting,
    is_api_key_configured,
)
from src.services.backup_svc import create_backup_now, list_backups


router = APIRouter(prefix="/api/app-settings", tags=["app-settings"])


@router.post("/backup-now", response_class=HTMLResponse)
def backup_now(
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    """Esegue un backup immediato. Ritorna toast + lista aggiornata."""
    try:
        path = create_backup_now()
    except Exception as e:
        logger.exception(f"Backup manuale fallito: {e}")
        return _toast_html(request, "error", f"Backup fallito: {e}")

    backups = list_backups()
    table = request.app.state.templates.TemplateResponse(
        "partials/backups_table.html",
        {"request": request, "backups": backups, "oob": True},
    ).body.decode()
    toast = _toast_html(request, "success", f"Backup creato: {path.name}").body.decode()
    return HTMLResponse(table + toast)


@router.get("/backups", response_class=HTMLResponse)
def get_backups(
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    backups = list_backups()
    return request.app.state.templates.TemplateResponse(
        "partials/backups_table.html",
        {"request": request, "backups": backups},
    )


def _toast_html(request: Request, level: str, message: str) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(
        "partials/toast.html",
        {"request": request, "level": level, "message": message},
    )
