"""CRUD categorie. Tutti gli endpoint ritornano partial HTML per HTMX."""

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from loguru import logger
from sqlmodel import Session, select

from src.db.models import Category, InvoiceLine
from src.db.session import get_session


router = APIRouter(prefix="/api/categories", tags=["categories"])


# ----------------------------- helper -----------------------------


def _all_categories(session: Session) -> list[Category]:
    return list(session.exec(select(Category).order_by(Category.codice)).all())


def _descendants_ids(session: Session, root_id: int) -> set[int]:
    """Insieme degli id discendenti (figli, nipoti, ...) di root_id."""
    all_cats = _all_categories(session)
    by_parent: dict[int | None, list[Category]] = {}
    for c in all_cats:
        by_parent.setdefault(c.parent_id, []).append(c)
    out: set[int] = set()
    stack = list(by_parent.get(root_id, []))
    while stack:
        c = stack.pop()
        if c.id is None or c.id in out:
            continue
        out.add(c.id)
        stack.extend(by_parent.get(c.id, []))
    return out


def _node_with_children(cat: Category, all_cats: list[Category]) -> dict:
    """Costruisce dict {obj, children:[...]} per il template ricorsivo."""
    by_parent: dict[int | None, list[Category]] = {}
    for c in all_cats:
        by_parent.setdefault(c.parent_id, []).append(c)

    def build(c: Category) -> dict:
        return {
            "obj": c,
            "children": [build(ch) for ch in by_parent.get(c.id, [])],
        }

    return build(cat)


def _render_node(request: Request, cat: Category, session: Session) -> HTMLResponse:
    all_cats = _all_categories(session)
    node = _node_with_children(cat, all_cats)
    return request.app.state.templates.TemplateResponse(
        "partials/category_node.html",
        {"request": request, "node": node},
    )


def _render_label(request: Request, cat: Category) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(
        "partials/category_label.html",
        {"request": request, "obj": cat},
    )


def _render_form(
    request: Request,
    *,
    cat: Category | None = None,
    parent_id: int | None = None,
) -> HTMLResponse:
    return request.app.state.templates.TemplateResponse(
        "partials/category_form.html",
        {"request": request, "obj": cat, "parent_id": parent_id},
    )


def _toast(request: Request, level: str, message: str) -> str:
    """Ritorna solo il markup del toast (per concatenarlo a un'altra risposta)."""
    resp = request.app.state.templates.TemplateResponse(
        "partials/toast.html",
        {"request": request, "level": level, "message": message},
    )
    return resp.body.decode()


# ----------------------------- view (read-only) -----------------------------


