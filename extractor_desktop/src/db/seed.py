"""Piano dei conti default per studi commercialisti italiani.

Esegue il seed solo se la tabella categories è vuota.
"""

from sqlmodel import Session, select

from src.db.models import Category


# (codice, nome, descrizione, codice_parent_o_None)
CATEGORIES_SEED: list[tuple[str, str, str, str | None]] = [
    # ===== 1. COSTI OPERATIVI =====
    ("1", "COSTI OPERATIVI", "Costi sostenuti per l'attività ordinaria dell'impresa.", None),

    ("1.1", "Acquisti merci e materiali",
     "Acquisto di beni destinati alla rivendita o utilizzati come materie prime nella produzione (materiali di consumo, semilavorati, prodotti finiti).",
     "1"),

    ("1.2", "Costi per servizi", "Servizi acquistati da fornitori terzi: consulenze, manutenzioni, servizi professionali.", "1"),
    ("1.2.1", "Consulenze legali",
     "Onorari avvocati, notai, consulenza giuridica, contenzioso, contrattualistica, pareri legali.",
     "1.2"),
    ("1.2.2", "Consulenze amministrative/commercialista",
     "Onorari commercialista, consulente del lavoro, revisore contabile, paghe e contributi, dichiarazioni fiscali, tenuta contabilità.",
     "1.2"),
    ("1.2.3", "Consulenze IT/informatica",
     "Servizi di sviluppo software, manutenzione sistemi, cloud computing, SaaS aziendali, supporto IT, gestione infrastruttura, sistemistica.",
     "1.2"),
    ("1.2.4", "Consulenze marketing",
     "Consulenze strategiche di marketing, branding, comunicazione, social media management, SEO, content creation.",
     "1.2"),

    ("1.3", "Utenze", "Forniture di servizi essenziali per l'attività: energia, acqua, gas, telecomunicazioni.", "1"),
    ("1.3.1", "Energia elettrica",
     "Fornitura di energia elettrica per sede aziendale, uffici, magazzini. Bollette Enel, Edison, A2A, Iren, ecc.",
     "1.3"),
    ("1.3.2", "Gas",
     "Fornitura di gas naturale o GPL per riscaldamento o usi produttivi. Bollette Eni, Hera, ecc.",
     "1.3"),
    ("1.3.3", "Acqua",
     "Fornitura idrica e fognatura. Bollette di aziende municipalizzate (Acea, Mm, ecc.).",
     "1.3"),
    ("1.3.4", "Telefonia fissa",
     "Linee telefoniche fisse aziendali, centralini, VoIP geografico. Fatture TIM, Vodafone Business, Fastweb, ecc. per linee fisse.",
     "1.3"),
    ("1.3.5", "Telefonia mobile",
     "Abbonamenti SIM aziendali, smartphone aziendali, traffico voce/dati mobile. Fatture TIM, Vodafone, WindTre, Iliad, ecc.",
     "1.3"),
    ("1.3.6", "Internet/connettività",
     "Connettività dati: fibra, ADSL, connessioni dedicate, hosting, VPN. Solo la componente dati, non telefonia.",
     "1.3"),

    ("1.4", "Affitti e canoni", "Canoni periodici per uso di beni materiali o immateriali di terzi.", "1"),
    ("1.4.1", "Affitto immobili",
     "Locazione di uffici, capannoni, magazzini, negozi. Canoni di locazione commerciale.",
     "1.4"),
    ("1.4.2", "Canoni software/SaaS",
     "Abbonamenti a software in abbonamento (Microsoft 365, Google Workspace, Adobe, gestionali cloud, CRM, ERP SaaS).",
     "1.4"),
    ("1.4.3", "Canoni hardware/leasing",
     "Leasing operativo o noleggio di hardware: computer, server, stampanti multifunzione, attrezzature.",
     "1.4"),

    ("1.5", "Spese di trasporto", "Costi legati a mobilità, trasporto merci e mezzi aziendali.", "1"),
    ("1.5.1", "Carburanti",
     "Benzina, gasolio, GPL, metano per autovetture e mezzi aziendali. Fatture/buoni carburante.",
     "1.5"),
    ("1.5.2", "Manutenzione automezzi",
     "Riparazioni, tagliandi, gomme, ricambi per veicoli aziendali. Officine, gommisti, autoricambi.",
     "1.5"),
    ("1.5.3", "Pedaggi e parcheggi",
     "Pedaggi autostradali (Telepass, Autostrade per l'Italia), parcheggi, ZTL, soste.",
     "1.5"),
    ("1.5.4", "Trasporti e spedizioni",
     "Servizi di corriere espresso, spedizioni nazionali e internazionali, trasporti merci (DHL, BRT, GLS, SDA, UPS, FedEx).",
     "1.5"),

    ("1.6", "Spese generali", "Materiali di consumo e servizi di gestione ordinaria della sede.", "1"),
    ("1.6.1", "Cancelleria",
     "Carta, toner, materiale ufficio, articoli di cancelleria, stampati, fotocopie.",
     "1.6"),
    ("1.6.2", "Pulizie",
     "Servizi di pulizia uffici e locali aziendali, prodotti di pulizia.",
     "1.6"),
    ("1.6.3", "Manutenzioni locali",
     "Manutenzione ordinaria immobile (idraulico, elettricista, condizionamento, piccoli interventi edili) sui locali aziendali.",
     "1.6"),

    ("1.7", "Spese personale", "Costi a beneficio dei dipendenti che non rientrano nello stipendio.", "1"),
    ("1.7.1", "Formazione dipendenti",
     "Corsi di formazione, certificazioni, partecipazione a workshop e seminari per il personale.",
     "1.7"),
    ("1.7.2", "Rimborsi spese trasferta",
     "Rimborsi note spese per trasferte: hotel, ristoranti, biglietti aerei/treno, taxi, indennità chilometriche dipendenti.",
     "1.7"),

    # ===== 2. COSTI COMMERCIALI =====
    ("2", "COSTI COMMERCIALI", "Costi per attività di vendita, promozione e sviluppo commerciale.", None),
    ("2.1", "Pubblicità",
     "Inserzioni pubblicitarie tradizionali: stampa, radio, TV, affissioni, cartellonistica.",
     "2"),
    ("2.2", "Marketing digitale",
     "Campagne online (Google Ads, Meta Ads, LinkedIn Ads), agenzie digital, email marketing, piattaforme di advertising.",
     "2"),
    ("2.3", "Fiere ed eventi",
     "Partecipazione a fiere di settore, allestimento stand, organizzazione eventi commerciali, sponsorizzazioni.",
     "2"),

    # ===== 3. ONERI FINANZIARI =====
    ("3", "ONERI FINANZIARI", "Costi legati alla gestione finanziaria, banche, prestiti.", None),
    ("3.1", "Interessi passivi",
     "Interessi su mutui, finanziamenti, scoperti di conto corrente, leasing finanziari.",
     "3"),
    ("3.2", "Commissioni bancarie",
     "Spese di gestione conto corrente, bonifici, commissioni POS, spese tenuta conto.",
     "3"),

    # ===== 4. IMPOSTE E TASSE =====
    ("4", "IMPOSTE E TASSE", "Tributi locali e nazionali a carico dell'impresa.", None),
    ("4.1", "IMU",
     "Imposta Municipale Unica sugli immobili strumentali di proprietà dell'impresa.",
     "4"),
    ("4.2", "TARI",
     "Tassa sui Rifiuti, dovuta al Comune per gestione rifiuti urbani sui locali aziendali.",
     "4"),
    ("4.3", "Bolli e diritti",
     "Imposta di bollo su fatture/quietanze, diritti camerali, diritti CCIAA, valori bollati.",
     "4"),
]


def seed_categories(session: Session) -> int:
    """Popola la tabella category se vuota. Ritorna il numero di record inseriti."""
    existing = session.exec(select(Category)).first()
    if existing is not None:
        return 0

    # Prima passata: inserisco tutte le categorie senza parent_id, raccolgo codice→id
    code_to_id: dict[str, int] = {}
    inserted = 0
    for codice, nome, descrizione, _ in CATEGORIES_SEED:
        cat = Category(codice=codice, nome=nome, descrizione=descrizione, parent_id=None)
        session.add(cat)
        session.flush()
        code_to_id[codice] = cat.id  # type: ignore[assignment]
        inserted += 1

    # Seconda passata: aggiorno parent_id
    for codice, _, _, parent_codice in CATEGORIES_SEED:
        if parent_codice is None:
            continue
        cat_id = code_to_id[codice]
        parent_id = code_to_id[parent_codice]
        cat = session.get(Category, cat_id)
        if cat is not None:
            cat.parent_id = parent_id

    session.commit()
    return inserted


if __name__ == "__main__":
    from src.db.session import engine

    with Session(engine) as session:
        n = seed_categories(session)
        print(f"Categorie inserite: {n}")
