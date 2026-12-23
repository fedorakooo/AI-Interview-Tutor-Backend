#!/usr/bin/env bash
# Runs tests/e2e against a disposable Compose stack. See tests/e2e/README.md.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

usage() {
  cat <<'USAGE'
Usage: scripts/run_e2e.sh [options]
  --build-only        Build the images and exit
  --no-build          Use the images that are already built
  --runs N            Run the suite N times in a row, each time from empty volumes (default 1)
  --stop SERVICE      Stop a service before the tests, to check that the suite fails
  --update-snapshots  Save the current OpenAPI schemas as the new snapshots
USAGE
}

runs=1 build=true build_only=false stopped_service=""
while (($#)); do
  case "$1" in
    --build-only) build_only=true ;;
    --no-build) build=false ;;
    --runs) runs="$2"; shift ;;
    --stop) stopped_service="$2"; shift ;;
    --update-snapshots) export E2E_UPDATE_SNAPSHOTS=1 ;;
    -h | --help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
  esac
  shift
done
if ! [[ "$runs" =~ ^[1-9][0-9]*$ ]]; then
  echo "--runs needs a positive number" >&2
  exit 2
fi

# Development keys from the repository; the stack is disposable and not reachable from outside.
PUBLIC_KEY="$(tr -d '\r' < tests/fixtures/dev_rsa_public.pem)"
PRIVATE_KEY="$(tr -d '\r' < tests/fixtures/dev_rsa_private.pem)"
export PUBLIC_KEY PRIVATE_KEY

log_dir=e2e-logs

# --env-file keeps Compose from reading the developer's own .env file.
compose() {
  docker compose --project-name ait-e2e --env-file .env.example \
    --file docker-compose.yaml --file docker-compose.e2e.yaml --profile tests "$@"
}

redact() {
  sed -E \
    -e 's/-----BEGIN.*-----END[^-]*-----/[redacted key]/g' \
    -e '/-----BEGIN/,/-----END/c\[redacted key]' \
    -e 's/eyJ[A-Za-z0-9_-]+(\.[A-Za-z0-9_-]+)*/[redacted token]/g' \
    -e 's/([Bb]earer )[^[:space:]"]+/\1[redacted]/g' \
    -e 's/("invitation_token": *")[^"]+/\1[redacted]/g' \
    -e 's#(/(workspace-)?invitations/)[^/ ?"]+#\1[redacted]#g' \
    -e 's#(://[^:/ ]+:)[^@/ ]+@#\1[redacted]@#g' \
    -e 's/[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+/[redacted email]/g'
}

