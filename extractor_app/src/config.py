from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    openai_api_key: str
    database_url: str = "sqlite:///./data/app.db"
    app_name: str = "FatturaSmart"
    test_invoices_path: str = ""
    log_level: str = "INFO"

    llm_model: str = "gpt-5-mini"
    llm_temperature_extraction: float = 0.1
    llm_temperature_classification: float = 0.3

    max_pdf_size_mb: int = 10
    # 0 = auto-detect (metà delle CPU disponibili, cap 8). >0 = override esplicito.
    max_parallel_processing: int = 0

    @property
    def project_root(self) -> Path:
        return PROJECT_ROOT

    @property
    def uploads_dir(self) -> Path:
        path = PROJECT_ROOT / "data" / "uploads"
        path.mkdir(parents=True, exist_ok=True)
        return path


settings = Settings()
