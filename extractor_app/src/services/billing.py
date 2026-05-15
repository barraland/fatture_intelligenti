"""Stato fatturazione di un purchase_order, derivato dai match validi.

Match validi = quelli su cui ha senso contare l'`importo_match` come "quota già fatturata":
- match confermati dall'utente (confirmed_by_user)
- match automatici con alta confidenza (AUTO_CERTAIN, AUTO_PARTIAL)
- match manuali (MANUAL)

Escludo gli AUTO_PROBABLE perché ancora da rivedere — non vogliamo "anticipare"
contabilizzazione su match incerti.
"""

from decimal import Decimal

from src.db.models import MatchType, PurchaseOrder


VALID_MATCH_TYPES = (MatchType.AUTO_CERTAIN, MatchType.AUTO_PARTIAL, MatchType.MANUAL)
EPSILON = Decimal("0.01")  # tolleranza arrotondamento centesimi


def compute_billing_status(po: PurchaseOrder) -> dict:
    """Ritorna dict con: status, billed, total, remaining, n_invoices.

    status ∈ {"non_fatturato", "parziale", "completo", "sovra_fatturato"}
    """
    valid = [
        m for m in po.matches
        if m.confirmed_by_user or m.match_status in VALID_MATCH_TYPES
    ]
    billed = sum((m.importo_match for m in valid), Decimal("0"))
    total = po.importo_totale or Decimal("0")

    if total <= 0:
        return {
            "status": "non_fatturato",
            "billed": billed,
            "total": total,
            "remaining": Decimal("0"),
            "n_invoices": len(valid),
        }

    if billed <= EPSILON:
        status = "non_fatturato"
    elif abs(billed - total) <= EPSILON:
        status = "completo"
    elif billed < total:
        status = "parziale"
    else:  # billed > total + epsilon
        status = "sovra_fatturato"

    return {
        "status": status,
        "billed": billed,
        "total": total,
        "remaining": total - billed,
        "n_invoices": len(valid),
    }


def get_orders_billing(pos: list[PurchaseOrder]) -> dict[int, dict]:
    """Versione bulk: dict[po.id → info]."""
    return {po.id: compute_billing_status(po) for po in pos}


def bucket_counts(billing: dict[int, dict]) -> dict[str, int]:
    """Conteggio PO per ogni bucket fatturazione."""
    counts = {
        "all": len(billing),
        "non_fatturato": 0,
        "parziale": 0,
        "completo": 0,
        "sovra_fatturato": 0,
    }
    for info in billing.values():
        counts[info["status"]] = counts.get(info["status"], 0) + 1
    return counts
