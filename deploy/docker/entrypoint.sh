#!/bin/sh
# Container roles: web | scheduler | backup | migrate | manage <args>
set -eu
cd /app

wait_for_db() {
  i=0
  until python manage.py health_report --only database >/dev/null 2>&1; do
    i=$((i+1)); [ "$i" -ge 30 ] && { echo "database not reachable" >&2; exit 1; }
    sleep 2
  done
}

case "${1:-web}" in
  web)
    wait_for_db
    if [ "${MIGRATE_ON_START:-false}" = "true" ]; then python manage.py migrate --noinput; fi
    python manage.py check --deploy --fail-level ERROR
    python manage.py collectstatic --noinput -v 0      # into the shared static volume (read-only for Nginx)
    exec gunicorn config.wsgi:application -c /etc/myhealth/gunicorn.conf.py ;;
  scheduler)
    wait_for_db
    exec python manage.py run_notifications --loop --interval "${SCHEDULER_INTERVAL_SECONDS:-60}" ;;
  backup)
    # Daily encrypted backup. Old backups are never deleted automatically (see backup_prune).
    wait_for_db
    while true; do
      python manage.py backup_create || echo "backup failed (see health_report)" >&2
      sleep "${BACKUP_INTERVAL_SECONDS:-86400}"
    done ;;
  migrate)
    wait_for_db
    exec python manage.py migrate --noinput ;;
  manage)
    shift; exec python manage.py "$@" ;;
  *)
    exec "$@" ;;
esac
