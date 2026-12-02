#!/usr/bin/env bash
# start-ruby.sh — ephemeral Ollama lifecycle + Ruby AI launcher (Ruby AI project)
#
# Usage:
#   start-ruby.sh --test              One-shot LLM test against ruby-inkling, then tear down.
#   start-ruby.sh "<prompt>"         Start ephemeral ollama, run Ruby AI turn, tear down.
#
# Lifecycle:
#   - Removes any stale `ruby-ollama-temp` container.
#   - Runs ollama/ollama with --rm on 127.0.0.1:11435:11434 (host 11435 -> container 11434,
#     avoiding the host-ollama port 11434 conflict) with a persistent weights cache
#     ($RUBY_OLLAMA_CACHE, default ~/.cache/ruby-ollama:/root/.ollama) so the GGUF persists
#     across runs while the container itself stays temporary.
#   - Waits until http://127.0.0.1:11435/api/tags is ready.
#   - Ensures the custom model `ruby-inkling` exists (built from hf.co/unsloth/Inkling-2-Mini-GGUF:UD-IQ2_XXS).
#   - Starts Ruby AI; shell trap (EXIT INT TERM) stops the container as soon as Ruby exits.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CACHE_DIR="${RUBY_OLLAMA_CACHE:-$HOME/.cache/ruby-ollama}"
CONTAINER_NAME="${RUBY_OLLAMA_CONTAINER:-ruby-ollama-temp}"
HOST_PORT="${RUBY_OLLAMA_HOST_PORT:-11435}"
CONTAINER_PORT="${RUBY_OLLAMA_CONTAINER_PORT:-11434}"
MODEL="${RUBY_OLLAMA_MODEL:-ruby-inkling}"
IMAGE="${RUBY_OLLAMA_IMAGE:-ollama/ollama:latest}"
MODFILE="$SCRIPT_DIR/ruby-inkling.Modelfile"
AGENT="$SCRIPT_DIR/bin/ruby_agent.py"

cleanup() {
  # Trap (EXIT INT TERM): as soon as Ruby AI exits, tear down the ephemeral ollama.
  # rm -f (not just stop): the container can end up in a transient "Dead" state
  # where --rm does not fire, leaving a stale container behind.
  docker rm -f "$CONTAINER_NAME" >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

stop_container() {
  docker rm -f "$CONTAINER_NAME" >/dev/null 2>&1 || true
}

start_ollama() {
  stop_container
  docker run -d \
    --name "$CONTAINER_NAME" \
    --rm \
    -p "127.0.0.1:${HOST_PORT}:${CONTAINER_PORT}" \
    -v "${CACHE_DIR}:/root/.ollama" \
    -v "$SCRIPT_DIR/ruby-inkling.Modelfile:/ruby-inkling.Modelfile:ro" \
    "$IMAGE" >/dev/null
  local i=0
  until curl -sf -m 5 "http://127.0.0.1:${HOST_PORT}/api/tags" >/dev/null 2>&1; do
    i=$((i + 1))
    if [ "$i" -ge 150 ]; then
      echo "start-ruby: ephemeral ollama did not become ready on 127.0.0.1:${HOST_PORT} within ~5 min" >&2
      docker logs --tail 80 "$CONTAINER_NAME" >&2 || true
      return 1
    fi
    sleep 2
  done
}

ensure_model() {
  if ! docker exec "$CONTAINER_NAME" ollama list 2>/dev/null | grep -qw "$MODEL"; then
    echo "start-ruby: building custom model ${MODEL} from ruby-inkling.Modelfile..."
    docker exec "$CONTAINER_NAME" ollama create "$MODEL" -f /ruby-inkling.Modelfile
  fi
  # Router needs a small instruct model: the conversational model reasons out
  # loud and cannot return strict JSON, so keep one available in the cache.
  local router="${RUBY_ROUTER_MODEL:-qwen2.5:1.5b}"
  if ! docker exec "$CONTAINER_NAME" ollama list 2>/dev/null | awk 'NR > 1 { print $1 }' | grep -qx "$router"; then
    echo "start-ruby: pulling router model ${router}..."
    docker exec "$CONTAINER_NAME" ollama pull "$router" || true
  fi
}

start_ollama
ensure_model

if [ "${1:-}" = "--test" ]; then
  python3 "$AGENT" --json '{"prompt":"Hey Ruby, say hello in one short friendly sentence.","history":[],"context":""}'
  exit 0
fi

if [ "$#" -gt 0 ]; then
  python3 "$SCRIPT_DIR/bin/local-voice-exec" "$1"
else
  python3 "$SCRIPT_DIR/bin/local-voice-exec" "Ruby, say hello in one short friendly sentence."
fi
