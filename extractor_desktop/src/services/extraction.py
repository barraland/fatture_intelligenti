"""Orchestrazione end-to-end del processing di una fattura."""

from datetime import date, datetime
from decimal import Decimal

from loguru import logger
from sqlmodel import Session, select

from src.db.models import Invoice, InvoiceData, InvoiceDeadline, InvoiceLine, ProcessingStatus
from src.db.session import engine
from src.schemas.invoice import InvoiceExtraction
from src.services.llm_service import LLMService
from src.services.pdf_service import PDFService

# Import lazy nella funzione per evitare cicli (extraction → classification → llm_service è già lineare,
# ma teniamolo isolato così il modulo classification può essere refactored indipendentemente).


def _to_decimal(value: float | int | None) -> Decimal | None:
    """Converte float→Decimal senza errori di precisione (passa via str)."""
    if value is None:
        return None
    return Decimal(str(value)).quantize(Decimal("0.0001"))


def _parse_date(s: str | None) -> date | None:
    if not s:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        logger.warning(f"Data ISO non valida: {s!r}, ignoro")
        return None


def _save_extraction(session: Session, invoice: Invoice, ext: InvoiceExtraction) -> None:
    """Crea InvoiceData + InvoiceLine partendo dal payload del LLM."""
    data_emissione = _parse_date(ext.documento.data_emissione)
    if data_emissione is None:
        raise ValueError(f"Data emissione mancante o non valida: {ext.documento.data_emissione!r}")

    data = InvoiceData(
        invoice_id=invoice.id,  # type: ignore[arg-type]
        tipo_documento=ext.documento.tipo,
        numero=ext.documento.numero,
        data_emissione=data_emissione,

        emittente_ragione_sociale=ext.emittente.ragione_sociale,
        emittente_partita_iva=ext.emittente.partita_iva,
        emittente_codice_fiscale=ext.emittente.codice_fiscale,
        emittente_indirizzo=ext.emittente.indirizzo or "",

        destinatario_ragione_sociale=ext.destinatario.ragione_sociale,
        destinatario_partita_iva=ext.destinatario.partita_iva,
        destinatario_codice_fiscale=ext.destinatario.codice_fiscale,
        destinatario_indirizzo=ext.destinatario.indirizzo or "",

        totale_imponibile=_to_decimal(ext.totali.imponibile),
        totale_iva=_to_decimal(ext.totali.iva_totale),
        totale_documento=_to_decimal(ext.totali.totale_documento),
        ritenuta_acconto_importo=_to_decimal(ext.totali.ritenuta_acconto),
        bollo_importo=_to_decimal(ext.totali.bollo),
        netto_a_pagare=_to_decimal(ext.totali.netto_a_pagare),

        note=ext.note,

        modalita_pagamento_tipo=ext.pagamento.modalita,
        modalita_pagamento_iban=ext.pagamento.iban,
        modalita_pagamento_causale=ext.pagamento.causale,

        split_payment=ext.flags.split_payment,
        reverse_charge=ext.flags.reverse_charge,
        regime_forfettario=ext.flags.regime_forfettario,

        riferimento_ordine=ext.riferimento_ordine,

        raw_llm_response=ext.model_dump(mode="json"),
        confidence_scores=ext.confidence.model_dump(),
    )
    session.add(data)

    for i, riga in enumerate(ext.righe, start=1):
        line = InvoiceLine(
            invoice_id=invoice.id,  # type: ignore[arg-type]
            riga_numero=i,
            codice=riga.codice,
            titolo=riga.titolo,
            descrizione=riga.descrizione,
            unita_misura=riga.unita_misura,
            quantita=_to_decimal(riga.quantita),
            prezzo_unitario=_to_decimal(riga.prezzo_unitario),
            sconto_percentuale=_to_decimal(riga.sconto_percentuale),
            aliquota_iva=_to_decimal(riga.aliquota_iva),
            importo_imponibile=_to_decimal(riga.importo_imponibile),
        )
        session.add(line)

    # Scadenze (0, 1, o N a livello fattura)
    for i, sc in enumerate(ext.scadenze, start=1):
        data_sc = _parse_date(sc.data)
        if data_sc is None:
            logger.warning(f"[invoice {invoice.id}] scadenza #{i} con data non valida {sc.data!r}, skip")
            continue
        deadline = InvoiceDeadline(
            invoice_id=invoice.id,  # type: ignore[arg-type]
            numero=i,
            data=data_sc,
            importo=_to_decimal(sc.importo),
            note=sc.note,
        )
        session.add(deadline)


