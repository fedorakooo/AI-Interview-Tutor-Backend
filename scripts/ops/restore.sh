#!/usr/bin/env bash
# Replaces the database with a copy of backup.sh. The replaced database stays under another name until you drop it.
#
# Usage: scripts/ops/restore.sh <file> --yes
# Stop everything except PostgreSQL first. The copy must come from the same or an older version of the application:
# the migrations that run at the next start can only go forward.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
[[ $# -eq 2 && -f "$1" && "$2" == --yes ]] || { echo "Usage: $0 <file> --yes" >&2; exit 2; }
file="$1" name="$(database_name)"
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

admin <<< 'ALTER DATABASE :"name" RENAME TO :"old";'
undo() {
  echo "The restore failed. The database is as it was before." >&2
  admin <<< 'DROP DATABASE IF EXISTS :"name";'
  admin <<< 'ALTER DATABASE :"old" RENAME TO :"name";'
}
trap undo ERR INT TERM
# --create brings the rights to connect back too, which belong to the database and not to a table.
in_postgres sh -c 'pg_restore --username "$POSTGRES_USER" --create --exit-on-error --dbname postgres' < "$file"
[[ "$(query <<< "SELECT count(*) > 0 FROM alembic_version;")" == t ]]
trap - ERR INT TERM

echo "$name is restored. When the application works, delete the replaced database, which holds personal data too:"
echo "  docker exec $(container postgres) sh -c 'dropdb --username \"\$POSTGRES_USER\" $old'"
