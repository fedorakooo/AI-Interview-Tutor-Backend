#!/usr/bin/env bash
# Stands for Docker and PostgreSQL. Every file of $DATABASES is a database, and its text tells where it comes from.
set -euo pipefail
cd "$DATABASES"
if [[ "$1" == ps ]]; then
  echo container
  exit
fi
command="$*"
echo "${command//$'\n'/ }" >> "$CALLS"
case "$command" in
  *'pg_restore --list'*) echo '; dbname: app' ;;
  *'POSTGRES_DB:-postgres'*) printf app ;;
  *'pg_restore --username'*)
    echo copy > app
    case "$RESTORE" in
      fails) exit 1 ;;
      waits)
        touch "$CALLS.waits"
        exec sleep 5
        ;;
    esac
    ;;
  *psql*)
    sql="$(cat)"
    old="$(grep -o 'app_before_[0-9]*' <<< "$command" | head -1 || true)"
    if [[ "$sql" == *'"name" RENAME TO :"old"'* ]]; then
      mv app "$old"
    elif [[ "$sql" == *'"old" RENAME TO'* ]]; then
      [[ "$UNDO" == works ]] || exit 2
      # The script asks first whether the old name exists.
      if [[ -f "$old" ]]; then
        mv "$old" app
      fi
    elif [[ "$sql" == *pg_stat_activity* ]]; then
      echo 0
    elif [[ "$sql" == *alembic_version* ]]; then
      echo "$MIGRATED"
    elif [[ "$sql" == *'DROP DATABASE'* ]]; then
      rm -f app
    fi
    ;;
esac
