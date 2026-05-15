"""Pool di thread per processing parallelo delle fatture.

Ogni `process_invoice` impiega ~30s di chiamata HTTP a OpenAI (I/O-bound):
con un solo worker, N fatture caricate insieme verrebbero processate in
sequenza (N×30s). Con questo pool, vengono processate in parallelo.

Non usiamo asyncio perché la OpenAI SDK qui è in modalità sync e tutta la
pipeline (pdfplumber, SQLAlchemy session) è sincrona. Un ThreadPoolExecutor
è più che sufficiente: Python rilascia il GIL durante I/O socket, quindi
N thread possono fare N richieste HTTP in parallelo.
"""

import multiprocessing
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable, TypeVar

from loguru import logger

from src.config import settings


T = TypeVar("T")


def _compute_max_workers() -> int:
    """Numero ottimale di worker concorrenti.

    Logica:
    - Se `settings.max_parallel_processing > 0`: rispetta quel valore (override esplicito).
    - Altrimenti: metà delle CPU logiche disponibili, con minimo 2 e massimo 8
      (8 perché oltre rischi di sbattere contro i rate limit di OpenAI).
    """
    explicit = settings.max_parallel_processing
    if explicit and explicit > 0:
        return explicit
    n_cpu = multiprocessing.cpu_count()
    auto = max(2, min(8, n_cpu // 2))
    return auto


MAX_WORKERS = _compute_max_workers()
_executor = ThreadPoolExecutor(
    max_workers=MAX_WORKERS,
    thread_name_prefix="invoice-worker",
)

logger.info(
    f"Worker pool inizializzato: {MAX_WORKERS} thread "
    f"(CPU rilevate: {multiprocessing.cpu_count()}, "
    f"MAX_PARALLEL_PROCESSING={settings.max_parallel_processing or 'auto'})"
)


def submit(fn: Callable[..., T], *args: Any, **kwargs: Any) -> Future[T]:
    """Sottomette un task al pool. Ritorna il Future (di solito ignorato — il
    task aggiorna direttamente il DB)."""
    return _executor.submit(fn, *args, **kwargs)


def shutdown(wait: bool = False) -> None:
    """Da chiamare al lifespan-shutdown dell'app."""
    logger.info(f"Worker pool shutdown (wait={wait})")
    _executor.shutdown(wait=wait)
