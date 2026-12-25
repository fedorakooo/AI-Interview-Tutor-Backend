#!/usr/bin/env bash
# Follows one interview from its creation to the report by the id of the session. It prints no texts and no addresses.
#
# Usage: scripts/ops/trace_interview.sh <session id>
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
id="${1:-}"
[[ "$id" =~ ^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$ ]] || { echo "Usage: $0 <session id>" >&2; exit 2; }

echo "== Database"
query <<SQL | sort
SELECT created_at, 'session created' FROM public.interview_sessions WHERE id = '$id'
UNION ALL SELECT started_at, 'session started' FROM public.interview_sessions WHERE id = '$id' AND started_at IS NOT NULL
UNION ALL SELECT finished_at, 'session ' || status FROM public.interview_sessions WHERE id = '$id' AND finished_at IS NOT NULL
UNION ALL SELECT occurred_at, 'runtime ' || event_type FROM interview.session_events WHERE session_id::text = '$id'
UNION ALL SELECT occurred_at, 'ledger ' || kind || coalesce(' ' || model, '') FROM public.credit_ledger WHERE operation_id = '$id'
UNION ALL SELECT created_at, 'report created' FROM public.assessments WHERE session_id = '$id'
UNION ALL SELECT finished_at, 'report ' || status FROM public.assessments WHERE session_id = '$id' AND finished_at IS NOT NULL;
SQL

assessment="$(query <<< "SELECT id FROM public.assessments WHERE session_id = '$id';")"
echo "== Logs"
for container_id in $(docker ps --all --quiet --filter "label=com.docker.compose.project=$project"); do
  service="$(docker inspect --format '{{index .Config.Labels "com.docker.compose.service"}}' "$container_id")"
  { docker logs "$container_id" 2>&1 | grep -E "$id${assessment:+|$assessment}" | sed "s/^/$service: /"; } || true
done
