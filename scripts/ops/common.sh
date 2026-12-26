# Shared by the operation scripts. Set COMPOSE_PROJECT_NAME when the stack has another name.
set -euo pipefail
# Git Bash must not change the paths inside the containers.
export MSYS_NO_PATHCONV=1
project="${COMPOSE_PROJECT_NAME:-ai-interview-tutor}"

container() {
  local ids
  # Not --latest: it also returns a container that has stopped.
  ids="$(docker ps --quiet --filter "label=com.docker.compose.project=$project" \
    --filter "label=com.docker.compose.service=$1" --filter label=com.docker.compose.oneoff=False)"
  [[ -n "$ids" ]] || { echo "Service $1 of the project $project does not run" >&2; return 1; }
  # The newest one comes first.
  echo "${ids%%$'\n'*}"
}

# The local socket of the image trusts the administrator, so no password is needed or shown.
in_postgres() {
  docker exec --interactive "$(container postgres)" "$@"
}

database_name() {
  in_postgres sh -c 'printf %s "${POSTGRES_DB:-postgres}"'
}

query() {
  in_postgres sh -c 'psql --username "$POSTGRES_USER" --dbname "${1:-$POSTGRES_DB}" --no-psqlrc -v ON_ERROR_STOP=1 -qAtF " "' \
    sh "${1:-}"
}
