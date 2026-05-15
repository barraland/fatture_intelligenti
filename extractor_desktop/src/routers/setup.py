"""Pagina di setup iniziale: configurazione API key OpenAI.

L'utente atterra qui al primo avvio (middleware redirect) o esplicitamente
da settings → "Cambia API key". Validazione contro l'endpoint /models
di OpenAI prima del salvataggio.
"""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from loguru import logger
from openai import APIConnectionError, AuthenticationError, OpenAI
from sqlmodel import Session

from src.db.session import get_session
from src.services.app_settings_svc import is_api_key_configured, set_api_key


router = APIRouter(tags=["setup"])


@router.get("/setup", response_class=HTMLResponse)
def setup_page(request: Request) -> HTMLResponse:
    """Schermata di benvenuto: form per la API key.
    Se già configurata, redirect a / (a meno di ?force=1)."""
    if is_api_key_configured() and request.query_params.get("force") != "1":
        return RedirectResponse(url="/", status_code=302)
    return request.app.state.templates.TemplateResponse(
        request,
        "setup.html",
        {"request": request, "already_configured": is_api_key_configured()},
    )


@router.post("/api/setup/validate", response_class=HTMLResponse)
async def validate_and_save(
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    """Verifica la key con una chiamata di test (list models) e la salva."""
    form = await request.form()
    api_key = (form.get("api_key") or "").strip()

    if not api_key:
        return _result_html(request, ok=False, message="Inserisci una API key valida.")

    if not api_key.startswith(("sk-", "sk-proj-")):
        return _result_html(
            request,
            ok=False,
            message="Formato API key non riconosciuto. Le key OpenAI iniziano con 'sk-' o 'sk-proj-'.",
        )

    # Test connettività + autorizzazione: list models
    try:
        client = OpenAI(api_key=api_key, timeout=10.0)
        models = client.models.list()
        # Verifico che la response abbia almeno un model
        first_models = [m.id for m in list(models)[:3]]
        if not first_models:
            return _result_html(
                request,
                ok=False,
                message="API key accettata da OpenAI ma nessun modello disponibile. Account incompleto?",
            )
    except AuthenticationError:
        return _result_html(
            request,
            ok=False,
            message="API key rifiutata da OpenAI (401 Unauthorized). Verifica di averla copiata correttamente.",
        )
    except APIConnectionError as e:
        return _result_html(
            request,
            ok=False,
            message=f"Impossibile contattare OpenAI: {e}. Verifica la tua connessione internet.",
        )
    except Exception as e:
        logger.exception("Errore inatteso validating API key")
        return _result_html(
            request,
            ok=False,
            message=f"Errore inatteso: {e}",
        )

    # Tutto OK: salvo
    set_api_key(api_key)
    logger.info(f"API key configurata. Modelli visibili (top 3): {first_models}")

    # Risposta: redirect HTMX a home + toast successo
    response_html = _result_html(
        request, ok=True, message=f"API key valida! Modelli disponibili: {', '.join(first_models)}"
    )
    response = HTMLResponse(content=response_html.body.decode())
    response.headers["HX-Redirect"] = "/"
    return response


def _result_html(request: Request, ok: bool, message: str) -> HTMLResponse:
    """Snippet HTML per la response inline al form."""
    return request.app.state.templates.TemplateResponse(
        "partials/setup_result.html",
        {"request": request, "ok": ok, "message": message},
    )
