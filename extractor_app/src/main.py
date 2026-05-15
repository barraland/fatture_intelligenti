from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from loguru import logger
from sqlmodel import Session

from src.config import settings
from src.db.seed import seed_categories
from src.db.session import engine
from src.logging_setup import configure_logging
from src.routers import categories, export, invoices, orders, pages, reconcile
from src.services import worker_pool


configure_logging()


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(
        f"Avvio {settings.app_name} "
        f"(modello LLM: {settings.llm_model}, worker pool: {worker_pool.MAX_WORKERS})"
    )
    with Session(engine) as session:
        n = seed_categories(session)
        if n:
            logger.info(f"Seed iniziale: inserite {n} categorie")
    yield
    logger.info(f"Arresto {settings.app_name}")
    worker_pool.shutdown(wait=False)


app = FastAPI(title=settings.app_name, lifespan=lifespan)

# Static + templates
app.mount(
    "/static",
    StaticFiles(directory=str(settings.project_root / "static")),
    name="static",
)
templates = Jinja2Templates(directory=str(settings.project_root / "templates"))
# Esposto come attributo dell'app: i router lo recuperano via request.app.state.templates
app.state.templates = templates

# Routers
app.include_router(pages.router)
app.include_router(invoices.router)
app.include_router(categories.router)
app.include_router(export.router)
app.include_router(orders.router)
app.include_router(reconcile.router)


@app.get("/healthz")
def healthz() -> dict:
    return {"status": "ok", "app": settings.app_name, "model": settings.llm_model}
