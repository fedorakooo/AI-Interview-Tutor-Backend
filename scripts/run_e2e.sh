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
  --stop SERVICE      Stop a service before the tests, the run must then fail
  --check-outage SERVICE
                      Run the tests that need the service with it and without it. Succeeds only when they pass first and
                      fail after the stop
  --update-snapshots  Save the current OpenAPI schemas as the new snapshots
USAGE
}

runs=1 build=true build_only=false stopped_service="" checked_service=""
while (($#)); do
  case "$1" in
    --build-only) build_only=true ;;
    --no-build) build=false ;;
    --runs) runs="${2:?a number is missing}"; shift ;;
    --stop) stopped_service="${2:?a service is missing}"; shift ;;
    --check-outage) checked_service="${2:?a service is missing}"; shift ;;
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
platform-core GOOGLE_API_KEY INTERNAL_SERVICE_TOKEN OPENAI_API_KEY OPENROUTER_API_KEY PAYMENTS_STRIPE_SECRET_KEY PAYMENTS_STRIPE_WEBHOOK_SECRET POSTGRES_PASSWORD POSTGRES_SERVICE_PASSWORD PRIVATE_KEY RABBITMQ_PASSWORD REDIS_PASSWORD S3_ACCESS_KEY S3_SECRET_ACCESS_KEY
interview-service GOOGLE_API_KEY INTERNAL_SERVICE_TOKEN OPENAI_API_KEY OPENROUTER_API_KEY PLATFORM_CORE_INTERNAL_SERVICE_TOKEN POSTGRES_PASSWORD RABBITMQ_PASSWORD REDIS_PASSWORD
analyze-service GOOGLE_API_KEY OPENAI_API_KEY OPENROUTER_API_KEY RABBITMQ_PASSWORD S3_ACCESS_KEY S3_SECRET_ACCESS_KEY
ai-processing-service GOOGLE_API_KEY OPENAI_API_KEY OPENROUTER_API_KEY PLATFORM_CORE_INTERNAL_SERVICE_TOKEN RABBITMQ_PASSWORD
notification-service POSTGRES_PASSWORD RABBITMQ_PASSWORD SES_AWS_ACCESS_KEY SES_AWS_SECRET_ACCESS_KEY SMTP_PASSWORD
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

# A test cannot reach Docker, so it prints "MARKER: step" and this script answers with a Compose command.
# Usage: test_outage MARKER [STEP COMMAND]...
test_outage() {
  local marker="$1" status=0 tests output
  shift
  output="$log_dir/${marker//_/-}.txt"
  mkdir -p "$log_dir"
  : > "$output"
  compose run --rm --no-deps -T e2e-tests pytest -m "$marker" -s < /dev/null > "$output" 2>&1 &
  tests=$!
  while (($#)); do
    if wait_for_line "$output" "${marker^^}: $1" "$tests"; then
      # shellcheck disable=SC2086
      compose --progress quiet $2
    fi
    shift 2
  done
  wait "$tests" || status=$?
  # CI uploads this directory, so the raw output must not stay there.
  redact < "$output" > "$output.redacted"
  mv "$output.redacted" "$output"
  cat "$output"
  return "$status"
}

# The logs stay in this pipe: a finding is a secret, so the check prints only its kind and its line.
check_logs() {
  local services
  services="$(compose config --services | grep -vE '^(fake-.*|e2e-tests|docling-models)$')"
  # shellcheck disable=SC2086
  compose logs --no-color $services 2>&1 | compose run --rm --no-deps -T e2e-tests python log_check.py $services
}

# monitor.sh is quiet after the tests. A message that nobody can process ends in a dead letter queue and is an alert.
check_monitor() {
  local output status=0 deadline=$((SECONDS + 60))
  local expected="ALERT messages in the dead letter queues: send-email-requested.dlq 1"
  COMPOSE_PROJECT_NAME=ait-e2e bash scripts/ops/monitor.sh
  compose exec -T rabbitmq sh -c 'rabbitmqadmin --username "$RABBITMQ_DEFAULT_USER" --password "$RABBITMQ_DEFAULT_PASS" \
    publish message --routing-key send-email-requested --payload broken' < /dev/null
  while true; do
    status=0
    output="$(COMPOSE_PROJECT_NAME=ait-e2e bash scripts/ops/monitor.sh)" || status=$?
    if ((status == 1)) && grep -qxF "$expected" <<< "$output"; then
      break
    fi
    if ((SECONDS >= deadline)); then
      echo "monitor.sh does not report the message in the dead letter queue" >&2
      return 1
    fi
    sleep 2
  done
  echo "$output"
}

# One id leads from the creation of an interview through every service to its report.
check_trace() {
  local id output step
  id="$(compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -qAt -c "
    SELECT assessment.session_id FROM public.assessments AS assessment
    JOIN public.credit_ledger AS ledger ON ledger.operation_id = assessment.session_id
    WHERE assessment.status = '"'ready'"' ORDER BY assessment.created_at DESC LIMIT 1"' < /dev/null | tr -d '\r')"
  output="$(COMPOSE_PROJECT_NAME=ait-e2e bash scripts/ops/trace_interview.sh "$id")"
  for step in ' session created$' ' session started$' ' runtime candidate_message$' ' ledger ' ' session completed$' \
    ' report created$' ' report ready$' '^platform-core: ' '^interview-service: ' '^ai-processing-service: '; do
    if ! grep -qE -- "$step" <<< "$output"; then
      echo "trace_interview.sh does not show the step \"$step\" of the interview $id" >&2
      return 1
    fi
  done
  echo "=== trace_interview.sh follows one interview through Core, the Runtime and the report worker"
}

start_stack() {
  remove_stack
  stack_started=true
  compose --progress quiet up --detach --no-build --wait --wait-timeout 300 $(compose config --services | grep -vx e2e-tests)
}

# Tests that notice the loss of the service soon. Without a choice here the whole suite runs.
tests_of() {
  case "$1" in
    platform-core) echo test_platform_core.py ;;
    interview-service) echo test_openapi_snapshots.py ;;
  esac
}

