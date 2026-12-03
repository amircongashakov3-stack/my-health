"""Gunicorn settings for MY HEALTH (all overridable by environment variables).

Capacity is NOT benchmarked: start with the defaults and size workers after a load test.
"""

import multiprocessing
import os

bind = os.environ.get('GUNICORN_BIND', '0.0.0.0:8000')
workers = int(os.environ.get('GUNICORN_WORKERS', min(4, multiprocessing.cpu_count() * 2 + 1)))
threads = int(os.environ.get('GUNICORN_THREADS', '2'))
worker_class = 'gthread'
timeout = int(os.environ.get('GUNICORN_TIMEOUT', '60'))                 # OCR/PDF requests can take a while
graceful_timeout = int(os.environ.get('GUNICORN_GRACEFUL_TIMEOUT', '30'))
keepalive = int(os.environ.get('GUNICORN_KEEPALIVE', '5'))
max_requests = int(os.environ.get('GUNICORN_MAX_REQUESTS', '1000'))       # recycle workers (memory growth)
max_requests_jitter = int(os.environ.get('GUNICORN_MAX_REQUESTS_JITTER', '100'))
limit_request_line = 4094
limit_request_fields = 100
limit_request_field_size = 8190
worker_tmp_dir = os.environ.get('GUNICORN_WORKER_TMP_DIR', '/dev/shm' if os.path.isdir('/dev/shm') else None)
forwarded_allow_ips = os.environ.get('GUNICORN_FORWARDED_ALLOW_IPS', '127.0.0.1')

# Logs go to stdout/stderr (rotated by the container runtime / journald).
# Access log: path only — no query string (search terms), no cookies, no request bodies.
accesslog = '-' if os.environ.get('GUNICORN_ACCESS_LOG', 'true').lower() == 'true' else None
access_log_format = '%(t)s %(m)s %(U)s %(s)s %(B)s %(M)sms'
errorlog = '-'
loglevel = os.environ.get('GUNICORN_LOG_LEVEL', 'info')
capture_output = False
proc_name = 'myhealth'
