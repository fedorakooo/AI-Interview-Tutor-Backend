#!/usr/bin/env bash
# Saves PostgreSQL to a file. With --check the copy is restored next to the original, compared with it and removed.
#
# Usage: scripts/ops/backup.sh <file> [--check]
# The copy holds personal data: keep it encrypted and delete it after the period of the backups.
# The files of the CVs are in S3 and are not in the copy.
source "$(dirname "${BASH_SOURCE[0]}")/common.sh"
[[ $# -ge 1 && "$1" != -* ]] || { echo "Usage: $0 <file> [--check]" >&2; exit 2; }
file="$1" name="$(database_name)"
umask 077

in_postgres sh -c 'pg_dump --username "$POSTGRES_USER" --format custom "$POSTGRES_DB"' > "$file.part"
mv "$file.part" "$file"
echo "$name is saved, $(wc -c < "$file") bytes"
[[ "${2:-}" == --check ]] || exit 0

copy="${name}_restore_check"
trap 'in_postgres sh -c "dropdb --username \"\$POSTGRES_USER\" --if-exists --force \"\$1\"" sh "$copy"' EXIT
in_postgres sh -c 'createdb --username "$POSTGRES_USER" "$1"' sh "$copy"
in_postgres sh -c 'pg_restore --username "$POSTGRES_USER" --exit-on-error --dbname "$1"' sh "$copy" < "$file"

# The number of rows and the hash of the content of every table.
counts() {
  local tables
  tables="$(query "$1" <<'SQL'
SELECT string_agg(format('SELECT %L, count(*), md5(coalesce(string_agg(x::text, ''|'' ORDER BY x::text), '''')) FROM %I.%I x',
                         schemaname || '.' || tablename, schemaname, tablename), ' UNION ALL ')
FROM pg_tables WHERE schemaname NOT IN ('pg_catalog', 'information_schema');
SQL
)"
  query "$1" <<< "$tables ORDER BY 1;"
}
restored="$(counts "$copy")"
if diff <(counts "$name") <(echo "$restored"); then
  echo "The copy is equal to the database, $(wc -l <<< "$restored") tables"
else
  echo "The copy differs. A stack in use changes during the check, so stop the applications first." >&2
  exit 1
fi
