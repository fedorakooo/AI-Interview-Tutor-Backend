#!/usr/bin/env bash
# Stands for Docker with a running stack. $STAND holds the answers:
#   containers       lines "service|status", the newest container first
#   queues, outbox   the answers of RabbitMQ and PostgreSQL
#   late             the number of late reports
#   <service>.log    the log of a service
set -euo pipefail
cd "$STAND"
command="$*"
case "$1" in
  ps)
    service="$(sed -nE 's/.*com\.docker\.compose\.service=([a-z-]+).*/\1/p' <<< "$command")"
    # Like in Docker, --latest and --all also show the containers that have stopped.
    [[ "$command" == *--all* || "$command" == *--latest* ]] && shown='.*' || shown='Up .*'
    found="$(grep -E "^${service:-[a-z-]+}[|]$shown\$" containers || true)"
    if [[ "$command" == *--format* ]]; then
      tr '|' ' ' <<< "$found"
    elif [[ "$command" == *--latest* ]]; then
      cut -d '|' -f 1 <<< "$found" | head -n 1
    else
      cut -d '|' -f 1 <<< "$found"
    fi
    ;;
  inspect) echo "${!#}" ;;
  logs) cat "${!#}.log" 2> /dev/null || true ;;
  exec)
    shift
    [[ "$1" != --interactive ]] || shift
    grep -qE "^$1[|]Up " containers || { echo "container $1 is not running" >&2; exit 1; }
    if [[ "$command" == *rabbitmqctl* ]]; then
      cat queues
    else
      sql="$(cat)"
      case "$sql" in
        *"published_at IS NULL"*) cat outbox ;;
        *"finished_at IS NULL"*) cat late ;;
        *"percentile_cont"*) echo "3 12.0 20.5" ;;
        *) echo 1 ;;
      esac
    fi
    ;;
esac
