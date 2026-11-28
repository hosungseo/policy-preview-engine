#!/bin/bash
# Start the review server with one of three model setups. The screen shows which one is running.
#   scripts/serve-profile.sh global   # Claude (sentences) + TypeSafe Jev (decisions)
#   scripts/serve-profile.sh korean   # Upstage Solar Mini 4 + Solar Decide, KR (probe pending)
#   scripts/serve-profile.sh local    # Anthropic sentences + loopback tev1:4b decisions (mixed transmission)
#   scripts/serve-profile.sh mock     # no keys, no model calls
# Keys come from the git-ignored .env (copy .env.example; never commit it). A legacy .env.service is read when .env is absent. Local endpoints default to Ollama on this machine and
# can be pointed elsewhere with PP_LOCAL_LLM_URL, PP_LOCAL_LLM_MODEL, PP_LOCAL_DECISION_URL, PP_LOCAL_DECISION_MODEL.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
KIND="${1:-mock}"
load_env_file() {
  local file="$1" line key value
  while IFS= read -r line || [[ -n "$line" ]]; do
    line="${line%$'\r'}"
    line="${line#"${line%%[![:space:]]*}"}"
    [[ -z "$line" || "$line" == \#* ]] && continue
    if [[ "$line" == export[[:space:]]* ]]; then
      line="${line#export}"
      line="${line#"${line%%[![:space:]]*}"}"
    fi
    [[ "$line" == *=* ]] || continue
    key="${line%%=*}"
    value="${line#*=}"
    key="${key%"${key##*[![:space:]]}"}"
    [[ "$key" =~ ^[A-Z_][A-Z0-9_]*$ ]] || continue
    value="${value#"${value%%[![:space:]]*}"}"
    value="${value%"${value##*[![:space:]]}"}"
    if [[ ${#value} -ge 2 ]]; then
      if [[ "$value" == \"*\" && "$value" == *\" ]]; then
        value="${value:1:${#value}-2}"
      elif [[ "$value" == \'*\' && "$value" == *\' ]]; then
        value="${value:1:${#value}-2}"
      fi
    fi
    [[ -z "$value" ]] && continue
    [[ -n "${!key:-}" ]] || export "$key=$value"
  done < "$file"
}

ENV_FILE="$ROOT/.env"
[[ -f "$ENV_FILE" ]] || ENV_FILE="$ROOT/.env.service"
if [[ -f "$ENV_FILE" ]]; then
  # Variables already set by the caller win over the file (e.g. PP_SERVICE_DATA for a second instance).
  load_env_file "$ENV_FILE"
elif [[ "$KIND" == "global" || "$KIND" == "korean" ]]; then
  echo "안내: .env 파일이 없습니다. 필요 시 'cp .env.example .env && chmod 600 .env'로 만들고 API 키를 설정하세요." >&2
fi
case "$KIND" in
  global)
    export PP_LLM_PROVIDER=anthropic PP_SENTENCE_PROVIDER=anthropic PP_DECISION_PROVIDER=typesafe
    unset PP_JEV_PROVIDER PP_JEV_URL PP_JEV_MODEL PP_SENTENCE_MODEL PP_DECISION_MODEL PP_LLM_BASE_URL PP_LLM_API_KEY ;;
  korean)
    export PP_LLM_PROVIDER=anthropic PP_SENTENCE_PROVIDER=upstage PP_SENTENCE_MODEL=solar-mini-4
    export PP_DECISION_PROVIDER=upstage PP_DECISION_MODEL="${PP_KOREAN_DECISION_MODEL:-solar-decide}" PP_UPSTAGE_REGION=kr
    unset PP_JEV_PROVIDER PP_JEV_URL PP_JEV_MODEL UPSTAGE_BASE_URL PP_LLM_BASE_URL PP_LLM_API_KEY
    echo "한국 리전 선택은 실측 전(probe pending)입니다. M7 확인 전 국내 처리 사용 가능을 보증하지 않습니다." >&2 ;;
  local)
    export PP_LLM_PROVIDER=anthropic PP_SENTENCE_PROVIDER=anthropic PP_DECISION_PROVIDER=local PP_DECISION_MODEL=tev1:4b
    export PP_JEV_URL="${PP_LOCAL_DECISION_URL:-http://127.0.0.1:11434/v1/systemone}"
    unset PP_JEV_PROVIDER PP_JEV_MODEL PP_LLM_BASE_URL PP_LLM_API_KEY
    echo "문장은 Anthropic으로 전송되며 판단만 로컬입니다." >&2 ;;
  mock)
    export PP_LLM_PROVIDER=mock PP_JEV_PROVIDER=mock
    unset PP_SENTENCE_PROVIDER PP_DECISION_PROVIDER ;;
  *)
    echo "usage: $0 global|korean|local|mock" >&2; exit 2 ;;
esac
export PP_MODEL_PROFILE="$KIND"
PY_BIN="${PP_PYTHON:-$ROOT/.venv/bin/python}"
if [[ ! -x "$PY_BIN" ]]; then
  echo "오류: Python 가상환경($PY_BIN)이 없습니다. 먼저 'python3.12 -m venv .venv && .venv/bin/pip install -r engine/requirements.txt -r engine/requirements-service.txt'를 실행하세요." >&2
  exit 1
fi
cd "$ROOT/engine"
exec "$PY_BIN" -m ppservice serve --host 127.0.0.1 --port "${PP_LOCAL_PORT:-8800}"
