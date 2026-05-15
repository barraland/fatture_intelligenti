"""Import CSV per ordini di acquisto (formato denormalizzato).

Ogni riga del CSV = 1 line item di un PO, con i campi header ripetuti.
Le righe con lo stesso `numero_ordine` vengono raggruppate:
- L'header viene preso dalla PRIMA riga del gruppo (eventuali incoerenze loggate)
- `importo_totale` = sum(importo_riga) del gruppo

Caratteristiche:
- Auto-detect encoding (UTF-8 → cp1252 → ISO-8859-1 → chardet)
- Auto-detect delimitatore (, ; \\t |)
- Parsing decimali italiani (1.234,56 vs 1234.56)
- Parsing date in vari formati (DD/MM/YYYY, ISO, ecc.)
- Mapping diviso in 2 sezioni: HEADER_FIELDS (ripetuti) + LINE_FIELDS (per riga)
"""

import csv
import hashlib
from collections import OrderedDict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import StringIO

import chardet


# Header del PO: 1 valore per ordine (può essere ripetuto su tutte le righe del CSV)
HEADER_FIELDS: dict[str, dict] = {
    "numero_ordine": {"label": "Numero ordine", "required": True},
    "data_ordine": {"label": "Data ordine", "required": True},
    "fornitore_ragione_sociale": {"label": "Fornitore (ragione sociale)", "required": True},
    "fornitore_piva": {"label": "P.IVA fornitore", "required": False},
    "fornitore_indirizzo": {"label": "Indirizzo fornitore", "required": False},
    "stato_ordine": {"label": "Stato ordine", "required": False},
    "riferimento_interno": {"label": "Riferimento interno", "required": False},
    "note_ordine": {"label": "Note ordine", "required": False},
}

# Line item: 1 valore per riga d'ordine
LINE_FIELDS: dict[str, dict] = {
    "riga_numero": {"label": "Numero riga", "required": False},  # se assente, lo genero
    "codice_articolo": {"label": "Codice articolo", "required": False},
    "descrizione_articolo": {"label": "Descrizione articolo", "required": True},
    "unita_misura": {"label": "Unità di misura", "required": False},
    "quantita": {"label": "Quantità", "required": True},
    "prezzo_unitario": {"label": "Prezzo unitario", "required": True},
    "sconto_percentuale": {"label": "Sconto %", "required": False},
    "aliquota_iva": {"label": "Aliquota IVA %", "required": True},
    "importo_riga": {"label": "Importo riga", "required": True},
}


# --------------------------- Helpers low-level ---------------------------


def detect_encoding(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "iso-8859-1"):
        try:
            data.decode(enc)
            return enc
        except UnicodeDecodeError:
            continue
    result = chardet.detect(data)
    return result.get("encoding") or "iso-8859-1"


def headers_signature(headers: list[str]) -> str:
    """Hash dei nomi colonne (per auto-detect template riusabile)."""
    normalized = sorted(h.strip().lower() for h in headers if h and h.strip())
    return hashlib.sha1("|".join(normalized).encode("utf-8")).hexdigest()


def _sniff_dialect(text_sample: str) -> type[csv.Dialect]:
    try:
        return csv.Sniffer().sniff(text_sample, delimiters=",;\t|")
    except csv.Error:
        class _D(csv.Dialect):
            delimiter = ","
            quotechar = '"'
            doublequote = True
            skipinitialspace = True
            lineterminator = "\n"
            quoting = csv.QUOTE_MINIMAL
        return _D


def read_csv_preview(
    file_bytes: bytes,
    max_rows: int = 5,
) -> tuple[list[str], list[dict], str, str]:
    encoding = detect_encoding(file_bytes)
    text = file_bytes.decode(encoding, errors="replace")
    dialect = _sniff_dialect(text[:4096])
    reader = csv.DictReader(StringIO(text), dialect=dialect)
    headers = [h for h in (reader.fieldnames or []) if h is not None]
    sample: list[dict] = []
    for i, row in enumerate(reader):
        if i >= max_rows:
            break
        sample.append({k: v for k, v in row.items() if k is not None})
    return headers, sample, encoding, dialect.delimiter  # type: ignore[attr-defined]


def parse_italian_decimal(s: str | None) -> Decimal | None:
    if s is None:
        return None
    s = s.strip()
    if not s:
        return None
    for ch in ("€", "EUR", "eur", " ", "\xa0", "'"):
        s = s.replace(ch, "")
    if not s:
        return None
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return Decimal(s)
    except InvalidOperation:
        return None


def parse_date_flexible(s: str | None) -> date | None:
    if not s:
        return None
    s = s.strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y",
                "%Y/%m/%d", "%d/%m/%y", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


# --------------------------- Parse denormalizzato ---------------------------