def process_invoice(invoice_id: int) -> None:
    """Pipeline completa: PDF → testo/vision → LLM → save.

    Pensata per essere eseguita in background. Aggiorna lo status dell'Invoice
    in DB (uploaded → processing → extracted|error).
    """
    logger.info(f"[invoice {invoice_id}] Avvio processing")

    # 1. Marca come "processing"
    with Session(engine) as session:
        invoice = session.get(Invoice, invoice_id)
        if invoice is None:
            logger.error(f"[invoice {invoice_id}] non trovata in DB, abort")
            return
        invoice.processing_status = ProcessingStatus.PROCESSING
        session.add(invoice)
        session.commit()
        file_path = invoice.file_path

    # 2. Estrazione + LLM
    try:
        text, has_good_text = PDFService.extract_text(file_path)
        images = None if has_good_text else PDFService.convert_to_images(file_path)
        if not has_good_text:
            logger.info(f"[invoice {invoice_id}] testo scarso, attivo vision fallback")

        llm = LLMService()
        extraction = llm.extract_invoice(text, images)

        # 3. Salvataggio
        with Session(engine) as session:
            invoice = session.get(Invoice, invoice_id)
            if invoice is None:
                logger.error(f"[invoice {invoice_id}] sparita durante processing, abort")
                return
            # Cancello eventuali dati precedenti (caso reprocess)
            invoice.data = None
            for line in session.exec(
                select(InvoiceLine).where(InvoiceLine.invoice_id == invoice_id)
            ):
                session.delete(line)
            for dl in session.exec(
                select(InvoiceDeadline).where(InvoiceDeadline.invoice_id == invoice_id)
            ):
                session.delete(dl)
            session.flush()

            _save_extraction(session, invoice, extraction)

            invoice.processing_status = ProcessingStatus.EXTRACTED
            invoice.extracted_at = datetime.utcnow()
            invoice.error_message = None
            session.add(invoice)
            session.commit()

        logger.info(f"[invoice {invoice_id}] estrazione completata OK")

        # Auto-classificazione delle righe (best-effort: errori loggati ma non
        # cambiano lo status EXTRACTED). L'utente può comunque ri-cliccare
        # "Classifica righe" o cambiare le categorie manualmente dal dettaglio.
        try:
            from src.services.classification import classify_invoice_lines
            classify_invoice_lines(invoice_id)
        except Exception as e:
            logger.warning(
                f"[invoice {invoice_id}] auto-classificazione fallita "
                f"(estrazione resta valida): {e}"
            )

        # Auto-riconciliazione con PO esistenti (best-effort).
        try:
            from src.services.matching import reconcile_single_invoice_bg
            reconcile_single_invoice_bg(invoice_id)
        except Exception as e:
            logger.warning(
                f"[invoice {invoice_id}] auto-riconciliazione fallita: {e}"
            )

    except Exception as e:
        logger.exception(f"[invoice {invoice_id}] processing FALLITO: {e}")
        with Session(engine) as session:
            invoice = session.get(Invoice, invoice_id)
            if invoice is not None:
                invoice.processing_status = ProcessingStatus.ERROR
                invoice.error_message = str(e)[:500]
                session.add(invoice)
                session.commit()
