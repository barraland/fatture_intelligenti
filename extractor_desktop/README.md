# FatturaSmart Desktop

App desktop standalone per Windows per l'estrazione e classificazione automatica di
fatture passive italiane. Versione "client" della codebase FastAPI (`../extractor_app/`),
wrapped con PyWebView e distribuita come singolo `.exe`.

**Single-user, locale**, nessun server cloud richiesto: tutto gira sulla macchina
dell'utente (database SQLite locale, chiamate dirette a OpenAI dal client).

## Architettura

```
┌────────────────────────────────────────────────────┐
│                FatturaSmart.exe                    │
│  ┌──────────────────┐    ┌──────────────────────┐  │
│  │  PyWebView       │◄──►│ FastAPI (uvicorn)    │  │
│  │  (Edge WebView2) │    │ thread daemon        │  │
│  │  finestra        │    │ 127.0.0.1:8765       │  │
│  └──────────────────┘    └──────────────────────┘  │
│                                  │                 │
│                                  ▼                 │
│                          ┌───────────────┐         │
│                          │ SQLite local  │         │
│                          │ %APPDATA%/... │         │
│                          └───────────────┘         │
└────────────────────────────────────────────────────┘
                    │
                    └─────► OpenAI API (HTTPS)
```

## Path utente (Windows)

Al primo avvio l'app crea automaticamente:

| Path | Contenuto |
|---|---|
| `%APPDATA%\FatturaSmart\app.db` | Database SQLite (invoice, ordini, match, settings) |
| `%APPDATA%\FatturaSmart\temp\` | PDF caricati in elaborazione + CSV temp |
| `%APPDATA%\FatturaSmart\logs\app.log` | Log applicativo (rotation 10 MB × 5) |
| `%USERPROFILE%\Documents\FatturaSmart\backups\` | Backup automatici DB (ogni 24h, max 30) |

Su Linux/macOS i path equivalenti vengono scelti automaticamente via
[`platformdirs`](https://pypi.org/project/platformdirs/) (utile per dev su WSL2 / Mac).

## API key OpenAI

A differenza della versione web, **la key NON sta in `.env`**. È salvata
nel DB SQLite (tabella `app_settings`, offuscata in base64). Al primo avvio
l'utente atterra su `/setup` e la inserisce. La validazione avviene live
con una chiamata di test all'endpoint OpenAI `/models` prima del salvataggio.

Cambio successivo: pagina **Categorie → "Cambia API key"** in qualsiasi
momento.

---

## Sviluppo locale (Linux/Mac/Windows)

Per dev iterativo, è più comodo lavorare senza il bundle PyInstaller.

### Setup ambiente

```bash
cd extractor_desktop
python -m venv .venv && source .venv/bin/activate  # (Windows: .venv\Scripts\activate)
pip install -r requirements.txt
```

### Avvio dev mode

```bash
python desktop_app.py
```

Cosa fa:
1. Crea cartelle utente se mancanti
2. Applica migrazioni Alembic
3. Avvia FastAPI in background su `127.0.0.1:8765`
4. Apre la finestra PyWebView (su Windows: Edge WebView2; su Mac: WKWebView; su Linux:
   richiede GTK o QT, vedi sotto)

#### Linux dev (no display server)

Su WSL2 senza display server (es. sviluppo da terminale), PyWebView non può aprire
la finestra. Il modulo va in **modalità headless**: il server FastAPI resta vivo,
puoi aprire <http://127.0.0.1:8765> nel browser per testare.

Per testare PyWebView su Linux con GTK:
```bash
sudo apt install python3-gi gir1.2-webkit2-4.0
```

### Variabili d'ambiente di sviluppo

| Var | Effetto |
|---|---|
| `FATTURASMART_DEBUG=1` | Log a livello DEBUG su file + stderr |

### Test smoke locale

1. `python desktop_app.py` → finestra appare con `/setup`
2. Inserisci una API key valida → validation passa → redirect a `/`
3. Carica un PDF da `../tool_crea_fatture/invoice_generator/output/` → vedi estrazione + classificazione + matching
4. Chiudi finestra → processo termina pulito (log: `Finestra chiusa, shutdown in corso`)
5. Riavvia: parte direttamente sulla home (DB già configurato)

---

## Build Windows .exe

**Va eseguito su una macchina Windows**: PyInstaller produce un eseguibile per il
sistema su cui gira (cross-compile non supportato senza Wine).

### Procedura

Su una macchina Windows 10/11 con Python 3.10+ installato:

```cmd
git clone <repo> fatture_intelligenti
cd fatture_intelligenti\extractor_desktop

python -m venv .venv
.venv\Scripts\activate

