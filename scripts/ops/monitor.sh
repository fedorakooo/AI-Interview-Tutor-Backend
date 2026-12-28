#!/usr/bin/env bash
# Prints the state of a running stack. Exit code 1 means that a person has to look, so cron or a timer can alert.
# Every reason is on a line that starts with ALERT.
#
# Usage: scripts/ops/monitor.sh [minutes]   the period for the logs and the durations, 60 by default
# MONITOR_SERVICES services that must run (default: the applications, PostgreSQL, Redis and RabbitMQ)
# MAX_OUTBOX_AGE   oldest unsent message in seconds (default 120)
# MAX_REPORT_AGE   oldest unfinished report in seconds (default 600)
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
minutes="${1:-60}" status=0
[[ "$minutes" =~ ^[0-9]+$ ]] || { echo "The period is a number of minutes" >&2; exit 2; }

alert() {
  echo "ALERT $*"
  status=1
}

echo "== Containers"
states="$(docker ps --all --filter "label=com.docker.compose.project=$project" \
  --filter label=com.docker.compose.oneoff=False --format '{{.Label "com.docker.compose.service"}} {{.Status}}')"
while read -r broken; do
  [[ -z "$broken" ]] || alert "$broken"
done < <(grep -E 'Restarting|unhealthy|Paused|Dead|Exited \([1-9]' <<< "$states")
for service in ${MONITOR_SERVICES:-platform-core interview-service analyze-service ai-processing-service \
  notification-service postgres redis rabbitmq}; do
  grep -q "^$service Up " <<< "$states" || alert "$service does not run"
done

echo "== Queues"
queues="$(docker exec "$(container rabbitmq)" rabbitmqctl --quiet list_queues name messages consumers)" ||
  alert "the queues cannot be read"
dead="$(awk '$1 ~ /[.]dlq$/ && $2 > 0 {print $1, $2}' <<< "$queues")"
[[ -z "$dead" ]] || alert "messages in the dead letter queues: $dead"
unread="$(awk 'NF == 3 && $1 != "name" && $1 !~ /[.](dlq|retry[.].*)$/ && $3 == 0 {print $1}' <<< "$queues")"
[[ -z "$unread" ]] || alert "queues without a consumer: $unread"
awk 'NF == 3 && $1 != "name" && $2 > 0 {print $1, $2}' <<< "$queues"

if ! query <<< "SELECT 1;" > /dev/null; then
  alert "the database cannot be read, so the messages, the reports and the models are not checked"
  exit "$status"
fi

echo "== Unsent messages: table, number, age of the oldest in seconds"
unsent="$(query <<'SQL'
SELECT 'outbox_messages', count(*), coalesce(extract(epoch FROM now() - min(created_at)), 0)::int
FROM public.outbox_messages WHERE published_at IS NULL
UNION ALL
SELECT 'interview.outbox_messages', count(*), coalesce(extract(epoch FROM now() - min(created_at)), 0)::int
FROM interview.outbox_messages WHERE published_at IS NULL;
SQL
)"
while read -r table count age; do
  echo "$table $count $age"
  ((age <= ${MAX_OUTBOX_AGE:-120})) || alert "$table does not send"
done <<< "$unsent"

echo "== Reports: number, median and p95 of the seconds from the end of the interview"
query <<SQL
SELECT count(*), coalesce(round(percentile_cont(0.5) WITHIN GROUP (ORDER BY s)::numeric, 1), 0),
       coalesce(round(percentile_cont(0.95) WITHIN GROUP (ORDER BY s)::numeric, 1), 0)
FROM (SELECT extract(epoch FROM a.finished_at - i.finished_at) AS s
      FROM public.assessments a JOIN public.interview_sessions i ON i.id = a.session_id
      WHERE a.finished_at > now() - interval '$minutes minutes') d;
SQL
late="$(query <<SQL
SELECT count(*) FROM public.assessments
WHERE finished_at IS NULL AND created_at < now() - interval '${MAX_REPORT_AGE:-600} seconds';
SQL
)"
((late == 0)) || alert "$late reports are late"

echo "== Models: calls, input tokens, output tokens, dollars, calls without a price"
query <<SQL
SELECT provider, model, count(*), sum(input_tokens), sum(output_tokens),
       round(coalesce(sum(amount_microdollars), 0) / 1000000.0, 4), count(*) FILTER (WHERE unpriced)
FROM public.credit_ledger
WHERE kind = 'model_usage' AND occurred_at > now() - interval '$minutes minutes' GROUP BY provider, model;
SQL

echo "== Logs: service, errors"
for id in $(docker ps --quiet --filter "label=com.docker.compose.project=$project"); do
  service="$(docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' "$id")"
  case "$service" in postgres | redis | rabbitmq | localstack | nginx) continue ;; esac
  logs="$(docker logs --since "${minutes}m" "$id" 2>&1)"
  errors="$(grep -cE ' - (ERROR|CRITICAL) - |^Traceback' <<< "$logs" || true)"
  ((errors == 0)) || echo "$service $errors"
  ! grep -q DLQ_ALERT <<< "$logs" || alert "$service moved a message to a dead letter queue"
done
exit "$status"
