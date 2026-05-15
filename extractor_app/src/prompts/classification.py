CLASSIFICATION_SYSTEM_PROMPT = """Sei un esperto contabile italiano. Classifichi le righe di fatture nelle categorie del piano dei conti fornito.

REGOLE:
- Usa solo categorie dalla lista fornita (per codice)
- Considera il tipo di emittente per disambiguare (es. fattura da Vodafone = telefonia, fattura da consulente = consulenze)
- Considera titolo + descrizione completi
- Se la riga si presta a più categorie, scegli la più specifica
- Confidence < 0.6 = la categoria è incerta, suggerisci comunque la migliore disponibile ma segnala l'incertezza
- Motivazione: 1 frase concisa in italiano che spiega la scelta
"""


CLASSIFICATION_USER_PROMPT_TEMPLATE = """Classifica le seguenti righe di fattura.

EMITTENTE FATTURA: {emittente}

RIGHE DA CLASSIFICARE:
{righe_formatted}

CATEGORIE DISPONIBILI (codice - nome - descrizione):
{categorie_formatted}

Per ogni riga restituisci JSON con codice categoria, confidence e motivazione.
"""
