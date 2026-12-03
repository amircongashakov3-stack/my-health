# MY HEALTH — production image (Django + Gunicorn). No secrets, databases or medical files inside.
# Build:  docker build -t myhealth:0.1.0 .
FROM python:3.13-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# tesseract: local OCR (eng/rus/tgk); postgresql-client: pg_dump for backups (Debian trixie = PostgreSQL 17,
# matching the postgres:17 database image); fonts-dejavu: Cyrillic + Tajik letters in PDF reports.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      tesseract-ocr tesseract-ocr-eng tesseract-ocr-rus tesseract-ocr-tgk \
      postgresql-client fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*

RUN groupadd --gid 10001 app \
 && useradd --uid 10001 --gid app --home-dir /app --shell /usr/sbin/nologin app

WORKDIR /app
COPY backend/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt && rm /tmp/requirements.txt

COPY --chown=root:root backend/ /app/
COPY --chown=root:root deploy/gunicorn.conf.py /etc/myhealth/gunicorn.conf.py
COPY --chown=root:root deploy/docker/entrypoint.sh /usr/local/bin/myhealth-entrypoint
RUN chmod 0755 /usr/local/bin/myhealth-entrypoint \
 && mkdir -p /data/static /data/media /data/private_media /data/backups /data/tmp \
 && chown -R app:app /data && chmod 0750 /data/private_media /data/backups && chmod 0700 /data/tmp

# Application code is owned by root and read-only for the app user.
USER app
EXPOSE 8000
ENTRYPOINT ["myhealth-entrypoint"]
CMD ["web"]
