"""Wrapper attorno a OpenAI SDK con structured output."""

import time
from typing import TypeVar

from loguru import logger
from openai import APIError, OpenAI, RateLimitError
from pydantic import BaseModel

from src.config import settings
from src.prompts.classification import (
    CLASSIFICATION_SYSTEM_PROMPT,
    CLASSIFICATION_USER_PROMPT_TEMPLATE,
)
from src.prompts.extraction import EXTRACTION_SYSTEM_PROMPT, EXTRACTION_USER_PROMPT_TEMPLATE
from src.schemas.classification import ClassificationResult
from src.schemas.invoice import InvoiceExtraction


MAX_RETRIES = 3
T = TypeVar("T", bound=BaseModel)


class LLMService:
    def __init__(self) -> None:
        self.client = OpenAI(api_key=settings.openai_api_key)
        self.model = settings.llm_model

    @staticmethod
    def _model_locks_temperature(model: str) -> bool:
        """Modelli che accettano solo temperature=1 (default)."""
        m = model.lower()
        return m.startswith(("gpt-5", "o1", "o3", "o4"))

    # ----------------------------- Extraction -----------------------------

    def extract_invoice(
        self,
        pdf_text: str,
        pdf_images_b64: list[str] | None = None,
    ) -> InvoiceExtraction:
        user_text = EXTRACTION_USER_PROMPT_TEMPLATE.format(
            pdf_text=pdf_text or "(testo non estraibile, vedi immagini)"
        )
        if pdf_images_b64:
            content_parts: list[dict] = [{"type": "text", "text": user_text}]
            for b64 in pdf_images_b64:
                content_parts.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{b64}"},
                    }
                )
            user_message: dict = {"role": "user", "content": content_parts}
        else:
            user_message = {"role": "user", "content": user_text}

        messages = [
            {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
            user_message,
        ]
        return self._parse_with_retry(
            messages=messages,
            response_model=InvoiceExtraction,
            temperature=settings.llm_temperature_extraction,
            operation="extraction",
        )

    # ----------------------------- Classification -----------------------------

    def classify_lines(
        self,
        lines: list[dict],
        categories: list[dict],
        emittente: str,
    ) -> ClassificationResult:
        righe_fmt = "\n".join(
            f"  Riga {ln['riga_numero']}: {ln['titolo']}"
            + (f" — {ln['descrizione']}" if ln.get("descrizione") else "")
            for ln in lines
        )
        cat_fmt = "\n".join(
            f"  {c['codice']} - {c['nome']} - {c['descrizione']}" for c in categories
        )
        user_text = CLASSIFICATION_USER_PROMPT_TEMPLATE.format(
            emittente=emittente,
            righe_formatted=righe_fmt,
            categorie_formatted=cat_fmt,
        )
        messages = [
            {"role": "system", "content": CLASSIFICATION_SYSTEM_PROMPT},
            {"role": "user", "content": user_text},
        ]
        return self._parse_with_retry(
            messages=messages,
            response_model=ClassificationResult,
            temperature=settings.llm_temperature_classification,
            operation="classification",
        )

    # ----------------------------- Core retry loop -----------------------------

    def _parse_with_retry(
        self,
        messages: list[dict],
        response_model: type[T],
        temperature: float | None = None,
        operation: str = "LLM call",
    ) -> T:
        kwargs: dict = {
            "model": self.model,
            "messages": messages,
            "response_format": response_model,
        }
        if temperature is not None and not self._model_locks_temperature(self.model):
            kwargs["temperature"] = temperature

        last_err: Exception | None = None
        for attempt in range(1, MAX_RETRIES + 1):
            t0 = time.monotonic()
            try:
                response = self.client.chat.completions.parse(**kwargs)
                dt = time.monotonic() - t0
                usage = response.usage
                logger.info(
                    f"LLM {operation} OK in {dt:.2f}s — model={self.model} "
                    f"tokens={usage.prompt_tokens}/{usage.completion_tokens}/{usage.total_tokens}"
                )
                parsed = response.choices[0].message.parsed
                if parsed is None:
                    raise ValueError(
                        f"LLM {operation}: parsed=None (refusal o errore di parsing)"
                    )
                return parsed

            except RateLimitError as e:
                err_body = getattr(e, "body", None) or {}
                err_code = (err_body.get("error", {}) or {}).get("code") if isinstance(err_body, dict) else None
                if err_code == "insufficient_quota":
                    logger.error("OpenAI: insufficient_quota — l'account non ha credito disponibile.")
                    raise RuntimeError(
                        "OpenAI: quota esaurita per questo account. "
                        "Aggiungi credito su platform.openai.com/account/billing."
                    ) from e
                last_err = e
                backoff = 2**attempt
                logger.warning(f"Rate limit (tentativo {attempt}/{MAX_RETRIES}). Riprovo in {backoff}s")
                time.sleep(backoff)
            except APIError as e:
                last_err = e
                logger.error(f"OpenAI APIError (tentativo {attempt}/{MAX_RETRIES}): {e}")
                if attempt < MAX_RETRIES:
                    time.sleep(2**attempt)
                else:
                    raise
            except Exception as e:
                logger.exception(f"Errore inatteso chiamata LLM ({operation}): {e}")
                raise

        assert last_err is not None
        raise last_err
