"""Modelli Pydantic per la validazione delle fatture italiane."""

from __future__ import annotations

import os
import re
from datetime import date
from decimal import Decimal
from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field, field_validator, model_validator


def _lenient() -> bool:
    """Modalità "lenient": salta i check di cifra di verifica (P.IVA mod-11, IBAN mod-97).
    Utile per dataset demo/training con dati di fantasia.
    Attiva via env var INVOICE_LENIENT=1."""
    return os.environ.get("INVOICE_LENIENT", "").lower() in ("1", "true", "yes", "on")


# --- Enums ---

class RegimeFiscale(str, Enum):
    ORDINARIO = "ordinario"
    FORFETTARIO = "forfettario"
    MINIMO = "minimo"


class TipoDocumento(str, Enum):
    FATTURA = "fattura"
    NOTA_CREDITO = "nota_credito"
    NOTA_DEBITO = "nota_debito"
    RICEVUTA = "ricevuta"


class ModalitaPagamento(str, Enum):
    BONIFICO = "bonifico"
    CONTANTI = "contanti"
    RID = "rid"
    ALTRO = "altro"


# --- Validatori P.IVA / CF / IBAN ---

def _valida_partita_iva(piva: str) -> str:
    """Valida una partita IVA italiana (11 cifre + check digit Luhn mod 10).
    In modalità lenient (INVOICE_LENIENT=1) salta il controllo cifra di verifica."""
    piva = piva.strip()
    if not re.fullmatch(r"\d{11}", piva):
        raise ValueError(f"La partita IVA deve essere di 11 cifre, ricevuto: '{piva}'")
    if _lenient():
        return piva
    s = 0
    for i, c in enumerate(piva):
        n = int(c)
        if i % 2 == 0:
            s += n
        else:
            d = n * 2
            s += d // 10 + d % 10
    if s % 10 != 0:
        raise ValueError(f"Partita IVA '{piva}' non supera il controllo cifra di verifica")
    return piva


def _valida_codice_fiscale(cf: str) -> str:
    """Valida il formato di un codice fiscale italiano (16 caratteri alfanumerici o 11 cifre P.IVA)."""
    cf = cf.strip().upper()
    if re.fullmatch(r"\d{11}", cf):
        # Formato partita IVA usato come CF per persone giuridiche
        _valida_partita_iva(cf)
        return cf
    if re.fullmatch(r"[A-Z]{6}\d{2}[A-Z]\d{2}[A-Z]\d{3}[A-Z]", cf):
        return cf
    raise ValueError(
        f"Codice fiscale '{cf}' non valido: deve essere 16 caratteri (persona fisica) "
        f"o 11 cifre (persona giuridica)"
    )


def _valida_iban_italiano(iban: str) -> str:
    """Valida un IBAN italiano (27 caratteri, inizia con IT)."""
    iban = iban.strip().replace(" ", "").upper()
    if not iban.startswith("IT"):
        raise ValueError(f"IBAN deve iniziare con 'IT', ricevuto: '{iban[:2]}'")
    if len(iban) != 27:
        raise ValueError(f"IBAN italiano deve avere 27 caratteri, ricevuto {len(iban)}")
    if not re.fullmatch(r"IT\d{2}[A-Z]\d{22}", iban):
        raise ValueError(f"Formato IBAN non valido: '{iban}'")
    if _lenient():
        return iban
    # Validazione ISO 13616 (mod 97)
    riordinato = iban[4:] + iban[:4]
    numerico = ""
    for c in riordinato:
        if c.isdigit():
            numerico += c
        else:
            numerico += str(ord(c) - ord("A") + 10)
    if int(numerico) % 97 != 1:
        raise ValueError(f"IBAN '{iban}' non supera la validazione mod-97")
    return iban


ALIQUOTE_IVA_VALIDE = {Decimal("0"), Decimal("4"), Decimal("5"), Decimal("10"), Decimal("22")}


# --- Modelli ---

class Indirizzo(BaseModel):
    via: str
    cap: str
    citta: str
    provincia: str = Field(min_length=2, max_length=2)
    nazione: str = Field(default="IT", min_length=2, max_length=2)


