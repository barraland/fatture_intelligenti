"""Configurazione FatturaSmart Desktop.

Path utente derivati via `platformdirs` (cross-platform). Su Windows:
- DATA_DIR   = %APPDATA%/FatturaSmart            (db, temp, logs)
- BACKUP_DIR = %USERPROFILE%/Documents/FatturaSmart/backups

Su Linux/macOS i percorsi corrispondenti vengono scelti automaticamente
(utile per dev su WSL2/Mac).

L'API key OpenAI NON viene letta da env: è salvata nel DB tramite la
tabella `app_settings`. Il primo avvio mostra la pagina /setup per acquisirla.
"""

import os
from pathlib import Path

import platformdirs
from pydantic_settings import BaseSettings, SettingsConfigDict


APP_NAME = "FatturaSmart"
APP_AUTHOR = "FatturaSmart"


def _fix_ssl_env() -> None:
    """Sanitizza le env var SSL che puntano a path inesistenti.

    Su Windows (e nei bundle PyInstaller) capita che SSL_CERT_FILE/SSL_CERT_DIR
    siano impostate a percorsi non esistenti: httpx (usato dall'OpenAI SDK) le
    legge e crasha con `FileNotFoundError` alla creazione del client.
    Qui le reindirizziamo al CA bundle di `certifi`, sempre presente.

    Va eseguita PRIMA della prima istanza di OpenAI()/httpx.Client(): essendo
    chiamata al import di config.py, gira all'avvio dell'app — prima di qualsiasi
    richiesta HTTP.
    """
    try:
        import certifi
        ca_bundle = certifi.where()
    except Exception:
        return  # certifi non disponibile: non tocco nulla

    for var in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
        val = os.environ.get(var)
        if val and not os.path.isfile(val):
            os.environ[var] = ca_bundle

    cert_dir = os.environ.get("SSL_CERT_DIR")
    if cert_dir and not os.path.isdir(cert_dir):
        os.environ.pop("SSL_CERT_DIR", None)

    # Robustezza per il bundle PyInstaller: se non settata, puntala a certifi
    if not os.environ.get("SSL_CERT_FILE"):
        os.environ["SSL_CERT_FILE"] = ca_bundle


_fix_ssl_env()

# %APPDATA%\FatturaSmart su Windows (Roaming), ~/.local/share/FatturaSmart su Linux
DATA_DIR = Path(platformdirs.user_data_dir(APP_NAME, APP_AUTHOR, roaming=True))
DB_PATH = DATA_DIR / "app.db"
TEMP_DIR = DATA_DIR / "temp"
LOG_DIR = DATA_DIR / "logs"
UPLOADS_DIR = TEMP_DIR / "uploads"
CSV_UPLOADS_DIR = TEMP_DIR / "csv_uploads"

# Documents/FatturaSmart/backups
BACKUP_DIR = Path(platformdirs.user_documents_dir()) / APP_NAME / "backups"

# Root del progetto (utile per templates, static, alembic in dev. In bundle
# PyInstaller verrà sostituito da sys._MEIPASS al runtime — gestito in desktop_app.py).
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def ensure_user_dirs() -> None:
    """Crea le cartelle utente se non esistono. Chiamare al boot."""
    for d in (DATA_DIR, TEMP_DIR, LOG_DIR, UPLOADS_DIR, CSV_UPLOADS_DIR, BACKUP_DIR):
        d.mkdir(parents=True, exist_ok=True)


class Settings(BaseSettings):
    """Settings dell'app. Volutamente NON include OPENAI_API_KEY: quella è
    salvata in DB tramite la tabella app_settings."""

    model_config = SettingsConfigDict(
        # .env solo in dev (overridable). In packaging finale non c'è.
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = f"sqlite:///{DB_PATH.as_posix()}"
    app_name: str = APP_NAME

    # Solo in dev; produzione: l'utente carica via UI
    test_invoices_path: str = ""

    log_level: str = "INFO"

    llm_model: str = "gpt-5-mini"
    llm_temperature_extraction: float = 0.1
    llm_temperature_classification: float = 0.3

    max_pdf_size_mb: int = 10
    max_parallel_processing: int = 0  # 0 = auto (metà CPU)

    @property
    def project_root(self) -> Path:
        return PROJECT_ROOT

    @property
    def uploads_dir(self) -> Path:
        UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
        return UPLOADS_DIR

    @property
    def csv_uploads_dir(self) -> Path:
        CSV_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
        return CSV_UPLOADS_DIR

    @property
    def log_dir(self) -> Path:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        return LOG_DIR

    @property
    def backup_dir(self) -> Path:
        BACKUP_DIR.mkdir(parents=True, exist_ok=True)
        return BACKUP_DIR

    @property
    def db_path(self) -> Path:
        return DB_PATH

    @property
    def openai_api_key(self) -> str:
        """Lazy-loaded dal DB. Solleva RuntimeError se non configurata."""
        from src.services.app_settings_svc import get_api_key
        key = get_api_key()
        if not key:
            raise RuntimeError(
                "API key OpenAI non configurata. Avvia l'app e completa il setup iniziale."
            )
        return key


settings = Settings()
