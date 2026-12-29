#!/usr/bin/env bash
# Kills every service in the middle of an interview and checks that no event is lost and nothing is charged twice.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
# Git Bash must not change the paths inside the containers.
export MSYS_NO_PATHCONV=1

usage() {
  cat <<'USAGE'
Usage: scripts/run_failures.sh [--no-build] [service...]
  --no-build   Use the images that are already built, also those of scripts/run_e2e.sh
Services: rabbitmq redis platform-core interview-service ai-processing-service notification-service analyze-service
          (default: all)
FAILURES_PROJECT names the Compose project (default: ait-failures). With KEEP_STACK=true a running stack is used and kept.
USAGE
}

build=true victims=()
while (($#)); do
  case "$1" in
    --no-build) build=false ;;
    -h | --help) usage; exit 0 ;;
    *) victims+=("$1") ;;
  esac
  shift
done
((${#victims[@]})) || victims=(rabbitmq redis platform-core interview-service ai-processing-service
  notification-service analyze-service)

# Development keys from the repository; the stack is disposable and not reachable from outside.
PUBLIC_KEY="$(tr -d '\r' < tests/fixtures/dev_rsa_public.pem)"
PRIVATE_KEY="$(tr -d '\r' < tests/fixtures/dev_rsa_private.pem)"
export PUBLIC_KEY PRIVATE_KEY

# --env-file keeps Compose from reading the developer's own .env file.
compose() {
  docker compose --project-name "${FAILURES_PROJECT:-ait-failures}" --env-file .env.example \
    --file docker-compose.yaml --file docker-compose.e2e.yaml --file tests/failures/docker-compose.failures.yaml \
    --profile tests "$@"
}

scenario() {
  compose run --rm --no-deps -T e2e-tests python /failures/failures.py "$@"
}

# Without the model the CV worker cannot finish, so it is killed for sure while it holds the task.
hold_cv_task() {
  local deadline=$((SECONDS + 120))
  compose --progress quiet pause fake-llm
  scenario cv analyze-service
  until compose exec -T rabbitmq rabbitmqctl --quiet list_queues name messages_unacknowledged < /dev/null \
    | awk '$1 == "cv-analyze-stream" && $2 > 0 { found = 1 } END { exit !found }'; do
    if ((SECONDS >= deadline)); then
      echo "The CV worker has not taken the task" >&2
      # A kept stack must not stay with a paused model.
      compose --progress quiet unpause fake-llm
      return 1
    fi
    sleep 1
  done
}

services=(platform-core interview-service ai-processing-service notification-service analyze-service fake-llm fake-ses)
if [[ "$build" == true ]]; then
  compose build platform-core-migrations platform-core interview-migrations interview-service \
    ai-processing-service notification-service analyze-service docling-models e2e-tests
fi
if [[ "${KEEP_STACK:-false}" != true ]]; then
  trap 'compose down --volumes --remove-orphans --timeout 5 > /dev/null 2>&1' EXIT
fi
mkdir -p tests/failures/results
compose --progress quiet up --detach --no-build --wait --wait-timeout 300 "${services[@]}"

echo "== Interviews"
scenario prepare "${victims[@]}"
for victim in "${victims[@]}"; do
  echo "== $victim is killed"
  if [[ "$victim" == analyze-service ]]; then
    hold_cv_task
  fi
  compose kill "$victim" > /dev/null 2>&1
  if [[ "$victim" == analyze-service ]]; then
    compose --progress quiet unpause fake-llm
  fi
  scenario end "$victim"
  compose --progress quiet up --detach --no-build --no-deps --wait --wait-timeout 120 "$victim"
done
compose --progress quiet up --detach --no-build --wait --wait-timeout 120 "${services[@]}"

echo "== Results"
status=0
scenario check "${victims[@]}" || status=1
dead="$(compose exec -T rabbitmq rabbitmqctl --quiet list_queues name messages | awk '$1 ~ /[.]dlq$/ && $2 > 0')"
if [[ -n "$dead" ]]; then
  echo "FAILED messages in the dead letter queues:"
  echo "$dead"
  status=1
fi
rm -rf tests/failures/results
exit "$status"