class Soggetto(BaseModel):
    """Emittente o destinatario della fattura."""
    ragione_sociale: str
    partita_iva: str
    codice_fiscale: str
    indirizzo: Indirizzo
    email: Optional[str] = None
    telefono: Optional[str] = None
    iban: Optional[str] = None
    regime_fiscale: RegimeFiscale = RegimeFiscale.ORDINARIO
    codice_destinatario_sdi: Optional[str] = None
    pec: Optional[str] = None

    @field_validator("partita_iva")
    @classmethod
    def valida_piva(cls, v: str) -> str:
        return _valida_partita_iva(v)

    @field_validator("codice_fiscale")
    @classmethod
    def valida_cf(cls, v: str) -> str:
        return _valida_codice_fiscale(v)

    @field_validator("iban")
    @classmethod
    def valida_iban(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        return _valida_iban_italiano(v)


class RigaFattura(BaseModel):
    """Singola riga/voce della fattura."""
    codice_articolo: Optional[str] = None
    titolo: str
    descrizione: Optional[str] = None
    unita_misura: str = "pz"
    quantita: Decimal = Field(gt=0)
    prezzo_unitario: Decimal
    sconto_percentuale: Decimal = Field(default=Decimal("0"), ge=0, le=100)
    aliquota_iva: Decimal

    @field_validator("aliquota_iva")
    @classmethod
    def valida_aliquota(cls, v: Decimal) -> Decimal:
        if v not in ALIQUOTE_IVA_VALIDE:
            raise ValueError(
                f"Aliquota IVA {v}% non valida. Valori ammessi: {sorted(ALIQUOTE_IVA_VALIDE)}"
            )
        return v

    @property
    def imponibile_riga(self) -> Decimal:
        """Calcola l'imponibile della riga (quantità * prezzo - sconto)."""
        lordo = self.quantita * self.prezzo_unitario
        sconto = lordo * self.sconto_percentuale / Decimal("100")
        return (lordo - sconto).quantize(Decimal("0.01"))

    @property
    def iva_riga(self) -> Decimal:
        """Calcola l'IVA della riga."""
        return (self.imponibile_riga * self.aliquota_iva / Decimal("100")).quantize(Decimal("0.01"))


class RitenutaAcconto(BaseModel):
    """Ritenuta d'acconto."""
    percentuale: Decimal = Field(gt=0, le=100)
    base_percentuale: Decimal = Field(
        default=Decimal("100"), gt=0, le=100,
        description="Percentuale dell'imponibile su cui calcolare la ritenuta (es. 100% o 50%)"
    )


class Bollo(BaseModel):
    """Imposta di bollo."""
    importo: Decimal = Field(default=Decimal("2.00"))


class Pagamento(BaseModel):
    """Modalità di pagamento."""
    modalita: ModalitaPagamento = ModalitaPagamento.BONIFICO
    causale: Optional[str] = None


class Fattura(BaseModel):
    """Modello completo di una fattura italiana."""
    emittente: Soggetto
    destinatario: Soggetto
    tipo_documento: TipoDocumento = TipoDocumento.FATTURA
    numero: str
    data_emissione: date
    data_scadenza: Optional[date] = None
    righe: list[RigaFattura] = Field(min_length=1)
    ritenuta_acconto: Optional[RitenutaAcconto] = None
    bollo: Optional[Bollo] = None
    split_payment: bool = False
    reverse_charge: bool = False
    note: Optional[str] = None
    pagamento: Optional[Pagamento] = None

    @model_validator(mode="after")
    def valida_coerenza(self) -> "Fattura":
        if self.data_scadenza is not None and self.data_scadenza < self.data_emissione:
            raise ValueError(
                f"La data di scadenza ({self.data_scadenza}) non può essere "
                f"anteriore alla data di emissione ({self.data_emissione})"
            )
        return self

    # --- Proprietà calcolate ---

    @property
    def imponibile_totale(self) -> Decimal:
        return sum((r.imponibile_riga for r in self.righe), Decimal("0"))

    @property
    def riepilogo_iva(self) -> list[dict[str, Decimal]]:
        """Raggruppa imponibili e imposte per aliquota."""
        aliquote: dict[Decimal, Decimal] = {}
        for r in self.righe:
            aliquote.setdefault(r.aliquota_iva, Decimal("0"))
            aliquote[r.aliquota_iva] += r.imponibile_riga
        result = []
        for aliquota in sorted(aliquote):
            imponibile = aliquote[aliquota].quantize(Decimal("0.01"))
            imposta = (imponibile * aliquota / Decimal("100")).quantize(Decimal("0.01"))
            result.append({
                "aliquota": aliquota,
                "imponibile": imponibile,
                "imposta": imposta,
            })
        return result

    @property
    def iva_totale(self) -> Decimal:
        return sum((r["imposta"] for r in self.riepilogo_iva), Decimal("0"))

    @property
    def totale_documento(self) -> Decimal:
        totale = self.imponibile_totale + self.iva_totale
        if self.bollo:
            totale += self.bollo.importo
        return totale

    @property
    def importo_ritenuta(self) -> Decimal:
        if not self.ritenuta_acconto:
            return Decimal("0")
        base = self.imponibile_totale * self.ritenuta_acconto.base_percentuale / Decimal("100")
        return (base * self.ritenuta_acconto.percentuale / Decimal("100")).quantize(Decimal("0.01"))

    @property
    def netto_a_pagare(self) -> Decimal:
        return self.totale_documento - self.importo_ritenuta

    @property
    def label_tipo_documento(self) -> str:
        labels = {
            TipoDocumento.FATTURA: "FATTURA",
            TipoDocumento.NOTA_CREDITO: "NOTA DI CREDITO",
            TipoDocumento.NOTA_DEBITO: "NOTA DI DEBITO",
            TipoDocumento.RICEVUTA: "RICEVUTA",
        }
        return labels[self.tipo_documento]
