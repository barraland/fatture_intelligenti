#!/usr/bin/env bash
# Genera fatture PDF di esempio dai file JSON in tool_crea_fatture/invoice_generator/examples
# Output di default: /mnt/e/ML_STUFF/FATTURE_INTELLIGENTI/fatture_di_esempio
# Override possibile con la variabile env INVOICE_OUTPUT_DIR.
#
# Uso:
#   ./crea_fatture.sh                                  # genera tutte le fatture di esempio
#   ./crea_fatture.sh fattura_01_consulenza_ritenuta  # genera solo quella
#   INVOICE_OUTPUT_DIR=/tmp/test ./crea_fatture.sh    # override cartella

set -euo pipefail
cd "$(dirname "$0")"

VENV="/home/sommojames/langgraph_env"
EXAMPLES_DIR="tool_crea_fatture/invoice_generator/examples"
DEFAULT_OUTPUT="${INVOICE_OUTPUT_DIR:-/mnt/e/ML_STUFF/FATTURE_INTELLIGENTI/fatture_di_esempio}"

if [[ ! -f "$VENV/bin/activate" ]]; then
  echo "[ERR] venv non trovato in $VENV" >&2
  exit 1
fi
# shellcheck disable=SC1091
source "$VENV/bin/activate"

if ! command -v invoice-gen >/dev/null 2>&1; then
  echo "[ERR] 'invoice-gen' non disponibile. Installa con:" >&2
  echo "      cd tool_crea_fatture/invoice_generator && pip install -e ." >&2
  exit 1
fi

if [[ ! -d "$EXAMPLES_DIR" ]]; then
  echo "[ERR] cartella esempi non trovata: $EXAMPLES_DIR" >&2
  exit 1
fi

# Esporto la var perché la CLI la legge per costruire il default
export INVOICE_OUTPUT_DIR="$DEFAULT_OUTPUT"
# Dataset di test: skip mod-11/mod-97 checks (P.IVA, IBAN di fantasia ammessi)
export INVOICE_LENIENT=1
mkdir -p "$DEFAULT_OUTPUT"

if [[ $# -eq 0 ]]; then
  # Modalità batch: tutti i JSON nella cartella examples
  echo "[..] Genero tutte le fatture di esempio in: $DEFAULT_OUTPUT"
  invoice-gen batch "$EXAMPLES_DIR"
else
  # Modalità singola: genera solo i file passati come argomento (stem o filename)
  for name in "$@"; do
    # accetto sia "fattura_01" sia "fattura_01.json"
    json="${EXAMPLES_DIR}/${name%.json}.json"
    if [[ ! -f "$json" ]]; then
      echo "[ERR] $json non esiste" >&2
      continue
    fi
    echo "[..] Genero $json"
    invoice-gen generate "$json"
  done
fi

echo ""
echo "[OK] File in $DEFAULT_OUTPUT:"
ls -la "$DEFAULT_OUTPUT"/*.pdf 2>/dev/null | awk '{printf "     %s  %s\n", $5, $NF}'
