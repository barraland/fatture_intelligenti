"""Schemi Pydantic per l'output di classificazione delle righe."""

from pydantic import BaseModel, ConfigDict


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LineClassification(_Strict):
    riga_numero: int
    categoria_codice: str
    confidence: float
    motivazione: str


class ClassificationResult(_Strict):
    classifications: list[LineClassification]