save_logs() {
  mkdir -p "$log_dir"
  compose ps --all > "$log_dir/containers.txt" || true
  local service
  for service in $(compose config --services); do
    compose logs --no-color --no-log-prefix --timestamps "$service" 2>&1 | redact > "$log_dir/$service.log" || true
  done
  cat "$log_dir/containers.txt"
  for service in "$log_dir"/*.log; do
    echo "--- $service (last 40 lines)"
    tail -n 40 "$service"
  done
}

remove_stack() {
  compose down --volumes --remove-orphans --timeout 5 > /dev/null 2>&1
}

# Every application container may hold only its own credentials.
check_credentials() {
  local service expected actual
  while read -r service expected; do
    actual="$(compose exec -T "$service" printenv < /dev/null | tr -d '\r' | cut -d= -f1 \
      | grep -E '^[A-Z0-9_]*(PASSWORD|SECRET|SECRET_KEY|API_KEY|ACCESS_KEY|PRIVATE_KEY|TOKEN|PEPPER)$' | sort | xargs)"
    if [[ "$actual" != "$expected" ]]; then
      printf 'Credentials of %s differ from the expected ones\n  expected: %s\n  actual:   %s\n' \
        "$service" "$expected" "$actual" >&2
      return 1
    fi
  done <<'SERVICES'
platform-core GOOGLE_API_KEY INTERNAL_SERVICE_TOKEN OPENAI_API_KEY OPENROUTER_API_KEY POSTGRES_PASSWORD POSTGRES_SERVICE_PASSWORD PRIVATE_KEY RABBITMQ_PASSWORD REDIS_PASSWORD S3_ACCESS_KEY S3_SECRET_ACCESS_KEY
user-management ASSESSMENT_INTERNAL_SERVICE_TOKEN ASSESSMENT_INVITATION_TOKEN_PEPPER POSTGRES_PASSWORD PRIVATE_KEY RABBITMQ_PASSWORD S3_ACCESS_KEY S3_SECRET_ACCESS_KEY
interview-service GOOGLE_API_KEY INTERNAL_SERVICE_TOKEN OPENAI_API_KEY OPENROUTER_API_KEY PLATFORM_CORE_INTERNAL_SERVICE_TOKEN POSTGRES_PASSWORD RABBITMQ_PASSWORD REDIS_PASSWORD USER_MANAGEMENT_INTERNAL_SERVICE_TOKEN
analyze-service GOOGLE_API_KEY OPENAI_API_KEY OPENROUTER_API_KEY RABBITMQ_PASSWORD S3_ACCESS_KEY S3_SECRET_ACCESS_KEY
ai-processing-service GOOGLE_API_KEY OPENAI_API_KEY OPENROUTER_API_KEY PLATFORM_CORE_INTERNAL_SERVICE_TOKEN RABBITMQ_PASSWORD
notification-service POSTGRES_PASSWORD RABBITMQ_PASSWORD SES_AWS_ACCESS_KEY SES_AWS_SECRET_ACCESS_KEY
SERVICES
}

finish() {
  local status=$?
  if ((status != 0)) && [[ "$stack_started" == true ]]; then
    echo "The e2e run failed with exit code $status" >&2
    save_logs || true
  fi
  remove_stack || true
  exit "$status"
}

# Wait until the running test prints the line, or fail when it ends without it.
wait_for_line() {
  local file="$1" line="$2" process="$3"
  until grep -qF "$line" "$file"; do
    kill -0 "$process" 2> /dev/null || return 1
    sleep 1
  done
}

# The test cannot reach Docker, so it asks this script to stop and to start Platform Core.
test_core_outage() {
  local output="$log_dir/core-outage.txt" status=0 tests
  mkdir -p "$log_dir"
  : > "$output"
  compose run --rm --no-deps -T e2e-tests pytest -m core_outage -s < /dev/null > "$output" 2>&1 &
  tests=$!
  if wait_for_line "$output" "CORE_OUTAGE: stop" "$tests"; then
    compose --progress quiet stop platform-core
  fi
  if wait_for_line "$output" "CORE_OUTAGE: start" "$tests"; then
    compose --progress quiet start platform-core
  fi
  wait "$tests" || status=$?
  # CI uploads this directory, so the raw output must not stay there.
  redact < "$output" > "$output.redacted"
  mv "$output.redacted" "$output"
  cat "$output"
  return "$status"
}

compose config --quiet
if [[ "$build" == true ]]; then
  compose build
fi
if [[ "$build_only" == true ]]; then
  exit 0
fi

rm -rf "$log_dir"
stack_started=false
trap finish EXIT

for ((run = 1; run <= runs; run++)); do
  echo "=== e2e run $run of $runs"
  remove_stack
  stack_started=true
  compose --progress quiet up --detach --no-build --wait --wait-timeout 300 $(compose config --services | grep -vx e2e-tests)
  check_credentials
  if [[ -n "$stopped_service" ]]; then
    echo "Stopping $stopped_service"
    compose --progress quiet stop "$stopped_service"
  fi
  compose run --rm --no-deps -T e2e-tests 2>&1 | redact
  test_core_outage
done
echo "=== all $runs e2e runs passed"
