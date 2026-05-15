"""Classifica le righe di una fattura sulle categorie foglia del piano dei conti."""

from decimal import Decimal

from loguru import logger
from sqlmodel import Session, select

from src.db.models import Category, Invoice, InvoiceLine
from src.db.session import engine
from src.services.llm_service import LLMService


def get_leaf_categories(session: Session) -> list[Category]:
    """Ritorna le categorie senza figli (foglie), ordinate per codice.
    Solo le foglie sono assegnabili a una riga (le sezioni 1/2/3/4 e le famiglie
    intermedie sono solo strutturali)."""
    all_cats = session.exec(select(Category).order_by(Category.codice)).all()
    parents = {c.parent_id for c in all_cats if c.parent_id is not None}
    return [c for c in all_cats if c.id not in parents]


def classify_invoice_lines(invoice_id: int) -> None:
    """Chiama il LLM per assegnare una categoria a ogni riga della fattura.

    Eseguito in background. Aggiorna `categoria_id`, `categoria_confidence`,
    `categoria_motivazione` su ciascuna InvoiceLine.
    """
    logger.info(f"[invoice {invoice_id}] Avvio classificazione righe")

    with Session(engine) as session:
        invoice = session.get(Invoice, invoice_id)
        if invoice is None:
            logger.error(f"[invoice {invoice_id}] non trovata, abort classificazione")
            return
        if invoice.data is None:
            logger.error(f"[invoice {invoice_id}] dati non estratti, abort classificazione")
            return
        if not invoice.lines:
            logger.warning(f"[invoice {invoice_id}] nessuna riga da classificare")
            return

        leaves = get_leaf_categories(session)
        if not leaves:
            logger.error("Nessuna categoria foglia disponibile (DB vuoto?)")
            return

        lines_payload = [
            {
                "riga_numero": ln.riga_numero,
                "titolo": ln.titolo,
                "descrizione": ln.descrizione,
            }
            for ln in invoice.lines
        ]
        cats_payload = [
            {"codice": c.codice, "nome": c.nome, "descrizione": c.descrizione or ""}
            for c in leaves
        ]
        emittente = invoice.data.emittente_ragione_sociale

        try:
            result = LLMService().classify_lines(
                lines=lines_payload,
                categories=cats_payload,
                emittente=emittente,
            )
        except Exception as e:
            logger.exception(f"[invoice {invoice_id}] classificazione FALLITA: {e}")
            # Non altero status della fattura: la classificazione è uno step opzionale.
            # L'errore viene loggato; l'utente vede semplicemente che le righe non sono classificate.
            raise

        # Mappa codice → category id per matching veloce
        code_to_id = {c.codice: c.id for c in leaves}

        # Risalvo gli aggiornamenti
        n_ok = 0
        n_warn = 0
        for cls in result.classifications:
            line = next(
                (ln for ln in invoice.lines if ln.riga_numero == cls.riga_numero), None
            )
            if line is None:
                logger.warning(
                    f"[invoice {invoice_id}] classificazione per riga inesistente: {cls.riga_numero}"
                )
                n_warn += 1
                continue
            cat_id = code_to_id.get(cls.categoria_codice)
            if cat_id is None:
                logger.warning(
                    f"[invoice {invoice_id}] categoria non foglia/inesistente: {cls.categoria_codice}"
                )
                n_warn += 1
                continue
            line.categoria_id = cat_id
            line.categoria_confidence = Decimal(str(round(cls.confidence, 3)))
            line.categoria_motivazione = cls.motivazione
            session.add(line)
            n_ok += 1

        session.commit()
        logger.info(
            f"[invoice {invoice_id}] classificazione completata: "
            f"{n_ok} righe ok, {n_warn} warning"
        )
