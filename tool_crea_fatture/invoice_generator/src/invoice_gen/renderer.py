"""Rendering HTML e generazione PDF delle fatture."""

from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Optional

import jinja2
from markupsafe import Markup
from weasyprint import HTML

from .models import Fattura

logger = logging.getLogger(__name__)

TEMPLATES_DIR = Path(__file__).parent / "templates"


def _format_money(value: Decimal | int | float) -> str:
    """Formatta un importo in formato italiano: € 1.234,56"""
    d = Decimal(str(value)).quantize(Decimal("0.01"))
    sign = "-" if d < 0 else ""
    d = abs(d)
    int_part = int(d)
    dec_part = str(d).split(".")[1] if "." in str(d) else "00"
    # Aggiungi separatore migliaia
    int_str = f"{int_part:,}".replace(",", ".")
    return f"{sign}€ {int_str},{dec_part}"


def _format_date(value: date) -> str:
    """Formatta una data in formato gg/mm/aaaa."""
    return value.strftime("%d/%m/%Y")


def _format_qty(value: Decimal | int | float) -> str:
    """Formatta una quantità con virgola decimale."""
    d = Decimal(str(value))
    # Rimuovi zeri finali non necessari
    normalized = d.normalize()
    if normalized == int(normalized):
        return str(int(normalized))
    return str(normalized).replace(".", ",")


def _format_pct(value: Decimal | int | float) -> str:
    """Formatta una percentuale: 22,00%"""
    d = Decimal(str(value))
    normalized = d.normalize()
    if normalized == int(normalized):
        return f"{int(normalized)}%"
    return f"{str(normalized).replace('.', ',')}%"


def _nl2br(value: str) -> Markup:
    """Converte newline in <br>."""
    return Markup(str(value).replace("\n", "<br>\n"))


def _create_jinja_env(template_dir: Optional[Path] = None) -> jinja2.Environment:
    """Crea un ambiente Jinja2 con i filtri personalizzati."""
    tpl_dir = template_dir or TEMPLATES_DIR
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(tpl_dir)),
        autoescape=True,
    )
    env.filters["format_money"] = _format_money
    env.filters["format_date"] = _format_date
    env.filters["format_qty"] = _format_qty
    env.filters["format_pct"] = _format_pct
    env.filters["nl2br"] = _nl2br
    return env


def render_html(fattura: Fattura, template_name: str = "default.html",
                template_dir: Optional[Path] = None) -> str:
    """Genera l'HTML della fattura a partire dal template."""
    env = _create_jinja_env(template_dir)
    template = env.get_template(template_name)
    html = template.render(fattura=fattura)
    logger.debug("HTML generato per fattura %s", fattura.numero)
    return html


def render_pdf(fattura: Fattura, output_path: Path,
               template_name: str = "default.html",
               template_dir: Optional[Path] = None) -> Path:
    """Genera il PDF della fattura e lo salva nel percorso indicato."""
    tpl_dir = template_dir or TEMPLATES_DIR
    html_content = render_html(fattura, template_name, tpl_dir)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    html_doc = HTML(string=html_content, base_url=str(tpl_dir))
    html_doc.write_pdf(str(output_path))
    logger.info("PDF generato: %s", output_path)
    return output_path
