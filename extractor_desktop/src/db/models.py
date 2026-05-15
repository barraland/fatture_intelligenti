from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Optional

from sqlalchemy import Column, Numeric, Text
from sqlalchemy.types import JSON
from sqlmodel import Field, Relationship, SQLModel


class ProcessingStatus(str, Enum):
    UPLOADED = "uploaded"
    PROCESSING = "processing"
    EXTRACTED = "extracted"
    ERROR = "error"


class MatchStatus(str, Enum):
    """Stato del matching invoice→PO (denormalizzato su Invoice per query veloci)."""
    PENDING = "pending"        # mai valutata oppure ri-valutazione necessaria
    MATCHED = "matched"        # ha ≥1 match confermato (auto o user)
    AMBIGUOUS = "ambiguous"    # candidati multipli con score simili
    NO_MATCH = "no_match"      # nessun candidato sopra soglia minima
    NA = "na"                  # marcata "non applicabile" dall'utente (es. utenze)


class PoStatus(str, Enum):
    """Stato dichiarato del PO (importato da CSV o default)."""
    APERTO = "aperto"
    EVASO = "evaso"
    PARZIALE = "parziale"
    CHIUSO = "chiuso"
    IGNOTO = "ignoto"


class MatchType(str, Enum):
    """Stato di un match concreto invoice↔PO (header-level).

    auto_*  = generato automaticamente dall'algoritmo
    manual  = creato/confermato dall'utente
    rejected = scartato dall'utente (era candidato ma non valido)
    """
    AUTO_CERTAIN = "auto_certain"     # score alto (>=90) e fornitore P.IVA esatta
    AUTO_PROBABLE = "auto_probable"   # score medio (70-90)
    AUTO_PARTIAL = "auto_partial"     # importo invoice significativamente < PO
    MANUAL = "manual"                 # creato o confermato dall'utente
    REJECTED = "rejected"             # scartato esplicitamente dall'utente


class LineMatchType(str, Enum):
    """Tipologia di un match riga fattura ↔ riga PO."""
    EXACT = "exact"                       # qty e prezzo coincidono entro tolleranza
    PARTIAL_QTY = "partial_qty"           # qty fattura < qty PO (fornitura parziale)
    PARTIAL_PRICE = "partial_price"       # prezzo diverso oltre tolleranza
    FUZZY_DESCRIPTION = "fuzzy_description"  # match basato su descrizione, dati numerici incerti


# ---------- Category ----------

class Category(SQLModel, table=True):
    __tablename__ = "category"

    id: Optional[int] = Field(default=None, primary_key=True)
    codice: str = Field(index=True, unique=True, max_length=20)
    nome: str = Field(max_length=200)
    descrizione: str = Field(default="", sa_column=Column(Text, nullable=False, default=""))
    parent_id: Optional[int] = Field(default=None, foreign_key="category.id")


# ---------- Invoice ----------

class Invoice(SQLModel, table=True):
    __tablename__ = "invoice"

    id: Optional[int] = Field(default=None, primary_key=True)
    filename: str = Field(max_length=255)
    uploaded_at: datetime = Field(default_factory=datetime.utcnow, index=True)
    processing_status: ProcessingStatus = Field(default=ProcessingStatus.UPLOADED, index=True)
    extracted_at: Optional[datetime] = None
    error_message: Optional[str] = Field(default=None, sa_column=Column(Text))
    file_path: str = Field(max_length=500)

    # Matching invoice→PO. Denormalizzato qui per query veloci sull'overview
    # (la tabella dei match veri e propri è InvoicePoMatch).
    match_status: MatchStatus = Field(default=MatchStatus.PENDING, index=True)
    match_marked_na_at: Optional[datetime] = None

    data: Optional["InvoiceData"] = Relationship(
        back_populates="invoice",
        sa_relationship_kwargs={"uselist": False, "cascade": "all, delete-orphan"},
    )
    lines: list["InvoiceLine"] = Relationship(
        back_populates="invoice",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )
    deadlines: list["InvoiceDeadline"] = Relationship(
        back_populates="invoice",
        sa_relationship_kwargs={
            "cascade": "all, delete-orphan",
            "order_by": "InvoiceDeadline.numero",
        },
    )
    matches: list["InvoiceOrderMatch"] = Relationship(
        back_populates="invoice",
        sa_relationship_kwargs={
            "cascade": "all, delete-orphan",
            "order_by": "InvoiceOrderMatch.score.desc()",
        },
    )


