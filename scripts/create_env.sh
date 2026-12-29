#!/usr/bin/env bash
# Writes .env from .env.example with new keys and passwords. It never changes a file that exists.
#
# Usage: scripts/create_env.sh [openai|openrouter|google] [file]
# The provider answers for every AI task. The models are the ones that .env.example names for it.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
provider="${1:-openai}" file="${2:-.env}"
[[ "$provider" =~ ^(openai|openrouter|google)$ ]] || { echo "Usage: $0 [openai|openrouter|google] [file]" >&2; exit 2; }
[[ ! -e "$file" ]] || { echo "$file exists already. Its passwords belong to your data, so it stays." >&2; exit 1; }
command -v openssl > /dev/null || { echo "Install openssl first" >&2; exit 1; }

private_key="$(openssl genpkey -algorithm RSA -pkeyopt rsa_keygen_bits:3072 2> /dev/null | tr -d '\r')"
public_key="$(openssl pkey -pubout <<< "$private_key" | tr -d '\r')"
[[ "$private_key" == *BEGIN* && "$public_key" == *BEGIN* ]]
default="$(sed -n 's/^OPENAI_LLM__MODEL=//p' .env.example | tr -d '\r')"
model="$(sed -n "s/^${provider^^}_LLM__MODEL=//p" .env.example | tr -d '\r')"

umask 077
# The file appears only when it is complete.
trap 'rm -f "$file.part"' EXIT
while IFS= read -r line || [[ -n "$line" ]]; do
  line="${line%$'\r'}" name="${line%%=*}"
  case "$line" in
    # Compose reads a value in double quotes over several lines.
    PUBLIC_KEY=*) printf 'PUBLIC_KEY="%s"\n' "$public_key" ;;
    PRIVATE_KEY=*) printf 'PRIVATE_KEY="%s"\n' "$private_key" ;;
    POSTGRES_*PASSWORD=* | REDIS_*PASSWORD=* | RABBITMQ_PASSWORD=* | ASSESSMENT_INTERNAL_SERVICE_TOKEN=*)
      printf '%s=%s\n' "$name" "$(openssl rand -hex 24 | tr -d '\r')" ;;
    LLM_PROVIDER=*) printf 'LLM_PROVIDER=%s\n' "$provider" ;;
    [A-Z]*_MODELS="openai:$default") printf '%s=%s:%s\n' "$name" "$provider" "$model" ;;
    *) printf '%s\n' "$line" ;;
  esac
done < .env.example > "$file.part"
mv "$file.part" "$file"
echo "Wrote $file. Set ${provider^^}_API_KEY and the settings of the emails in it."
