#!/bin/sh
# Move MY HEALTH data from SQLite to an EMPTY PostgreSQL database and prove nothing changed.
#
#   SQLITE=/path/to/db.sqlite3 deploy/scripts/sqlite_to_postgres.sh
#
# Requires: DB_ENGINE=postgresql + DB_NAME/DB_USER/DB_PASSWORD(_FILE)/DB_HOST/DB_PORT in the environment
# (the TARGET), the application stopped (no writes), and run from backend/.
# The SQLite file is only READ (a private copy is used); it is never modified or deleted.
set -eu
: "${SQLITE:?set SQLITE to the SQLite database file}"
: "${DB_ENGINE:?set DB_ENGINE=postgresql and the DB_* variables of the target}"
[ "$DB_ENGINE" = "postgresql" ] || { echo "DB_ENGINE must be postgresql" >&2; exit 1; }
PY=${PYTHON:-python}
WORK=$(mktemp -d "${TMPDIR:-/tmp}/myhealth-transfer.XXXXXX"); chmod 700 "$WORK"
trap 'rm -rf "$WORK"' EXIT
umask 077

echo "1/7 pre-migration backup of the SQLite file (integrity-checked copy)"
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
KEEP=${BACKUP_TO:-../backups}; mkdir -p "$KEEP"
"$PY" - "$SQLITE" "$KEEP/db-before-postgres-$STAMP.sqlite3" "$WORK/source.sqlite3" <<'PY'
import sqlite3, sys
src = sqlite3.connect(f'file:{sys.argv[1]}?mode=ro', uri=True)
for target in sys.argv[2:]:
    dst = sqlite3.connect(target)
    with dst:
        src.backup(dst)
    assert dst.execute('PRAGMA integrity_check').fetchone()[0] == 'ok', 'integrity check failed'
    dst.close()
PY

echo "2/7 target must be empty"
"$PY" manage.py shell --no-imports -c "from django.db import connection; t=connection.introspection.table_names(); import sys; sys.exit('target database is not empty' if t else 0)"

echo "3/7 create the schema on PostgreSQL"
"$PY" manage.py migrate --noinput

echo "4/7 export from the SQLite copy (primary keys kept; content types/permissions by natural key)"
# XML, not JSON: Django's JSON serializer rounds timestamps to milliseconds.
DB_ENGINE=sqlite DB_NAME="$WORK/source.sqlite3" "$PY" manage.py dumpdata --all \
  --natural-foreign --exclude contenttypes --exclude auth.permission --exclude sessions \
  --exclude platform_admin.capability \
  --format xml --output "$WORK/data.xml"

echo "5/7 import into PostgreSQL (one transaction; foreign keys checked at commit)"
"$PY" manage.py loaddata "$WORK/data.xml"

echo "6/7 reset id sequences so new rows do not collide with imported primary keys"
"$PY" manage.py shell --no-imports -c "
from django.apps import apps
from django.core.management.color import no_style
from django.db import connection, transaction
models = [m for m in apps.get_models(include_auto_created=True) if m._meta.managed and not m._meta.proxy]
with transaction.atomic(), connection.cursor() as c:
    for sql in connection.ops.sequence_reset_sql(no_style(), models):
        c.execute(sql)
    # prove it: every sequence must now be past the highest imported primary key
    for m in models:
        pk = m._meta.pk
        if pk.get_internal_type() in ('AutoField', 'BigAutoField', 'SmallAutoField'):
            c.execute('SELECT last_value FROM ' + connection.ops.quote_name(
                connection.introspection.get_sequences(c, m._meta.db_table)[0]['name']))
            last = c.fetchone()[0]
            top = m.objects.order_by('-pk').values_list('pk', flat=True).first() or 0
            assert last >= top, f'sequence behind on {m._meta.db_table}'
print('sequences reset and checked:', len(models), 'tables')
"
echo "7/7 verify: record counts and checksums of every value in every table"
"$PY" manage.py backup_verify_db --source "$WORK/source.sqlite3"
echo "Transfer verified. Keep $KEEP/db-before-postgres-$STAMP.sqlite3 until the new system is accepted."
