#!/usr/bin/env bash
# Switch product_listing_enrichment between a local Ollama model and OpenAI.
#
#   ./use_model.sh local     use Gemma 4 E2B on your local Ollama (default); pulls it once
#   ./use_model.sh openai    use gpt-6-luna on OpenAI (needs OPENAI_API_KEY)
#   ./use_model.sh status    show which model the workflow uses
#
# The local model is Gemma 4 E2B (gemma4:e2b, 7.5 GB) on Ollama. Install Ollama first:
# https://ollama.com/download (macOS, Windows and Linux). Ollama runs the model server
# on http://localhost:11434 and uses your GPU when it can. agac sends Ollama the schema
# of each action as `format`, so a small model still writes valid JSON. The answers of a
# small model are weaker than those of gpt-6-luna: read the reasons in
# output/listings.csv.
#
# Set OLLAMA_HOST to use an Ollama server on another address. Set AGAC_OLLAMA_MODEL to
# try another model, for example gemma4:e4b.
#
# The script changes only the lines of the workflow marked "use_model".
set -euo pipefail

cd "$(dirname "$0")"
CONFIG=agent_workflow/product_listing_enrichment/agent_config/product_listing_enrichment.yml
MODEL=${AGAC_OLLAMA_MODEL:-gemma4:e2b}
# Ollama lists an untagged model as <name>:latest.
case "${MODEL##*/}" in *:*) ;; *) MODEL=$MODEL:latest ;; esac
HOST=${OLLAMA_HOST:-http://localhost:11434}
case "$HOST" in http://* | https://*) ;; *) HOST=http://$HOST ;; esac
DOCS=https://docs.ollama.com/faq

# Replace one marked line: set_line <key> <new value>. Keeps the indent and the marker.
set_line() {
  local key=$1 value=$2 tmp
  tmp=$(mktemp)
  sed -E "s|^([[:space:]]*)#?[[:space:]]*${key}:[^#]*(# use_model)$|\1${value}\2|" "$CONFIG" >"$tmp"
  mv "$tmp" "$CONFIG"
}

pad() { printf '%-77s ' "$1"; }

server_up() { curl -s -o /dev/null --max-time 2 "$HOST/api/tags"; }

has_model() { curl -s --max-time 5 "$HOST/api/tags" | grep -q "\"name\":\"$MODEL\""; }

prepare_ollama() {
  if ! server_up; then
    if ! command -v ollama >/dev/null 2>&1; then
      echo "Ollama is not installed. Install it from https://ollama.com/download, then run this again." >&2
      exit 1
    fi
    echo "Ollama does not answer on $HOST. Start the Ollama app, or run: ollama serve" >&2
    echo "Help: $DOCS" >&2
    exit 1
  fi
  if has_model; then
    echo "Ollama has $MODEL."
  else
    echo "Pulling $MODEL (about 7.5 GB for gemma4:e2b) ..."
    if command -v ollama >/dev/null 2>&1; then
      ollama pull "$MODEL"
    else
      # Ollama on another machine (OLLAMA_HOST): pull through its API.
      curl -s --fail "$HOST/api/pull" -d "{\"model\": \"$MODEL\", \"stream\": false}" >/dev/null
    fi
  fi
}

case "${1:-}" in
  local)
    prepare_ollama
    set_line model_vendor "$(pad 'model_vendor: ollama_local')"
    set_line model_name "$(pad "model_name: $MODEL")"
    set_line vendor_params "$(pad 'vendor_params: {think: false, options: {num_ctx: 8192, num_predict: 1024}}')"
    set_line api_key "$(pad '# api_key: OPENAI_API_KEY')"
    echo "product_listing_enrichment now uses $MODEL on Ollama. Run: agac run -w product_listing_enrichment --wait"
    ;;
  openai)
    set_line model_vendor "$(pad 'model_vendor: openai')"
    set_line model_name "$(pad 'model_name: gpt-6-luna')"
    set_line vendor_params "$(pad '# vendor_params: {think: false, options: {num_ctx: 8192, num_predict: 1024}}')"
    set_line api_key "$(pad 'api_key: OPENAI_API_KEY')"
    echo "product_listing_enrichment now uses gpt-6-luna. Put OPENAI_API_KEY in .env, then run: agac run -w product_listing_enrichment --wait"
    ;;
  status)
    grep -E "# use_model$" "$CONFIG" | sed -E 's/[[:space:]]+# use_model$//'
    if server_up; then echo "Ollama answers on $HOST."; else echo "Ollama does not answer on $HOST."; fi
    ;;
  *)
    sed -n '2,6p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
    ;;
esac