pip install -r requirements.txt

python build_windows.py
```

Output: `dist\FatturaSmart.exe` (single-file, circa 100-150 MB).

### Cosa fa lo script

1. Verifica che `pyinstaller` e `pywebview` siano installati (auto-install se mancanti)
2. Pulisce eventuali build/dist precedenti
3. Lancia PyInstaller con `build_windows.spec` (config: `--onefile --windowed`)
4. Riporta info sul file generato

### Configurazione PyInstaller

[`build_windows.spec`](build_windows.spec) include:

- **datas**: `templates/`, `static/` (HTMX + CSS), `alembic/` (migrazioni), `alembic.ini`
- **hiddenimports**: dialect SQLAlchemy SQLite, sotto-moduli alembic, plugin pdfplumber/openpyxl/chardet/rapidfuzz, backend `webview.platforms.edgechromium` (Windows-only)
- **excludes**: backend Linux/Mac di pywebview (gtk, qt, cocoa), libs di test (pytest, alembic.testing)
- `console=False` → niente console nera in background
- `icon=None` → placeholder; sostituire con `icon='icon.ico'` quando avremo l'icona definitiva
- `upx=False` → disabilitato per evitare falsi positivi antivirus

### Debug build

Se l'.exe finale crasha all'avvio:

```cmd
python build_windows.py --debug
```

Genera la build con `console=True` (vedi messaggi a console) e log PyInstaller a DEBUG.
Inoltre, puoi leggere `%APPDATA%\FatturaSmart\logs\app.log` per i log applicativi.

---

## Distribuzione

Per la **v0/demo**:

1. Trasferisci `dist\FatturaSmart.exe` (~150 MB) all'utente via WeTransfer / OneDrive / chiavetta USB
2. L'utente lo salva dove vuole (Desktop, Programmi, ecc.) e fa **doppio click**
3. La prima volta: schermata setup, inserisce API key, parte

### SmartScreen warning

**Senza code signing**, Windows mostrerà SmartScreen warning:
> "Windows ha protetto il PC. Microsoft Defender SmartScreen ha impedito l'avvio
> di un'app non riconosciuta. L'esecuzione di tale app potrebbe mettere il PC a rischio."

L'utente deve:
1. Click su **"Maggiori informazioni"**
2. Click su **"Esegui comunque"**

Accettabile per fase demo. Quando avremo clienti paganti, acquisteremo un
**certificato EV Code Signing** (~250-350€/anno) per eliminare il warning.

### Future: installer professional

Per ora la distribuzione è l'`.exe` singolo. Quando ci sarà demand:

- **Inno Setup** o **NSIS** per generare un installer Windows tradizionale
  (shortcut su Desktop/Start menu, uninstaller, contesto Programmi e funzionalità)
- **Code signing** con cert EV per eliminare warning SmartScreen
- **Auto-update** via [pyupdater](https://www.pyupdater.org/) o canale GitHub Releases

Niente di tutto questo per la v0.

---

## Differenze rispetto a `../extractor_app/` (versione web)

| Componente | Web (`extractor_app/`) | Desktop (`extractor_desktop/`) |
|---|---|---|
| Path DB | `./data/app.db` (cwd) | `%APPDATA%/FatturaSmart/app.db` |
| API key | `.env` con `OPENAI_API_KEY=...` | Tabella DB `app_settings` (base64) |
| Setup iniziale | Manuale (creare `.env`) | UI guidata `/setup` con validazione live |
| Logging | Solo stderr (loguru) | File rotante `%APPDATA%/.../logs/app.log` (10MB × 5) + stderr in dev |
| Backup | Nessuno | Automatico ogni 24h in `Documents/FatturaSmart/backups/` |
| Entry point | `uvicorn src.main:app --reload` | `python desktop_app.py` (apre PyWebView) |
| Distribuzione | Server, browser separato | `.exe` single-file, doppio click |
| `start.sh`/`stop.sh` | Sì | No (gestito dall'app stessa) |

Le 2 codebase condividono lo stesso `src/` (modelli, routers, services, matching, ecc.).
La versione web resta intatta in `../extractor_app/` come riferimento e per uso in
contesti server (es. multi-user futuro).

---

## Cosa NON c'è (volutamente)

- Niente Mac/Linux build production (solo Windows)
- Niente Tauri / Electron (PyWebView basta)
- Niente installer professional (Inno Setup) — basta `.exe` per ora
- Niente code signing
- Niente auto-update
- Niente sync cloud / multi-utente
- Niente migrazione dati dalla versione web (sono ambienti separati: per dataset condiviso usare la versione web)

Tutto questo arriverà nei prossimi sprint, dopo i primi clienti paganti.