check_outage() {
  local service="$1" output="$log_dir/outage.txt" status=0 tests
  tests="$(tests_of "$service")"
  echo "=== the tests pass with $service"
  # shellcheck disable=SC2086
  compose run --rm --no-deps -T e2e-tests pytest $tests 2>&1 | redact
  compose --progress quiet stop "$service"
  echo "=== the tests fail without $service"
  mkdir -p "$log_dir"
  # shellcheck disable=SC2086
  compose run --rm --no-deps -T e2e-tests pytest $tests 2>&1 | redact > "$output" || status=$?
  tail -n 15 "$output"
  # Compose returns 1 for its own errors too, so the summary of pytest has to name failed tests.
  if ((status != 1)) || ! grep -qE '^=+ ([0-9]+ [a-z]+, )*[0-9]+ failed' "$output"; then
    echo "Without $service the tests must fail, but pytest ended with the code $status" >&2
    return 1
  fi
  echo "=== the tests notice the loss of $service"
}

compose config --quiet
for service in $stopped_service $checked_service; do
  if ! compose config --services | grep -vx e2e-tests | grep -qxF -- "$service"; then
    echo "The stack has no service $service" >&2
    exit 2
  fi
done
if [[ "$build" == true ]]; then
  compose build
fi
if [[ "$build_only" == true ]]; then
  exit 0
fi

rm -rf "$log_dir"
stack_started=false
trap finish EXIT

if [[ -n "$checked_service" ]]; then
  start_stack
  check_outage "$checked_service"
  exit 0
fi

for ((run = 1; run <= runs; run++)); do
  echo "=== e2e run $run of $runs"
  start_stack
  check_credentials
  if [[ -n "$stopped_service" ]]; then
    echo "Stopping $stopped_service"
    compose --progress quiet stop "$stopped_service"
  fi
  compose run --rm --no-deps -T e2e-tests 2>&1 | redact
  test_outage core_outage stop "stop platform-core" start "start platform-core"
  # Docker calls a container unhealthy for a moment after a pause, so the start must not wait for dependencies.
  test_outage runtime_outage hold "pause fake-llm" kill "kill --signal KILL interview-service" \
    release "unpause fake-llm" start "up --detach --no-deps --no-build --no-recreate interview-service"
  check_logs
  check_trace
  check_monitor
done
echo "=== all $runs e2e runs passed"
