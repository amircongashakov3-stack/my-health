"""Offline import of medicine product data from a JSON file (format: see
``base.py``). For a real, non-DEMO source created by an administrator. No
network access: the file is prepared and checked by people first."""

import json
from pathlib import Path

from .base import ImportRefused, run_import

MAX_FILE_BYTES = 50 * 1024 * 1024


def read(path):
    file = Path(path)
    if not file.is_file():
        raise ImportRefused(f'File not found: {path}')
    if file.stat().st_size > MAX_FILE_BYTES:
        raise ImportRefused('The file is too large (limit 50 MB).')
    try:
        return json.loads(file.read_text(encoding='utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ImportRefused(f'The file is not valid UTF-8 JSON ({type(exc).__name__}).')


def import_file(source, path, dry_run=False):
    return run_import(source, read(path), adapter='file_import', dry_run=dry_run)
