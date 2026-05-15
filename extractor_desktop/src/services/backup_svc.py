"""Backup automatico del database SQLite.

- Backup ogni 24 ore in background (threading.Timer ricorsivo)
- Path: %USERPROFILE%/Documents/FatturaSmart/backups/app_YYYY-MM-DD_HH-MM-SS.db
- Massimo 30 backup mantenuti (FIFO, i più vecchi vengono cancellati)
- Trigger manuale via funzione `create_backup_now()` (usata da endpoint UI)

Usa SQLite Online Backup API per consistenza (anche con WAL e scritture concorrenti).
"""

import shutil
import sqlite3
import threading
from datetime import datetime
from pathlib import Path

from loguru import logger

from src.config import settings
from src.services.app_settings_svc import KEY_LAST_BACKUP_AT, set_setting


MAX_BACKUPS = 30
DEFAULT_INTERVAL_HOURS = 24


_timer: threading.Timer | None = None


def _backup_filename() -> str:
    return f"app_{datetime.now().strftime('%Y-%m-%d_%H-%M-%S')}.db"


def create_backup_now() -> Path:
    """Crea un backup immediato del DB. Ritorna il path del file creato.

    Usa SQLite Online Backup API (atomico, consistent anche con WAL attivo).
    Solleva eccezione se fallisce.
    """
    db_path = settings.db_path
    backup_dir = settings.backup_dir
    backup_dir.mkdir(parents=True, exist_ok=True)

    if not db_path.exists():
        raise FileNotFoundError(f"DB non esiste: {db_path}")

    dest = backup_dir / _backup_filename()

    src_conn = sqlite3.connect(str(db_path))
    dst_conn = sqlite3.connect(str(dest))
    try:
        with dst_conn:
            src_conn.backup(dst_conn)
    finally:
        src_conn.close()
        dst_conn.close()

    size_kb = dest.stat().st_size // 1024
    logger.info(f"Backup creato: {dest.name} ({size_kb} KB)")

    set_setting(KEY_LAST_BACKUP_AT, datetime.utcnow().isoformat(timespec="seconds"))
    cleanup_old_backups()
    return dest


def cleanup_old_backups(keep: int = MAX_BACKUPS) -> int:
    """Mantiene gli ultimi N backup, elimina i più vecchi. Ritorna quanti ne ha cancellati."""
    backup_dir = settings.backup_dir
    if not backup_dir.exists():
        return 0
    backups = sorted(backup_dir.glob("app_*.db"), key=lambda p: p.stat().st_mtime, reverse=True)
    to_delete = backups[keep:]
    for b in to_delete:
        try:
            b.unlink()
            logger.debug(f"Backup vecchio rimosso: {b.name}")
        except OSError as e:
            logger.warning(f"Impossibile rimuovere backup {b.name}: {e}")
    return len(to_delete)


def list_backups() -> list[dict]:
    """Lista i backup esistenti con nome, size, data."""
    backup_dir = settings.backup_dir
    if not backup_dir.exists():
        return []
    out = []
    for b in sorted(backup_dir.glob("app_*.db"), key=lambda p: p.stat().st_mtime, reverse=True):
        st = b.stat()
        out.append({
            "name": b.name,
            "path": str(b),
            "size_kb": st.st_size // 1024,
            "mtime": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
        })
    return out


# ----------------------------- Scheduler -----------------------------


def _schedule_next(interval_hours: float) -> None:
    """Pianifica il prossimo backup ricorsivamente."""
    global _timer
    interval_seconds = interval_hours * 3600

    def _job() -> None:
        try:
            create_backup_now()
        except Exception as e:
            logger.error(f"Backup automatico fallito: {e}")
        finally:
            _schedule_next(interval_hours)

    _timer = threading.Timer(interval_seconds, _job)
    _timer.daemon = True
    _timer.start()


def start_scheduler(interval_hours: float = DEFAULT_INTERVAL_HOURS, run_immediately: bool = False) -> None:
    """Avvia lo scheduler. Da chiamare una sola volta all'avvio dell'app."""
    if run_immediately:
        try:
            create_backup_now()
        except Exception as e:
            logger.warning(f"Backup iniziale fallito: {e}")
    logger.info(f"Backup scheduler attivo: ogni {interval_hours}h (max {MAX_BACKUPS} backup)")
    _schedule_next(interval_hours)


def stop_scheduler() -> None:
    global _timer
    if _timer is not None:
        _timer.cancel()
        _timer = None
        logger.info("Backup scheduler fermato")
