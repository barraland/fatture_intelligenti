from collections.abc import Iterator

from sqlalchemy import event
from sqlmodel import Session, create_engine

from src.config import settings


connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, echo=False, connect_args=connect_args)


# Per SQLite: abilito WAL mode + tuning concorrenza.
# WAL (Write-Ahead Logging) consente reader concorrenti durante writer attivo,
# evita errori "database is locked" quando più worker scrivono in parallelo.
if settings.database_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA busy_timeout=5000")  # 5s di attesa su lock prima di errore
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def get_session() -> Iterator[Session]:
    with Session(engine) as session:
        yield session
