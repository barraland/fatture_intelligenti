"""Entry point desktop di FatturaSmart.

Sequenza di boot:
1. Inizializza cartelle utente (%APPDATA%/FatturaSmart, Documents/.../backups)
2. Configura logging su file
3. Esegue migrazione Alembic programmatica (idempotente)
4. Avvia uvicorn in thread daemon su 127.0.0.1:8765
5. Aspetta che il server sia ready (polling /healthz)
6. Apre PyWebView mostrando l'app. Se API key non configurata, parte da /setup.
7. Quando l'utente chiude la finestra → cleanup e exit.
"""

import os
import socket
import sys
import threading
import time
from pathlib import Path

# IMPORTANTE: import dei moduli "src.*" deve avvenire DOPO setup paths PyInstaller.
# La funzione _bundle_setup gestisce questo prima di qualsiasi altro import del progetto.


HOST = "127.0.0.1"
PORT = 8765


# --------------------------------------------------------------------
# PyInstaller bundle path adjustment
# --------------------------------------------------------------------


def _bundle_setup() -> None:
    """Se siamo in un bundle PyInstaller (sys.frozen), inietta sys._MEIPASS
    come root per templates/static/alembic."""
    if getattr(sys, "frozen", False):
        # sys._MEIPASS = cartella temp dove PyInstaller estrae i file bundlati
        bundle_dir = Path(getattr(sys, "_MEIPASS"))
        # Necessario per FastAPI: trovare templates/, static/, alembic/
        os.chdir(bundle_dir)
        # Espongo il bundle dir come env var che config.py può leggere
        os.environ["FATTURASMART_BUNDLE_DIR"] = str(bundle_dir)


_bundle_setup()


# --------------------------------------------------------------------
# Ora possiamo importare il resto
# --------------------------------------------------------------------

from loguru import logger

from src.config import ensure_user_dirs, settings  # noqa: E402
from src.logging_setup import configure_logging  # noqa: E402


def _is_port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        try:
            s.connect((host, port))
            return False  # qualcuno è in ascolto
        except (ConnectionRefusedError, socket.timeout):
            return True


def _wait_for_server(host: str, port: int, timeout: float = 15.0) -> bool:
    """Polling TCP fino a quando il server accetta connessioni."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.settimeout(0.5)
                s.connect((host, port))
                return True
            except OSError:
                time.sleep(0.15)
    return False


def _run_alembic_upgrade() -> None:
    """Applica eventuali migrazioni mancanti. Idempotente: no-op se già al top."""
    from alembic import command
    from alembic.config import Config

    bundle_dir = Path(os.environ.get("FATTURASMART_BUNDLE_DIR", settings.project_root))
    alembic_ini = bundle_dir / "alembic.ini"
    if not alembic_ini.exists():
        logger.error(f"alembic.ini non trovato in {alembic_ini}, salto migrazioni")
        return

    cfg = Config(str(alembic_ini))
    cfg.set_main_option("script_location", str(bundle_dir / "alembic"))
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    logger.info("Esecuzione migrazioni Alembic...")
    command.upgrade(cfg, "head")
    logger.info("Migrazioni Alembic OK")


def _run_uvicorn() -> None:
    """Esegue uvicorn in modo bloccante (chiamato in un thread daemon)."""
    import uvicorn

    from src.main import app  # noqa: F401 — qui import avviene nel thread

    uvicorn.run(
        app,
        host=HOST,
        port=PORT,
        log_level="warning",  # log app via loguru, uvicorn più silenzioso
        access_log=False,
        # NB: NON uso reload — è un bundle desktop
    )


def main() -> int:
    # 1. Cartelle utente
    ensure_user_dirs()

    # 2. Logging file (rotation 10 MB × 5)
    configure_logging()
    logger.info("==================== FatturaSmart Desktop START ====================")
    logger.info(f"Python: {sys.version.split()[0]} | frozen: {getattr(sys, 'frozen', False)}")
    logger.info(f"DB: {settings.db_path}")

    # 3. Verifica porta libera (utente potrebbe avere altra istanza)
    if not _is_port_free(HOST, PORT):
        logger.error(f"Porta {PORT} già in uso. Un'altra istanza di FatturaSmart è probabilmente già aperta.")
        try:
            import webview  # type: ignore

            webview.create_window(
                "FatturaSmart - errore",
                html=(
                    "<h2 style='font-family:sans-serif;padding:20px'>FatturaSmart è già in esecuzione</h2>"
                    f"<p style='font-family:sans-serif;padding:0 20px'>La porta {PORT} è occupata. "
                    "Chiudi l'altra istanza prima di riaprire l'app.</p>"
                ),
                width=420, height=200,
            )
            webview.start()
        except Exception:
            pass
        return 1

    # 4. Alembic upgrade
    try:
        _run_alembic_upgrade()
    except Exception as e:
        logger.exception(f"Migrazione Alembic fallita: {e}")
        return 2

    # 5. Avvio uvicorn in thread daemon
    server_thread = threading.Thread(target=_run_uvicorn, daemon=True, name="fastapi-server")
    server_thread.start()
    if not _wait_for_server(HOST, PORT, timeout=15.0):
        logger.error("Server FastAPI non ready entro 15s")
        return 3
    logger.info(f"FastAPI ready su http://{HOST}:{PORT}")

    # 6. URL iniziale: setup oppure home (decisione client-side: middleware redirige)
    startup_url = f"http://{HOST}:{PORT}/"

    # 7. Finestra PyWebView (su Windows usa Edge WebView2 automaticamente)
    window_completed = False
    try:
        import webview  # type: ignore

        webview.create_window(
            title="FatturaSmart",
            url=startup_url,
            width=1400,
            height=900,
            min_size=(1024, 700),
            resizable=True,
            confirm_close=False,
        )
        # webview.start() blocca finché l'utente chiude la finestra.
        # Se solleva, la finestra non è mai stata aperta (es. GTK/QT/Edge mancanti su Linux dev).
        webview.start()
        window_completed = True
    except ImportError:
        logger.error("PyWebView non installato. Apri http://127.0.0.1:8765 nel browser.")
    except Exception as e:
        # Tipico su Linux dev: no GTK/QT/Edge. Modalità "headless dev": server resta su.
        logger.warning(
            f"PyWebView non ha potuto aprire una finestra ({type(e).__name__}: {e}). "
            f"Modalità headless: apri http://127.0.0.1:{PORT} nel browser."
        )

    if not window_completed:
        # Headless mode: tieni il server vivo finché qualcuno non termina il processo (Ctrl+C / kill)
        logger.info("Modalità headless: server resta attivo. Ctrl+C per uscire.")
        try:
            while server_thread.is_alive():
                time.sleep(1)
        except KeyboardInterrupt:
            logger.info("Interrotto da utente (Ctrl+C)")

    # 8. Chiusura finestra → cleanup
    logger.info("Finestra chiusa, shutdown in corso")
    # Il thread daemon uvicorn si chiude automaticamente quando exit
    logger.info("==================== FatturaSmart Desktop END ====================")
    return 0


if __name__ == "__main__":
    sys.exit(main())
