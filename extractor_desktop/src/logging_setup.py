"""Configurazione loguru per la versione desktop.

In desktop (PyWebView bundle), stdout non è visibile all'utente. Quindi:
- File log con rotazione (10 MB, retention 5 file) sotto %APPDATA%/FatturaSmart/logs/app.log
- Stderr solo se in dev o se FATTURASMART_DEBUG=1

Livello DEBUG se env FATTURASMART_DEBUG=1, altrimenti settings.log_level (INFO).
"""

import os
import sys

from loguru import logger

from src.config import settings


def _is_debug() -> bool:
    return os.environ.get("FATTURASMART_DEBUG", "").lower() in ("1", "true", "yes", "on")


def _is_frozen() -> bool:
    """True se siamo dentro un bundle PyInstaller."""
    return getattr(sys, "frozen", False)


def configure_logging() -> None:
    """Configura loguru. Da chiamare una volta sola, all'avvio."""
    level = "DEBUG" if _is_debug() else settings.log_level

    logger.remove()

    # File handler con rotazione (sempre attivo in desktop)
    log_file = settings.log_dir / "app.log"
    logger.add(
        str(log_file),
        rotation="10 MB",
        retention=5,
        compression=None,  # niente gz: utile poter aprire i log direttamente con un editor
        level=level,
        format=(
            "{time:YYYY-MM-DD HH:mm:ss.SSS} | "
            "{level: <8} | "
            "{name}:{function}:{line} - {message}"
        ),
        enqueue=True,  # thread-safe (worker_pool + main thread scrivono insieme)
    )

    # Stderr handler: solo in dev o se debug esplicito.
    # In bundle PyInstaller --windowed stderr è invisibile, inutile saturare.
    if _is_debug() or not _is_frozen():
        logger.add(
            sys.stderr,
            level=level,
            format=(
                "<green>{time:HH:mm:ss.SSS}</green> "
                "<level>{level: <8}</level> "
                "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - "
                "<level>{message}</level>"
            ),
            colorize=True,
        )

    logger.info(f"Logging configurato: file={log_file} level={level} frozen={_is_frozen()}")
