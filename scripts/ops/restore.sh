#!/usr/bin/env bash
# Replaces the database with a copy of backup.sh. The replaced database stays under another name until you drop it.
#
# Usage: scripts/ops/restore.sh <file> --yes
# Stop everything except PostgreSQL first. The copy must come from the same or an older version of the application:
# the migrations that run at the next start can only go forward.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
[[ $# -eq 2 && -f "$1" && "$2" == --yes ]] || { echo "Usage: $0 <file> --yes" >&2; exit 2; }
file="$1" name="$(database_name)" postgres="$(container postgres)"
old="${name}_before_$(date -u +%Y%m%d%H%M%S)"

admin() {
  in_postgres sh -c 'psql --username "$POSTGRES_USER" --dbname postgres --no-psqlrc -v ON_ERROR_STOP=1 \
    -v name="$1" -v old="$2" -qAt' sh "$name" "$old"
}

saved_name="$(in_postgres pg_restore --list < "$file" | sed -n 's/^; *dbname: //p')"
if [[ "$saved_name" != "$name" ]]; then
  echo "The copy holds the database $saved_name, but this stack uses $name" >&2
  exit 1
fi
connections="$(admin <<< "SELECT count(*) FROM pg_stat_activity WHERE datname = :'name';")"
if [[ "$connections" != 0 ]]; then
  echo "$connections connections use the database. Stop the applications first." >&2
  exit 1
fi

undo_changes() {
  # The process in the container outlives its client and could create the database again.
  in_postgres sh -c 'for file in $(grep -ls "PGAPPNAME=$1" /proc/[0-9]*/environ); do
    process="${file#/proc/}"; kill "${process%/environ}"; done' sh "$old" || true
  # The old name exists only after the replacement has begun, so the original is never dropped.
  admin > /dev/null <<'SQL'
SELECT count(pg_terminate_backend(pid, 10000)) FROM pg_stat_activity WHERE application_name = :'old';
SELECT count(*) AS is_renamed FROM pg_database WHERE datname = :'old' \gset
\if :is_renamed
DROP DATABASE IF EXISTS :"name" WITH (FORCE);
ALTER DATABASE :"old" RENAME TO :"name";
\endif
SQL
}

# A trap for ERR would miss the errors inside of the functions, and one for EXIT runs once for every way out.
undo() {
  local status=$?
  trap '' INT TERM HUP
  trap - EXIT
  # A signal can reach the copy of this script that is about to become the client of Docker.
  [[ "$BASHPID" == "$$" ]] || exit "$status"
  [[ -z "$restoring" ]] || kill "$restoring" 2> /dev/null || true
  if undo_changes; then
    echo "The restore failed. The database is as it was before." >&2
  else
    echo "The restore failed, and so did the return to the state before it. The original data is in the database $old." >&2
    echo "If there is no such database, nothing was replaced and the data is still in $name." >&2
  fi
  exit "$((status ? status : 1))"
}

restoring=""
trap undo EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP
admin <<< 'ALTER DATABASE :"name" RENAME TO :"old";'
# --create brings the rights to connect back too, which belong to the database and not to a table.
# Bash handles a signal only between two commands, but it interrupts wait. Docker is called without a function, so that
# the process is its client and not a shell around it.
docker exec --interactive "$postgres" env PGAPPNAME="$old" sh -c \
  'exec pg_restore --username "$POSTGRES_USER" --create --exit-on-error --dbname postgres' < "$file" &
restoring=$!
wait "$restoring"
restoring=""
[[ "$(query <<< "SELECT count(*) > 0 FROM alembic_version;")" == t ]]
trap - EXIT INT TERM HUP

echo "$name is restored. When the application works, delete the replaced database, which holds personal data too:"
echo "  docker exec $postgres sh -c 'dropdb --username \"\$POSTGRES_USER\" $old'"
