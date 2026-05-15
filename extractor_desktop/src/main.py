from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from loguru import logger
from sqlmodel import Session

from src.config import ensure_user_dirs, settings
from src.db.seed import seed_categories
from src.db.session import engine
from src.logging_setup import configure_logging
from src.routers import (
    app_settings,
    categories,
    export,
    invoices,
    orders,
    pages,
    reconcile,
    setup as setup_router,
)
from src.services import backup_svc, worker_pool
from src.services.app_settings_svc import is_api_key_configured


configure_logging()


class CompatJinja2Templates(Jinja2Templates):
    """Jinja2Templates retro-compatibile sulla signature di TemplateResponse.

    Le versioni recenti di Starlette richiedono `TemplateResponse(request, name, context)`
    e hanno rimosso il supporto alla vecchia `TemplateResponse(name, context)`.
    Il codebase (condiviso con la versione web) usa la vecchia ovunque (~40 punti).
    Questo shim normalizza sempre alla nuova signature, così funziona su qualsiasi
    versione di Starlette senza toccare tutte le chiamate.
    """

    def TemplateResponse(self, *args: Any, **kwargs: Any):  # type: ignore[override]
        # Vecchia signature: il primo arg posizionale è il nome template (str)
        if args and isinstance(args[0], str):
            name = args[0]
            context = args[1] if len(args) > 1 else kwargs.pop("context", None)
            context = context or {}
            request = context.get("request")
            if request is None:
                raise ValueError('Il context di TemplateResponse deve includere la chiave "request"')
            extra = args[2:]
            return super().TemplateResponse(request, name, context, *extra, **kwargs)
        # Nuova signature (request, name, ...) o solo-kwargs: passthrough
        return super().TemplateResponse(*args, **kwargs)


@asynccontextmanager
async def lifespan(app: FastAPI):
    ensure_user_dirs()
    logger.info(
        f"Avvio {settings.app_name} "
        f"(modello LLM: {settings.llm_model}, worker pool: {worker_pool.MAX_WORKERS})"
    )
    logger.info(f"DB: {settings.db_path}")
    logger.info(f"Logs: {settings.log_dir}")
    logger.info(f"Backups: {settings.backup_dir}")

    with Session(engine) as session:
        n = seed_categories(session)
        if n:
            logger.info(f"Seed iniziale: inserite {n} categorie")

    if not is_api_key_configured():
        logger.warning("API key OpenAI non configurata: il primo accesso reindirizza a /setup")

    # Backup scheduler (interval default 24h, no backup immediato per non rallentare boot)
    backup_svc.start_scheduler(interval_hours=24, run_immediately=False)

    yield
    logger.info(f"Arresto {settings.app_name}")
    backup_svc.stop_scheduler()
    worker_pool.shutdown(wait=False)


app = FastAPI(title=settings.app_name, lifespan=lifespan)


# Middleware: se API key non configurata, qualsiasi richiesta a una pagina HTML
# (esclusi /setup, /static, /api/setup/*, /healthz) viene reindirizzata a /setup.
# Le richieste HTMX (con header HX-Request) ricevono HX-Redirect.
_BYPASS_PATHS = (
    "/setup",
    "/static",
    "/api/setup",
    "/healthz",
    "/openapi.json",
    "/docs",
    "/redoc",
    "/favicon.ico",
)


@app.middleware("http")
async def require_api_key_middleware(request: Request, call_next):
    path = request.url.path
    if any(path == p or path.startswith(p + "/") or path.startswith(p) for p in _BYPASS_PATHS):
        return await call_next(request)
    if is_api_key_configured():
        return await call_next(request)
    # API key mancante: redirect a /setup
    if request.headers.get("HX-Request") == "true":
        resp = RedirectResponse(url="/setup", status_code=204)
        resp.headers["HX-Redirect"] = "/setup"
        return resp
    return RedirectResponse(url="/setup", status_code=302)


# Static + templates
app.mount(
    "/static",
    StaticFiles(directory=str(settings.project_root / "static")),
    name="static",
)
templates = CompatJinja2Templates(directory=str(settings.project_root / "templates"))
app.state.templates = templates

# Routers
app.include_router(setup_router.router)  # PRIMA così middleware non lo blocca
app.include_router(pages.router)
app.include_router(invoices.router)
app.include_router(categories.router)
app.include_router(export.router)
app.include_router(orders.router)
app.include_router(reconcile.router)
app.include_router(app_settings.router)


@app.get("/healthz")
def healthz() -> dict:
    return {
        "status": "ok",
        "app": settings.app_name,
        "model": settings.llm_model,
        "api_key_configured": is_api_key_configured(),
    }