def parse_orders(
    file_bytes: bytes,
    mapping: dict[str, str],
) -> tuple[list[dict], list[str]]:
    """Parser CSV denormalizzato.

    Args:
        file_bytes: contenuto raw del CSV
        mapping: {field_standard: column_csv_name} — copre sia HEADER_FIELDS che LINE_FIELDS

    Returns:
        (orders, errors) dove orders = [
            {
                # header del PO
                "numero_ordine": "...", "data_ordine": date, ..., "importo_totale": Decimal,
                # liste di righe
                "lines": [{"riga_numero": int, "descrizione": str, ...}, ...]
            },
            ...
        ]
    """
    encoding = detect_encoding(file_bytes)
    text = file_bytes.decode(encoding, errors="replace")
    dialect = _sniff_dialect(text[:4096])
    reader = csv.DictReader(StringIO(text), dialect=dialect)

    # Raggruppo per numero_ordine preservando l'ordine di apparizione
    groups: "OrderedDict[str, dict]" = OrderedDict()
    errors: list[str] = []

    for row_idx, row in enumerate(reader, start=2):  # riga 1 = headers
        # Estraggo numero_ordine (chiave di gruppo)
        num_col = mapping.get("numero_ordine")
        if not num_col:
            errors.append(f"Riga {row_idx}: mapping mancante per numero_ordine")
            continue
        numero_ordine = (row.get(num_col) or "").strip()
        if not numero_ordine:
            errors.append(f"Riga {row_idx}: numero_ordine vuoto, riga saltata")
            continue

        # ---- Header (estratti dalla 1° riga del gruppo, controllo coerenza sulle successive)
        header_values = _extract_header(row, mapping, row_idx, errors)
        if header_values is None:
            continue  # errori già registrati

        # ---- Line item
        line_values = _extract_line(row, mapping, row_idx, errors)
        if line_values is None:
            continue

        # Inserisco nel gruppo
        if numero_ordine not in groups:
            groups[numero_ordine] = {**header_values, "lines": []}
        else:
            # Controllo coerenza header: avviso ma non blocco
            grp = groups[numero_ordine]
            for k in ("data_ordine", "fornitore_piva"):
                if header_values.get(k) and grp.get(k) and header_values[k] != grp[k]:
                    errors.append(
                        f"Riga {row_idx}: incoerenza {k} su ordine {numero_ordine} "
                        f"({grp[k]!r} vs {header_values[k]!r}); mantengo il primo valore"
                    )

        # Auto-numero riga se non fornito
        if line_values.get("riga_numero") is None:
            line_values["riga_numero"] = len(groups[numero_ordine]["lines"]) + 1

        groups[numero_ordine]["lines"].append(line_values)

    # Calcolo importo_totale per ogni gruppo + validazione finale
    orders = []
    for num, grp in groups.items():
        if not grp["lines"]:
            errors.append(f"Ordine {num}: nessuna riga valida, saltato")
            continue
        grp["importo_totale"] = sum(
            (ln["importo_riga"] for ln in grp["lines"]),
            Decimal("0"),
        )
        orders.append(grp)

    return orders, errors


def _extract_header(
    row: dict,
    mapping: dict[str, str],
    row_idx: int,
    errors: list[str],
) -> dict | None:
    """Estrae i campi header dalla riga. Ritorna None se manca un required."""
    out: dict = {}

    # numero_ordine già validato dal chiamante
    col = mapping.get("numero_ordine")
    out["numero_ordine"] = (row.get(col, "") or "").strip()  # type: ignore[arg-type]

    # data_ordine (required)
    col = mapping.get("data_ordine")
    if not col:
        errors.append(f"Riga {row_idx}: mapping mancante per data_ordine")
        return None
    raw = (row.get(col) or "").strip()
    d = parse_date_flexible(raw)
    if d is None:
        errors.append(f"Riga {row_idx}: data_ordine non valida {raw!r}, riga saltata")
        return None
    out["data_ordine"] = d

    # fornitore_ragione_sociale (required)
    col = mapping.get("fornitore_ragione_sociale")
    if not col:
        errors.append(f"Riga {row_idx}: mapping mancante per fornitore_ragione_sociale")
        return None
    name = (row.get(col) or "").strip()
    if not name:
        errors.append(f"Riga {row_idx}: fornitore_ragione_sociale vuoto, riga saltata")
        return None
    out["fornitore_ragione_sociale"] = name

    # opzionali
    for fname in ("fornitore_piva", "fornitore_indirizzo", "riferimento_interno",
                  "stato_ordine", "note_ordine"):
        col = mapping.get(fname)
        if col:
            v = (row.get(col) or "").strip()
            out[fname] = v if v else None

    return out


def _extract_line(
    row: dict,
    mapping: dict[str, str],
    row_idx: int,
    errors: list[str],
) -> dict | None:
    """Estrae i campi line item dalla riga."""
    out: dict = {}

    # descrizione (required)
    col = mapping.get("descrizione_articolo")
    if not col:
        errors.append(f"Riga {row_idx}: mapping mancante per descrizione_articolo")
        return None
    desc = (row.get(col) or "").strip()
    if not desc:
        errors.append(f"Riga {row_idx}: descrizione vuota, riga saltata")
        return None
    out["descrizione"] = desc

    # Required numerici: quantita, prezzo_unitario, aliquota_iva, importo_riga
    for fname in ("quantita", "prezzo_unitario", "aliquota_iva", "importo_riga"):
        col = mapping.get(fname)
        if not col:
            errors.append(f"Riga {row_idx}: mapping mancante per {fname}")
            return None
        raw = (row.get(col) or "").strip()
        if not raw:
            errors.append(f"Riga {row_idx}: {fname} vuoto, riga saltata")
            return None
        dec = parse_italian_decimal(raw)
        if dec is None:
            errors.append(f"Riga {row_idx}: {fname} non numerico {raw!r}")
            return None
        out[fname] = dec

    # Opzionali
    for fname in ("codice_articolo", "unita_misura"):
        col = mapping.get(fname)
        if col:
            v = (row.get(col) or "").strip()
            out[fname] = v if v else None

    # riga_numero: se mappato lo parso, altrimenti il chiamante lo auto-assegna
    col = mapping.get("riga_numero")
    if col:
        raw = (row.get(col) or "").strip()
        try:
            out["riga_numero"] = int(raw) if raw else None
        except ValueError:
            out["riga_numero"] = None

    # sconto opzionale
    col = mapping.get("sconto_percentuale")
    if col:
        raw = (row.get(col) or "").strip()
        out["sconto_percentuale"] = parse_italian_decimal(raw) if raw else None

    return out
