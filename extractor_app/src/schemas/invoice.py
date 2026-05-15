"""Schemi Pydantic per l'output strutturato del LLM.

Note:
- Uso `float` invece di `Decimal` perché OpenAI json_schema strict mode non
  gestisce bene il tipo Decimal (genera string). Converto a Decimal in fase di
  salvataggio.
- Date come stringhe ISO ("YYYY-MM-DD") per lo stesso motivo.
- Tutti i campi NON nullable nello schema (anche quelli opzionali usano `| None`)
  perché strict mode richiede che tutti i campi siano presenti in `required`.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict


class _Strict(BaseModel):
    """Base che disabilita extra fields (richiesto da OpenAI strict mode)."""
    model_config = ConfigDict(extra="forbid")


class DocumentInfo(_Strict):
    tipo: Literal["fattura", "nota_credito", "nota_debito", "ricevuta"]
    numero: str
    data_emissione: str  # YYYY-MM-DD
    # NOTA: data_scadenza singola rimossa. Le scadenze stanno in
    # InvoiceExtraction.scadenze (lista, può essere vuota o avere N elementi).


class Party(_Strict):
    ragione_sociale: str
    partita_iva: str | None
    codice_fiscale: str | None
    indirizzo: str


class InvoiceLineLLM(_Strict):
    codice: str | None
    titolo: str
    descrizione: str | None
    unita_misura: str | None
    quantita: float
    prezzo_unitario: float
    sconto_percentuale: float | None
    aliquota_iva: float
    importo_imponibile: float


class Totals(_Strict):
    imponibile: float
    iva_totale: float
    totale_documento: float
    ritenuta_acconto: float | None
    bollo: float | None
    netto_a_pagare: float


class Payment(_Strict):
    modalita: Literal["bonifico", "contanti", "rid", "altro"] | None
    iban: str | None
    causale: str | None


class Deadline(_Strict):
    """Singola rata/scadenza di pagamento (livello fattura, non riga)."""
    data: str  # YYYY-MM-DD
    importo: float
    note: str | None  # Es. "Acconto 30%", "Saldo", "Rata 1 di 3"


class Flags(_Strict):
    split_payment: bool
    reverse_charge: bool
    regime_forfettario: bool


class ConfidenceScores(_Strict):
    documento_numero: float
    documento_data: float
    emittente_partita_iva: float
    destinatario_partita_iva: float
    totale_documento: float
    righe_complete: float


class InvoiceExtraction(_Strict):
    documento: DocumentInfo
    emittente: Party
    destinatario: Party
    righe: list[InvoiceLineLLM]
    scadenze: list[Deadline]
    totali: Totals
    pagamento: Payment
    flags: Flags
    note: str | None
    # Riferimento esplicito a un ordine di acquisto del cliente, se presente
    # nel documento (es. "Rif. ordine n. 1234/2025", "PO 56789"). Usato per
    # il matching invoice→PO. Lascia null se assente o non chiaro.
    riferimento_ordine: str | None
    confidence: ConfidenceScores
