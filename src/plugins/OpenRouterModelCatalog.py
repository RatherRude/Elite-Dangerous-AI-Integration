"""Persistent public catalog with lazy, background refreshes."""
from copy import deepcopy
import json
import math
from pathlib import Path
import threading
import time
from typing import Callable
from urllib.request import urlopen

REFRESH_SECONDS = 6 * 60 * 60
RETRY_SECONDS = 15 * 60
CATALOG_URL = 'https://openrouter.ai/api/v1/models?output_modalities=text,speech,transcription,embeddings'


def validate_models(models):
    if not isinstance(models, list) or not models:
        raise ValueError('Empty or invalid model catalog')
    for model in models:
        if (not isinstance(model, dict) or not isinstance(model.get('id'), str)
                or not model['id'] or not isinstance(model.get('architecture'), dict)
                or not isinstance(model['architecture'].get('output_modalities'), list)
                or not isinstance(model['architecture'].get('input_modalities'), list)
                or not isinstance(model.get('pricing', {}), dict)):
            raise ValueError('Invalid model entry')
    return models


class OpenRouterModelCatalog:
    def __init__(self, path: Path, changed: Callable[[], None]):
        self.path = path
        self.changed = changed
        self.lock = threading.RLock()
        self.ready = threading.Event()
        self.models: list[dict] = []
        self.updated_at = 0.0
        self.retry_at = 0.0
        self.error = ''
        self.active = False
        self.refreshing = False
        self.timer: threading.Timer | None = None
        try:
            cache = json.loads(path.read_text(encoding='utf-8'))
            timestamp = float(cache['updated_at'])
            if cache.get('version') != 1 or not math.isfinite(timestamp) or not 0 < timestamp <= time.time():
                raise ValueError('Invalid cache timestamp or version')
            self.models = validate_models(cache['models'])
            self.updated_at = timestamp
            self.ready.set()
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError):
            self.error = 'Saved catalog could not be loaded.'

    def snapshot(self):
        with self.lock:
            return deepcopy(self.models), self.updated_at, self.refreshing, self.error, self.active, self._due()

    def _due(self):
        return max(self.updated_at + REFRESH_SECONDS, self.retry_at)

    def set_active(self, active: bool):
        with self.lock:
            if self.active == active:
                return
            self.active = active
            self._schedule()
        self.changed()

    def _schedule(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if self.active and not self.refreshing:
            self.timer = threading.Timer(max(0, self._due() - time.time()), self._automatic_refresh)
            self.timer.daemon = True
            self.timer.start()

    def _automatic_refresh(self):
        self.refresh(automatic=True)

    def refresh(self, *, automatic=False):
        """Explicit refresh works even if no OpenRouter provider is selected."""
        with self.lock:
            if self.refreshing or (automatic and not self.active):
                return
            self.refreshing = True
            if not self.models:
                self.ready.clear()
            if self.timer:
                self.timer.cancel()
                self.timer = None
        self.changed()
        threading.Thread(target=self._refresh, name='OpenRouter catalog', daemon=True).start()

    def _refresh(self):
        try:
            # Public endpoint: no API key or user settings are sent.
            with urlopen(CATALOG_URL, timeout=15) as response:
                models = validate_models(json.load(response)['data'])
            timestamp = time.time()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix('.tmp')
            try:
                temporary.write_text(json.dumps({'version': 1, 'updated_at': timestamp, 'models': models}), encoding='utf-8')
                temporary.replace(self.path)
            finally:
                temporary.unlink(missing_ok=True)
            with self.lock:
                self.models = models
                self.updated_at = timestamp
                self.retry_at = 0
                self.error = ''
        except Exception as exc:
            with self.lock:
                self.error = f'Refresh failed ({type(exc).__name__}). Keeping the previous model list.'
                self.retry_at = time.time() + RETRY_SECONDS
        finally:
            with self.lock:
                self.refreshing = False
                self.ready.set()
                self._schedule()
            self.changed()
