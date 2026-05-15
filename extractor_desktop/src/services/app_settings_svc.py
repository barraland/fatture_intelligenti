"""Gestione settings persistenti in tabella `app_settings`.

L'API key OpenAI viene offuscata in base64 prima di essere salvata. Non è
crittografia (chiunque con accesso al DB può decodificarla in 1 riga di Python),
ma evita che la key sia visibile aprendo il DB in un editor SQLite per curiosità.
"""

import base64
from datetime import datetime
from typing import Optional

from loguru import logger
from sqlmodel import Session

from src.db.models import AppSetting
from src.db.session import engine


KEY_OPENAI_API = "openai_api_key"
KEY_LAST_BACKUP_AT = "last_backup_at"


def _encode_b64(s: str) -> str:
    return base64.b64encode(s.encode("utf-8")).decode("ascii")


def _decode_b64(s: str) -> Optional[str]:
    try:
        return base64.b64decode(s.encode("ascii")).decode("utf-8")
    except Exception:
        return None


_OBFUSCATED_KEYS = {KEY_OPENAI_API}


def get_setting(key: str) -> Optional[str]:
    """Ritorna il valore del setting (decodificato se obfuscato), None se non presente."""
    with Session(engine) as sess:
        row = sess.get(AppSetting, key)
        if row is None or row.value is None:
            return None
        if key in _OBFUSCATED_KEYS:
            return _decode_b64(row.value)
        return row.value


def set_setting(key: str, value: Optional[str]) -> None:
    """Imposta (o aggiorna) il valore. Se obfuscato, lo encoda automaticamente."""
    stored = _encode_b64(value) if (value and key in _OBFUSCATED_KEYS) else value
    with Session(engine) as sess:
        row = sess.get(AppSetting, key)
        if row is None:
            sess.add(AppSetting(key=key, value=stored, updated_at=datetime.utcnow()))
        else:
            row.value = stored
            row.updated_at = datetime.utcnow()
            sess.add(row)
        sess.commit()
    logger.info(f"app_setting aggiornato: {key} = {'<obfuscated>' if key in _OBFUSCATED_KEYS else stored}")


def delete_setting(key: str) -> None:
    with Session(engine) as sess:
        row = sess.get(AppSetting, key)
        if row is not None:
            sess.delete(row)
            sess.commit()


# ----------------------------- API key helpers -----------------------------


def get_api_key() -> Optional[str]:
    return get_setting(KEY_OPENAI_API)


def set_api_key(value: str) -> None:
    set_setting(KEY_OPENAI_API, value)


def is_api_key_configured() -> bool:
    return bool(get_api_key())
