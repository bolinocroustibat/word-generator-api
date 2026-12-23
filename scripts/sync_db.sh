#!/usr/bin/env bash
# Replace a database with a copy of the other one, between production and local.
# Run on the development machine: it uses ssh to reach the server and docker locally.
#
#   scripts/sync_db.sh pull <ssh-host> [--dry-run]   production -> local
#   scripts/sync_db.sh push <ssh-host> [--dry-run]   local -> production
#
# Both databases are in a container named word-generator-db. Before replacing a database,
# the script saves it in backups/. With --dry-run, it makes the dumps and shows the counts,
# but restores nothing and stops nothing.
set -euo pipefail

CONTAINER="word-generator-db"
PROD_SERVICES=(word-generator-api word-generator-cron)
BACKUP_DIR="$(cd "$(dirname "$0")/.." && pwd)/backups"
# Run inside the database container, with its own user and database names
DUMP='pg_dump -U "$POSTGRES_USER" -Fc "$POSTGRES_DB"'
RESTORE='pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner'
PSQL='psql -X -q -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
COUNT_SQL="SELECT l.code, COUNT(*) AS words,
  COUNT(*) FILTER (WHERE EXISTS (
    SELECT 1 FROM generated_definitions d WHERE d.generated_word_id = w.id
  )) AS with_definition
FROM generated_words w JOIN languages l ON l.id = w.language_id
GROUP BY l.code ORDER BY l.code;"

usage() {
    sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
    exit 1
}

[[ $# -ge 2 ]] || usage
DIRECTION="$1"
HOST="$2"
DRY_RUN=false
[[ "${3:-}" == "--dry-run" ]] && DRY_RUN=true
[[ "$DIRECTION" == "pull" || "$DIRECTION" == "push" ]] || usage

# Run a shell command in the local or production database container
local_db() { docker exec -i "$CONTAINER" sh -c "$1"; }
prod_db() { ssh "$HOST" "sudo -n docker exec -i $CONTAINER sh -c $(printf %q "$1")"; }

# Dump a database ("local" or "prod") to a file of backups/, and check the file
dump() {
    local side="$1" file
    file="$BACKUP_DIR/$(date +%Y%m%d-%H%M%S)-$side.dump"
    echo "Dumping the $side database to $file..." >&2
    # No stdin, so that ssh does not read the answers meant for the script
    "${side}_db" "$DUMP" < /dev/null > "$file"
    if [[ ! -s "$file" ]] || ! local_db "pg_restore -l" < "$file" > /dev/null; then
        echo "The $side dump $file is empty or invalid." >&2
        exit 1
    fi
    echo "$file"
}

counts() {
    echo "--- $1 database"
    "${1}_db" "$PSQL" <<< "$COUNT_SQL"
}

mkdir -p "$BACKUP_DIR"

if [[ "$DIRECTION" == "pull" ]]; then
    prod_dump="$(dump prod)"
    dump local > /dev/null
    counts prod
    counts local
    if $DRY_RUN; then
        echo "Dry run: the local database is unchanged."
        exit 0
    fi
    echo "Restoring the production dump in the local database..."
    local_db "$RESTORE" < "$prod_dump"
    counts local
    echo "The local database is now a copy of production."
    exit 0
fi

# push
prod_backup="$(dump prod)"
local_dump="$(dump local)"
counts local
counts prod
if $DRY_RUN; then
    echo "Dry run: production is unchanged."
    exit 0
fi
echo
echo "The production database will be replaced with the local one."
echo "Everything created in production since the last pull will be lost."
echo "Production is saved in $prod_backup."
read -r -p "Type 'prod' to confirm: " answer || answer=""
if [[ "$answer" != "prod" ]]; then
    echo "Cancelled."
    exit 1
fi

restart() {
    echo "Starting ${PROD_SERVICES[*]}..."
    ssh "$HOST" "sudo -n docker start ${PROD_SERVICES[*]}" > /dev/null
}
rollback_hint() {
    echo "Restore failed. To put back the production saved before the push:" >&2
    echo "  ssh $HOST \"sudo -n docker exec -i $CONTAINER sh -c $(printf %q "$RESTORE")\"" \
        "< $prod_backup" >&2
}

echo "Stopping ${PROD_SERVICES[*]}..."
ssh "$HOST" "sudo -n docker stop ${PROD_SERVICES[*]}" > /dev/null
trap restart EXIT
echo "Restoring the local dump in production..."
if ! prod_db "$RESTORE" < "$local_dump"; then
    rollback_hint
    exit 1
fi
counts prod
echo "Production is now a copy of the local database."