@router.get("/{cat_id}/view", response_class=HTMLResponse)
def view_label(
    cat_id: int,
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    """Ritorna l'etichetta in modalità sola lettura (per Annulla edit)."""
    cat = session.get(Category, cat_id)
    if cat is None:
        raise HTTPException(404)
    return _render_label(request, cat)


# ----------------------------- edit form -----------------------------


@router.get("/new", response_class=HTMLResponse)
def new_form(
    request: Request,
    parent_id: int | None = None,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    """Form vuoto per creare una nuova categoria."""
    if parent_id is not None and session.get(Category, parent_id) is None:
        raise HTTPException(404, "Parent inesistente")
    return _render_form(request, cat=None, parent_id=parent_id)


@router.get("/{cat_id}/edit", response_class=HTMLResponse)
def edit_form(
    cat_id: int,
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    cat = session.get(Category, cat_id)
    if cat is None:
        raise HTTPException(404)
    return _render_form(request, cat=cat, parent_id=cat.parent_id)


# ----------------------------- create -----------------------------


@router.post("", response_class=HTMLResponse)
async def create_category(
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    form = await request.form()
    codice = (form.get("codice") or "").strip()
    nome = (form.get("nome") or "").strip()
    descrizione = (form.get("descrizione") or "").strip()
    parent_raw = (form.get("parent_id") or "").strip()
    parent_id = int(parent_raw) if parent_raw else None

    # Validazioni
    if not codice:
        raise HTTPException(422, "Il codice è obbligatorio")
    if not nome:
        raise HTTPException(422, "Il nome è obbligatorio")
    existing = session.exec(select(Category).where(Category.codice == codice)).first()
    if existing is not None:
        raise HTTPException(409, f"Esiste già una categoria con codice {codice!r}")
    if parent_id is not None and session.get(Category, parent_id) is None:
        raise HTTPException(422, "Categoria genitore inesistente")

    cat = Category(codice=codice, nome=nome, descrizione=descrizione, parent_id=parent_id)
    session.add(cat)
    session.commit()
    session.refresh(cat)
    logger.info(f"Categoria creata: [{cat.codice}] {cat.nome} (parent={parent_id})")

    # Risposta: nuovo nodo + script che riabilita il bottone "+ aggiungi"
    node_html = _render_node(request, cat, session).body.decode()
    btn_id = f"add-child-btn-{parent_id}" if parent_id else "add-root-btn"
    script = f"""<script>
        (function() {{
            var b = document.getElementById('{btn_id}');
            if (b) {{ b.disabled = false; b.style.opacity = '1'; }}
        }})();
    </script>"""
    return HTMLResponse(node_html + script)


# ----------------------------- update -----------------------------


@router.patch("/{cat_id}", response_class=HTMLResponse)
async def update_category(
    cat_id: int,
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    cat = session.get(Category, cat_id)
    if cat is None:
        raise HTTPException(404)

    form = await request.form()
    codice = (form.get("codice") or "").strip()
    nome = (form.get("nome") or "").strip()
    descrizione = (form.get("descrizione") or "").strip()
    parent_raw = (form.get("parent_id") or "").strip()
    parent_id = int(parent_raw) if parent_raw else None

    if not codice:
        raise HTTPException(422, "Il codice è obbligatorio")
    if not nome:
        raise HTTPException(422, "Il nome è obbligatorio")

    # Unicità codice (escludendo se stessa)
    other = session.exec(
        select(Category).where(Category.codice == codice, Category.id != cat_id)
    ).first()
    if other is not None:
        raise HTTPException(409, f"Codice {codice!r} già in uso da un'altra categoria")

    # Validazione parent: deve esistere, non essere self, non essere un discendente
    if parent_id is not None:
        if parent_id == cat_id:
            raise HTTPException(422, "Una categoria non può essere genitore di se stessa")
        if session.get(Category, parent_id) is None:
            raise HTTPException(422, "Categoria genitore inesistente")
        if parent_id in _descendants_ids(session, cat_id):
            raise HTTPException(422, "Il genitore scelto è un discendente di questa categoria (ciclo)")

    cat.codice = codice
    cat.nome = nome
    cat.descrizione = descrizione
    cat.parent_id = parent_id
    session.add(cat)
    session.commit()
    session.refresh(cat)
    logger.info(f"Categoria {cat_id} aggiornata: [{cat.codice}] {cat.nome}")

    # Ritorno solo la nuova label (l'edit ha swappato solo quella)
    return _render_label(request, cat)


# ----------------------------- delete -----------------------------


@router.delete("/{cat_id}", response_class=HTMLResponse)
def delete_category(
    cat_id: int,
    request: Request,
    session: Session = Depends(get_session),
) -> HTMLResponse:
    cat = session.get(Category, cat_id)
    if cat is None:
        raise HTTPException(404)

    # Safety 1: nessun figlio
    has_child = session.exec(
        select(Category).where(Category.parent_id == cat_id)
    ).first() is not None
    if has_child:
        # Ritorno il nodo INVARIATO + toast OOB con errore
        node_html = _render_node(request, cat, session).body.decode()
        toast_html = _toast(request, "error", f"Impossibile eliminare [{cat.codice}]: ha sotto-categorie. Elimina prima quelle.")
        return HTMLResponse(node_html + toast_html, status_code=200)

    # Safety 2: non usata su nessuna riga di fattura
    used = session.exec(
        select(InvoiceLine).where(InvoiceLine.categoria_id == cat_id)
    ).first() is not None
    if used:
        node_html = _render_node(request, cat, session).body.decode()
        toast_html = _toast(request, "error", f"Impossibile eliminare [{cat.codice}]: è assegnata ad almeno una riga di fattura.")
        return HTMLResponse(node_html + toast_html, status_code=200)

    session.delete(cat)
    session.commit()
    logger.info(f"Categoria {cat_id} ({cat.codice}) eliminata")
    return HTMLResponse("")
