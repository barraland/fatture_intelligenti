# Invoice Generator - Generatore Fatture Italiane PDF

Tool CLI per generare fatture italiane in PDF a partire da file JSON. Pensato per creare dataset di training/demo con documenti dall'aspetto realistico e professionale.

## Installazione

```bash
cd invoice_generator
pip install -e .
```

### Dipendenze di sistema (WeasyPrint)

WeasyPrint richiede alcune librerie di sistema:

```bash
# Ubuntu/Debian
sudo apt install libpango-1.0-0 libpangoft2-1.0-0 libgdk-pixbuf-2.0-0 libffi-dev libcairo2

# macOS
brew install pango libffi cairo

# Fedora
sudo dnf install pango cairo gdk-pixbuf2
```

## Uso CLI

### Generare una singola fattura

```bash
invoice-gen generate examples/fattura_01_consulenza_ritenuta.json -o output/test.pdf
```

### Validare un JSON senza generare PDF

```bash
invoice-gen validate examples/fattura_01_consulenza_ritenuta.json
```

### Generazione batch (tutti i JSON in una cartella)

```bash
invoice-gen batch examples/ -o output/
```

### Opzioni

- `-v / --verbose`: output di debug
- `-t / --template`: template alternativo (default: `default.html`)
- `-o / --output`: percorso PDF di output

## Schema JSON

Il file JSON di input deve seguire questo schema. I totali vengono **calcolati automaticamente** dalle righe.

### Esempio minimo

```json
{
  "emittente": {
    "ragione_sociale": "Mario Rossi",
    "partita_iva": "01234567890",
    "codice_fiscale": "RSSMRA80A01H501X",
    "indirizzo": {"via": "Via Roma 1", "cap": "00100", "citta": "Roma", "provincia": "RM"}
  },
  "destinatario": {
    "ragione_sociale": "Azienda Srl",
    "partita_iva": "09876543210",
    "codice_fiscale": "09876543210",
    "indirizzo": {"via": "Via Milano 2", "cap": "20100", "citta": "Milano", "provincia": "MI"}
  },
  "numero": "1/2025",
  "data_emissione": "2025-01-15",
  "righe": [
    {
      "titolo": "Servizio di consulenza",
      "quantita": "10",
      "prezzo_unitario": "100.00",
      "aliquota_iva": "22"
    }
  ]
}
```

### Campi principali

| Campo | Tipo | Obbligatorio | Note |
|-------|------|:---:|-------|
| `emittente` | Soggetto | ✓ | Chi emette la fattura |
| `destinatario` | Soggetto | ✓ | Chi riceve la fattura |
| `tipo_documento` | enum | | `fattura`, `nota_credito`, `nota_debito`, `ricevuta` (default: `fattura`) |
| `numero` | string | ✓ | Numero progressivo |
| `data_emissione` | date | ✓ | Formato YYYY-MM-DD |
| `data_scadenza` | date | | Deve essere >= data_emissione |
| `righe` | array | ✓ | Almeno 1 riga |
| `ritenuta_acconto` | object | | `{percentuale, base_percentuale}` |
| `bollo` | object | | `{importo}` (default € 2,00) |
| `split_payment` | bool | | Art. 17-ter |
| `reverse_charge` | bool | | Art. 17 DPR 633/72 |
| `note` | string | | Testo libero multi-riga |
| `pagamento` | object | | `{modalita, causale}` |

### Soggetto

| Campo | Obbligatorio | Validazione |
|-------|:---:|-------|
| `ragione_sociale` | ✓ | |
| `partita_iva` | ✓ | 11 cifre + check digit |
| `codice_fiscale` | ✓ | 16 char (PF) o 11 cifre (PG) |
| `indirizzo` | ✓ | via, cap, citta, provincia (2 lettere) |
| `email` | | |
| `telefono` | | |
| `iban` | | IT + 25 chars, validazione mod-97 |
| `regime_fiscale` | | `ordinario`, `forfettario`, `minimo` |
| `codice_destinatario_sdi` | | Codice 7 caratteri |
| `pec` | | |

### Riga fattura

| Campo | Obbligatorio | Note |
|-------|:---:|-------|
| `titolo` | ✓ | Titolo breve della voce |
| `descrizione` | | Descrizione estesa |
| `quantita` | ✓ | > 0 |
| `prezzo_unitario` | ✓ | |
| `aliquota_iva` | ✓ | 0, 4, 5, 10, o 22 |
| `codice_articolo` | | |
| `unita_misura` | | Default: "pz" |
| `sconto_percentuale` | | 0-100 |

## Aggiungere nuovi template

1. Crea un file HTML in `src/invoice_gen/templates/` (es. `moderno.html`)
2. Puoi usare un CSS separato o inline
3. Usa il template con: `invoice-gen generate fattura.json -t moderno.html`

I filtri Jinja2 disponibili nei template:
- `{{ valore|format_money }}` → `€ 1.234,56`
- `{{ data|format_date }}` → `15/03/2025`
- `{{ qty|format_qty }}` → `12` o `2,5`
- `{{ pct|format_pct }}` → `22%`
- `{{ testo|nl2br }}` → converte `\n` in `<br>`

## Estensioni future

- **Nuovi template**: stile minimal, colorato, bilingue IT/EN
- **Logo immagine**: supporto per inserire un logo PNG/SVG dell'emittente
- **Numerazione automatica**: generazione progressiva del numero fattura
- **Firma digitale**: apposizione firma CAdES/PAdES sul PDF
- **Export FatturaPA XML**: generazione del tracciato XML per SDI
- **Multi-lingua**: supporto fatture in inglese per clienti esteri
- **QR code pagamento**: generazione QR con dati bonifico