# ---------- InvoiceData (1:1 con Invoice) ----------

class InvoiceData(SQLModel, table=True):
    __tablename__ = "invoice_data"

    id: Optional[int] = Field(default=None, primary_key=True)
    invoice_id: int = Field(foreign_key="invoice.id", unique=True, index=True)

    tipo_documento: str = Field(max_length=50)
    numero: str = Field(max_length=100)
    data_emissione: date
    # NOTA: data_scadenza rimossa. Le scadenze sono ora in tabella InvoiceDeadline
    # (1-N per fattura, vedi più sotto).

    emittente_ragione_sociale: str = Field(max_length=300)
    emittente_partita_iva: Optional[str] = Field(default=None, max_length=20)
    emittente_codice_fiscale: Optional[str] = Field(default=None, max_length=20)
    emittente_indirizzo: str = Field(default="", sa_column=Column(Text, nullable=False, default=""))

    destinatario_ragione_sociale: str = Field(max_length=300)
    destinatario_partita_iva: Optional[str] = Field(default=None, max_length=20)
    destinatario_codice_fiscale: Optional[str] = Field(default=None, max_length=20)
    destinatario_indirizzo: str = Field(default="", sa_column=Column(Text, nullable=False, default=""))

    totale_imponibile: Decimal = Field(sa_column=Column(Numeric(14, 2), nullable=False))
    totale_iva: Decimal = Field(sa_column=Column(Numeric(14, 2), nullable=False))
    totale_documento: Decimal = Field(sa_column=Column(Numeric(14, 2), nullable=False))
    ritenuta_acconto_importo: Optional[Decimal] = Field(default=None, sa_column=Column(Numeric(14, 2)))
    bollo_importo: Optional[Decimal] = Field(default=None, sa_column=Column(Numeric(14, 2)))
    netto_a_pagare: Decimal = Field(sa_column=Column(Numeric(14, 2), nullable=False))

    note: Optional[str] = Field(default=None, sa_column=Column(Text))

    modalita_pagamento_tipo: Optional[str] = Field(default=None, max_length=50)
    modalita_pagamento_iban: Optional[str] = Field(default=None, max_length=50)
    modalita_pagamento_causale: Optional[str] = Field(default=None, max_length=500)

    split_payment: bool = Field(default=False)
    reverse_charge: bool = Field(default=False)
    regime_forfettario: bool = Field(default=False)

    # Riferimento esplicito a un PO (es. "Rif. ordine n. 1234/2025"), estratto
    # dal LLM da note/causale. Boost diretto del matching quando presente.
    riferimento_ordine: Optional[str] = Field(default=None, max_length=200, index=True)

    raw_llm_response: dict = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    confidence_scores: dict = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))

    invoice: Optional[Invoice] = Relationship(back_populates="data")


# ---------- InvoiceLine ----------

class InvoiceLine(SQLModel, table=True):
    __tablename__ = "invoice_line"

    id: Optional[int] = Field(default=None, primary_key=True)
    invoice_id: int = Field(foreign_key="invoice.id", index=True)
    riga_numero: int

    codice: Optional[str] = Field(default=None, max_length=100)
    titolo: str = Field(max_length=500)
    descrizione: Optional[str] = Field(default=None, sa_column=Column(Text))
    unita_misura: Optional[str] = Field(default=None, max_length=20)

    quantita: Decimal = Field(sa_column=Column(Numeric(14, 4), nullable=False))
    prezzo_unitario: Decimal = Field(sa_column=Column(Numeric(14, 4), nullable=False))
    sconto_percentuale: Optional[Decimal] = Field(default=None, sa_column=Column(Numeric(6, 2)))
    aliquota_iva: Decimal = Field(sa_column=Column(Numeric(5, 2), nullable=False))
    importo_imponibile: Decimal = Field(sa_column=Column(Numeric(14, 2), nullable=False))

    categoria_id: Optional[int] = Field(default=None, foreign_key="category.id")
    categoria_confidence: Optional[Decimal] = Field(default=None, sa_column=Column(Numeric(4, 3)))
    categoria_motivazione: Optional[str] = Field(default=None, sa_column=Column(Text))

    invoice: Optional[Invoice] = Relationship(back_populates="lines")
    line_matches: list["InvoiceLineOrderLineMatch"] = Relationship(
        back_populates="invoice_line",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )


# ---------- InvoiceDeadline (N:1 con Invoice) ----------

