"""CLI per il generatore di fatture italiane."""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

import click
from pydantic import ValidationError

from .models import Fattura
from .renderer import render_pdf

logger = logging.getLogger("invoice_gen")

# Cartella di output di default. Configurabile via env INVOICE_OUTPUT_DIR.
DEFAULT_OUTPUT_DIR = Path(
    os.environ.get(
        "INVOICE_OUTPUT_DIR",
        "/mnt/e/ML_STUFF/FATTURE_INTELLIGENTI/fatture_di_esempio",
    )
)


def _setup_logging(verbose: bool) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(levelname)s: %(message)s",
    )
    # Silenzia i log verbosi di WeasyPrint, fontTools e subsetting
    if not verbose:
        for name in ("weasyprint", "fontTools", "fontTools.subset",
                      "fontTools.ttLib", "fontTools.misc"):
            logging.getLogger(name).setLevel(logging.ERROR)


def _read_json(json_path: Path) -> object:
    """Legge un file JSON, ritornandone il contenuto deserializzato."""
    try:
        return json.loads(json_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise click.ClickException(
            f"JSON non valido in '{json_path}': {e.msg} (linea {e.lineno}, colonna {e.colno})"
        )
    except FileNotFoundError:
        raise click.ClickException(f"File non trovato: '{json_path}'")


def _load_fatture(json_path: Path) -> list[Fattura]:
    """Carica un file JSON e ritorna una lista di Fattura.

    Formati accettati:
    - `{...}`                         → 1 fattura
    - `[{...}, {...}]`                → N fatture (lista)
    - `{"fatture": [{...}, {...}]}`   → N fatture (wrapped)

    Se il file è vuoto, ritorna lista vuota con messaggio.
    """
    raw = json_path.read_text(encoding="utf-8").strip()
    if not raw:
        raise click.ClickException(f"File '{json_path}' è vuoto.")

    data = _read_json(json_path)

    if isinstance(data, dict) and "fatture" in data and isinstance(data["fatture"], list):
        items = data["fatture"]
    elif isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        items = [data]
    else:
        raise click.ClickException(
            f"Formato non riconosciuto in '{json_path}'. Atteso: oggetto fattura, "
            "lista di fatture, o oggetto con chiave 'fatture': [...]"
        )

    fatture: list[Fattura] = []
    errors: list[str] = []
    for idx, item in enumerate(items, start=1):
        try:
            fatture.append(Fattura.model_validate(item))
        except ValidationError as e:
            for err in e.errors():
                loc = " -> ".join(str(l) for l in err["loc"])
                errors.append(f"  Fattura #{idx} → {loc}: {err['msg']}")
    if errors:
        raise click.ClickException(
            f"Errori di validazione in '{json_path}':\n" + "\n".join(errors)
        )
    return fatture


def _load_fattura(json_path: Path) -> Fattura:
    """Wrapper backward-compat: carica e ritorna UNA sola fattura.
    Solleva errore se il file ne contiene più di una."""
    fatture = _load_fatture(json_path)
    if len(fatture) != 1:
        raise click.ClickException(
            f"'{json_path}' contiene {len(fatture)} fatture. "
            "Usa il comando 'generate' senza opzione -o per generarle tutte automaticamente."
        )
    return fatture[0]


def _safe_slug(s: str) -> str:
    """Trasforma '2025/042' → '2025-042', adatta per filename."""
    out = []
    for ch in s:
        if ch.isalnum() or ch in "-_":
            out.append(ch)
        elif ch in "/\\ ":
            out.append("-")
    return "".join(out).strip("-") or "fattura"


@click.group()
@click.option("-v", "--verbose", is_flag=True, help="Output verboso (debug).")
@click.option("--lenient", is_flag=True, default=False,
              help="Salta i check di cifra di verifica P.IVA/CF/IBAN (utile per dataset di test).")
def cli(verbose: bool, lenient: bool) -> None:
    """Generatore di fatture italiane in PDF."""
    _setup_logging(verbose)
    if lenient:
        os.environ["INVOICE_LENIENT"] = "1"


@cli.command()
@click.argument("json_path", type=click.Path(exists=True, path_type=Path))
@click.option("-o", "--output", type=click.Path(path_type=Path), default=None,
              help=(
                  f"Solo per JSON con 1 fattura: percorso del PDF (default {DEFAULT_OUTPUT_DIR}/<nome>.pdf). "
                  "Per JSON multi-fattura usa -d/--output-dir."
              ))
@click.option("-d", "--output-dir", type=click.Path(path_type=Path), default=None,
              help=f"Cartella per multi-fattura. Default: {DEFAULT_OUTPUT_DIR}")
@click.option("-t", "--template", default="default.html",
              help="Nome del template HTML da usare.")
def generate(json_path: Path, output: Path | None, output_dir: Path | None, template: str) -> None:
    """Genera uno o più PDF da un file JSON fattura.

    Il JSON può essere: un singolo oggetto fattura, una lista di fatture,
    oppure un oggetto wrapped come {"fatture": [...]}.
    """
    fatture = _load_fatture(json_path)
    if not fatture:
        raise click.ClickException("Nessuna fattura nel file.")

    out_dir = output_dir or DEFAULT_OUTPUT_DIR

    # Caso 1 fattura: rispetto il -o se passato
    if len(fatture) == 1:
        fattura = fatture[0]
        if output is None:
            output = out_dir / f"{_safe_slug(fattura.numero)}.pdf"
        render_pdf(fattura, output, template_name=template)
        click.echo(f"PDF generato: {output}")
        return

    # Caso multi-fattura: una PDF per ognuna, nominata col numero della fattura
    if output is not None:
        click.echo(
            "AVVISO: -o ignorato perché il JSON contiene più fatture; uso la cartella di output.",
            err=True,
        )
    click.echo(f"Output: {out_dir} ({len(fatture)} fatture)")
    ok = 0
    fail = 0
    used_names: set[str] = set()
    for idx, fattura in enumerate(fatture, start=1):
        slug = _safe_slug(fattura.numero)
        name = f"{slug}.pdf"
        # disambigua su numeri duplicati
        n_dup = 1
        while name in used_names:
            n_dup += 1
            name = f"{slug}__{n_dup}.pdf"
        used_names.add(name)
        out = out_dir / name
        try:
            render_pdf(fattura, out, template_name=template)
            click.echo(f"  OK: {name}")
            ok += 1
        except Exception as e:
            click.echo(f"  ERRORE fattura #{idx} ({fattura.numero}): {e}", err=True)
            fail += 1
    click.echo(f"\nCompletato: {ok} generati, {fail} errori in {out_dir}")


@cli.command()
@click.argument("json_path", type=click.Path(exists=True, path_type=Path))
def validate(json_path: Path) -> None:
    """Valida un file JSON (1 o più fatture) senza generare PDF."""
    fatture = _load_fatture(json_path)
    if not fatture:
        click.echo("Nessuna fattura nel file.")
        return
    click.echo(f"{len(fatture)} fattura/e valida/e in '{json_path.name}':")
    for idx, fattura in enumerate(fatture, start=1):
        click.echo(f"  #{idx} '{fattura.numero}' — {fattura.emittente.ragione_sociale} → "
                   f"{fattura.destinatario.ragione_sociale} · {len(fattura.righe)} righe · "
                   f"totale {fattura.totale_documento} € · netto {fattura.netto_a_pagare} €")


@cli.command()
@click.argument("folder", type=click.Path(exists=True, file_okay=False, path_type=Path))
@click.option("-o", "--output-dir", type=click.Path(path_type=Path), default=DEFAULT_OUTPUT_DIR,
              help=f"Cartella di output per i PDF. Default: {DEFAULT_OUTPUT_DIR}")
@click.option("-t", "--template", default="default.html",
              help="Nome del template HTML da usare.")
def batch(folder: Path, output_dir: Path, template: str) -> None:
    """Genera PDF per tutti i JSON in una cartella (anche multi-fattura).

    Ogni file JSON può contenere 1 fattura, una lista di fatture, oppure il
    formato wrapped `{"fatture": [...]}`. I PDF vengono nominati col numero
    della fattura (eventualmente disambiguato con __2, __3 in caso di duplicati).
    """
    json_files = sorted(folder.glob("*.json"))
    if not json_files:
        click.echo(f"Nessun file JSON trovato in '{folder}'.")
        return

    click.echo(f"Output: {output_dir}")
    ok = 0
    fail = 0
    used_names: set[str] = set()
    for jf in json_files:
        try:
            fatture = _load_fatture(jf)
        except click.ClickException as e:
            click.echo(f"  ERRORE: {jf.name} - {e.message}", err=True)
            fail += 1
            continue

        for idx, fattura in enumerate(fatture, start=1):
            slug = _safe_slug(fattura.numero)
            name = f"{slug}.pdf"
            n_dup = 1
            while name in used_names:
                n_dup += 1
                name = f"{slug}__{n_dup}.pdf"
            used_names.add(name)
            out = output_dir / name
            try:
                render_pdf(fattura, out, template_name=template)
                click.echo(f"  OK: {jf.name} #{idx} → {name}")
                ok += 1
            except Exception as e:
                click.echo(f"  ERRORE: {jf.name} #{idx} ({fattura.numero}): {e}", err=True)
                fail += 1

    click.echo(f"\nCompletato: {ok} generati, {fail} errori in {output_dir}")


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
