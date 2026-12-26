#!/usr/bin/env bash
# Runs the load test of tests/load against a disposable Compose stack, the one of the e2e suite.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

usage() {
  cat <<'USAGE'
Usage: scripts/run_load.sh [options] [parameters]
Options:
  --build-only    Build the images and exit
  --no-build      Use the images that are already built, also those of scripts/run_e2e.sh
  --self-test     Run the tests of the measuring code without the services, and exit
Presets:
  --preset full        20 sessions of 30 minutes, the run of step 4.4 of the migration plan
  --preset acceptance  20 sessions of 5 minutes with 300 answers, enough for the p95. Growth is not evaluated
  --preset headroom    50 sessions of 5 minutes
  --preset smoke       4 sessions of 1 minute (default)
Parameters that replace values of the preset:
  --sessions N  --duration SECONDS  --turn-seconds S  --ramp-seconds S  --disconnect-share 0..1  --seed N
  --evaluation-latency MEDIAN:P95  --first-token-latency MEDIAN:P95  --token-interval MEDIAN:P95
  --report-latency MEDIAN:P95   (latencies in seconds)

LOAD_PROJECT names the Compose project (default: ait-load).
The report and the raw data are saved in tests/load/results/. The exit code is 1 when a threshold is not met.
USAGE
}

build=true build_only=false self_test=false parameters=()
while (($#)); do
  case "$1" in
    --build-only) build_only=true ;;
    --no-build) build=false ;;
    --self-test) self_test=true ;;
    -h | --help) usage; exit 0 ;;
    *) parameters+=("$1") ;;
  esac
  shift
done

# Development keys from the repository; the stack is disposable and not reachable from outside.
PUBLIC_KEY="$(tr -d '\r' < tests/fixtures/dev_rsa_public.pem)"
PRIVATE_KEY="$(tr -d '\r' < tests/fixtures/dev_rsa_private.pem)"
LOAD_STARTED_AT="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
LOAD_RUN_ID="$(date -u +%Y%m%d-%H%M%S)"
LOAD_COMMIT="$(git rev-parse --short HEAD)$(git diff --quiet HEAD || echo ' with uncommitted changes')"
LOAD_HOST="$(uname -srm)"
LOAD_DOCKER="$(docker version --format '{{.Server.Version}}')"
export PUBLIC_KEY PRIVATE_KEY LOAD_STARTED_AT LOAD_RUN_ID LOAD_COMMIT LOAD_HOST LOAD_DOCKER

# The interviews have no CV here, so the CV analysis and its large images are not needed.
services=(platform-core interview-service ai-processing-service notification-service fake-llm fake-ses)
images=(platform-core-migrations platform-core interview-migrations interview-service ai-processing-service
  notification-service e2e-tests)
logged_services=(interview-service platform-core ai-processing-service notification-service)
results="tests/load/results/$LOAD_RUN_ID"
project="${LOAD_PROJECT:-ait-load}"

# --env-file keeps Compose from reading the developer's own .env file.
compose() {
  docker compose --project-name "$project" --env-file .env.example \
    --file docker-compose.yaml --file docker-compose.e2e.yaml --file tests/load/docker-compose.load.yaml \
    --profile tests --profile load "$@"
}

runner() {
  compose run --rm --no-deps -T load-runner "$@"
}

# The rules that remove secrets from logs have one owner, the e2e script.
eval "$(sed -n '/^redact() {$/,/^}$/p' scripts/run_e2e.sh)"
declare -F redact > /dev/null || { echo "scripts/run_e2e.sh has no redact function" >&2; exit 2; }

save_logs() {
  local service
  for service in "${logged_services[@]}"; do
    compose logs --no-color --no-log-prefix --timestamps "$service" 2>&1 | redact > "$results/$service.log"
  done
}

sample_containers() {
  local containers
  containers="$(compose ps --quiet)"
  while true; do
    # shellcheck disable=SC2086
    docker stats --no-stream --format "$(date +%s)|{{.Name}}|{{.MemUsage}}|{{.CPUPerc}}" $containers 2> /dev/null \
      | sed "s/|$project-/|/" >> "$results/containers.txt" || true
    sleep 5
  done
}

sampler_pid=""
stop_sampler() {
  if [[ -n "$sampler_pid" ]]; then
    kill "$sampler_pid" 2> /dev/null || true
    wait "$sampler_pid" 2> /dev/null || true
    sampler_pid=""
  fi
}

remove_stack() {
  compose down --volumes --remove-orphans --timeout 5 > /dev/null 2>&1
}

finish() {
  local status=$?
  stop_sampler
  if ((status != 0)) && [[ "$stack_started" == true && ! -f "$results/raw.json" ]]; then
    echo "The load test stopped before it had results, exit code $status" >&2
    save_logs || true
    compose ps --all >&2 || true
  fi
  remove_stack || true
  if [[ -d "$results" ]]; then
    echo "Results: $results"
  fi
  exit "$status"
}

compose config --quiet
if [[ "$build" == true ]]; then
  compose build "${images[@]}"
fi
if [[ "$build_only" == true ]]; then
  exit 0
fi

mkdir -p tests/load/results
stack_started=false
trap finish EXIT
if [[ "$self_test" == true ]]; then
  compose run --rm --no-deps -T --entrypoint pytest load-runner --pyargs load -p no:cacheprovider
  exit 0
fi
# Wrong parameters must be reported before the stack starts.
runner check ${parameters[@]+"${parameters[@]}"}

mkdir -p "$results"
remove_stack || true
stack_started=true
compose --progress quiet up --detach --no-build --wait --wait-timeout 300 "${services[@]}"

sample_containers &
sampler_pid=$!
runner run ${parameters[@]+"${parameters[@]}"} 2>&1 | redact
stop_sampler
save_logs
runner report