class InvoiceDeadline(SQLModel, table=True):
    """Scadenza di pagamento. Una fattura può avere 0, 1 o N scadenze.

    Le scadenze sono indipendenti dalle righe (line item): rappresentano la
    rateizzazione del *totale fattura* nel tempo, non sono legate ai singoli
    beni/servizi. Una fattura da 3.000€ con 3 rate da 1.000€ non significa
    che ogni rata paghi una riga: paga un terzo del totale.
    """

    __tablename__ = "invoice_deadline"

    id: Optional[int] = Field(default=None, primary_key=True)
    invoice_id: int = Field(foreign_key="invoice.id", index=True)
    numero: int = Field(description="Ordine/numero della rata (1, 2, 3, ...)")
    data: date = Field(description="Data di scadenza della rata")
    importo: Decimal = Field(sa_column=Column(Numeric(14, 2), nullable=False))
    note: Optional[str] = Field(
        default=None,
        max_length=200,
        description="Es. 'Acconto 30%', 'Saldo', 'Rata 1 di 3'",
    )

    invoice: Optional[Invoice] = Relationship(back_populates="deadlines")


# ====================================================================
# PURCHASE ORDER MODULE
# ====================================================================


class CsvMappingTemplate(SQLModel, table=True):
    """Mapping tra colonne CSV e campi standard PurchaseOrder, salvato per
    riusarlo automaticamente quando ricarichi un CSV con le stesse colonne.
    """

    __tablename__ = "csv_mapping_template"

    id: Optional[int] = Field(default=None, primary_key=True)
    name: str = Field(max_length=200)
    # SHA1 dei nomi colonne ordinati: usato per match auto sul prossimo upload
    headers_signature: str = Field(max_length=64, index=True, unique=True)
    # {"po_field": "csv_column_name"} es. {"numero": "Order #", "data": "Order Date", ...}
    mapping_json: dict = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    last_used_at: datetime = Field(default_factory=datetime.utcnow)
    created_at: datetime = Field(default_factory=datetime.utcnow)


class CsvUpload(SQLModel, table=True):
    """Tracciamento di un import CSV (per provenienza degli ordini)."""

    __tablename__ = "csv_upload"

    id: Optional[int] = Field(default=None, primary_key=True)
    filename: str = Field(max_length=255)
    uploaded_at: datetime = Field(default_factory=datetime.utcnow, index=True)
    row_count: int = 0
    mapping_json: dict = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    applied_template_id: Optional[int] = Field(default=None, foreign_key="csv_mapping_template.id")

    orders: list["PurchaseOrder"] = Relationship(
        back_populates="source_csv",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )


class PurchaseOrder(SQLModel, table=True):
    """Ordine di acquisto (header). Le righe sono in PurchaseOrderLine.
    Importato da CSV denormalizzato (1 riga = 1 PO line con dati header ripetuti)."""

    __tablename__ = "purchase_order"

    id: Optional[int] = Field(default=None, primary_key=True)
    numero_ordine: str = Field(max_length=100, index=True)
    data_ordine: date = Field(index=True)
    fornitore_ragione_sociale: str = Field(max_length=300, index=True)
    fornitore_piva: Optional[str] = Field(default=None, max_length=20, index=True)
    fornitore_indirizzo: Optional[str] = Field(default=None, sa_column=Column(Text))

    # Calcolato in fase di import: somma degli importo_riga delle line items.
    importo_totale: Decimal = Field(sa_column=Column(Numeric(14, 2), nullable=False))

    stato_ordine: PoStatus = Field(default=PoStatus.IGNOTO, index=True)
    riferimento_interno: Optional[str] = Field(default=None, max_length=200)
    note: Optional[str] = Field(default=None, sa_column=Column(Text))

    csv_upload_id: Optional[int] = Field(default=None, foreign_key="csv_upload.id", index=True)
    created_at: datetime = Field(default_factory=datetime.utcnow)

    source_csv: Optional[CsvUpload] = Relationship(back_populates="orders")
    lines: list["PurchaseOrderLine"] = Relationship(
        back_populates="purchase_order",
        sa_relationship_kwargs={
            "cascade": "all, delete-orphan",
            "order_by": "PurchaseOrderLine.riga_numero",
        },
    )
    matches: list["InvoiceOrderMatch"] = Relationship(
        back_populates="purchase_order",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )


class PurchaseOrderLine(SQLModel, table=True):
    """Riga di un ordine di acquisto."""

    __tablename__ = "purchase_order_line"

    id: Optional[int] = Field(default=None, primary_key=True)
    purchase_order_id: int = Field(foreign_key="purchase_order.id", index=True)
    riga_numero: int

    codice_articolo: Optional[str] = Field(default=None, max_length=100)
    descrizione: str = Field(sa_column=Column(Text, nullable=False))
    unita_misura: Optional[str] = Field(default=None, max_length=20)

    quantita: Decimal = Field(sa_column=Column(Numeric(14, 4), nullable=False))
    prezzo_unitario: Decimal = Field(sa_column=Column(Numeric(14, 4), nullable=False))
    sconto_percentuale: Optional[Decimal] = Field(default=None, sa_column=Column(Numeric(6, 2)))
    aliquota_iva: Decimal = Field(sa_column=Column(Numeric(5, 2), nullable=False))
    importo_riga: Decimal = Field(sa_column=Column(Numeric(14, 2), nullable=False))

    purchase_order: Optional[PurchaseOrder] = Relationship(back_populates="lines")
    line_matches: list["InvoiceLineOrderLineMatch"] = Relationship(
        back_populates="purchase_order_line",
        sa_relationship_kwargs={"cascade": "all, delete-orphan"},
    )


class InvoiceOrderMatch(SQLModel, table=True):
    """Match invoice ↔ purchase_order (HEADER-level). Tabella N:M.

    - 1 invoice può avere più match (copre più PO, oppure più candidati ambigui)
    - 1 PO può avere più match (fatturazione progressiva da più fatture)
    - `importo_match` è la quota della fattura imputata a questo specifico PO
      (in caso di multi-match parziali). Per match 1:1 = importo invoice/PO.
    - `confirmed_by_user=True` significa che l'utente ha esplicitamente accettato.
    """

    __tablename__ = "invoice_order_match"

    id: Optional[int] = Field(default=None, primary_key=True)
    invoice_id: int = Field(foreign_key="invoice.id", index=True)
    purchase_order_id: int = Field(foreign_key="purchase_order.id", index=True)

    importo_match: Decimal = Field(sa_column=Column(Numeric(14, 2), nullable=False))
    match_status: MatchType = Field(default=MatchType.AUTO_PROBABLE)  # status del match
    score: Decimal = Field(sa_column=Column(Numeric(5, 2), nullable=False))  # 0.00 - 100.00
    confirmed_by_user: bool = Field(default=False)
    note: Optional[str] = Field(default=None, sa_column=Column(Text))
    created_at: datetime = Field(default_factory=datetime.utcnow)

    invoice: Optional[Invoice] = Relationship(back_populates="matches")
    purchase_order: Optional[PurchaseOrder] = Relationship(back_populates="matches")


class InvoiceLineOrderLineMatch(SQLModel, table=True):
    """Match riga fattura ↔ riga ordine (LINE-level, v1.5).

    Una invoice_line può avere ≥0 line_matches (a uno o più PO lines).
    Score basato su fuzzy descrizione + tolleranza quantità/prezzo.
    """

    __tablename__ = "invoice_line_order_line_match"

    id: Optional[int] = Field(default=None, primary_key=True)
    invoice_line_id: int = Field(foreign_key="invoice_line.id", index=True)
    purchase_order_line_id: int = Field(foreign_key="purchase_order_line.id", index=True)

    match_type: LineMatchType = Field(default=LineMatchType.FUZZY_DESCRIPTION)
    score: Decimal = Field(sa_column=Column(Numeric(5, 2), nullable=False))  # 0-100
    note: Optional[str] = Field(default=None, sa_column=Column(Text))
    created_at: datetime = Field(default_factory=datetime.utcnow)

    invoice_line: Optional[InvoiceLine] = Relationship(back_populates="line_matches")
    purchase_order_line: Optional[PurchaseOrderLine] = Relationship(back_populates="line_matches")


# ====================================================================
# APP SETTINGS (chiave-valore persistente — solo desktop)
# ====================================================================


class AppSetting(SQLModel, table=True):
    """Key-value store per settings dell'app salvate in DB invece che in .env.
    Usato principalmente per la API key OpenAI (offuscata base64) ma estendibile.
    """

    __tablename__ = "app_settings"

    key: str = Field(primary_key=True, max_length=100)
    value: Optional[str] = Field(default=None, sa_column=Column(Text))
    updated_at: datetime = Field(default_factory=datetime.utcnow)
