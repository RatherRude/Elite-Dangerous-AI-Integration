"""Free-only STT discovery, cached latency ranking, and ordered failover."""
from decimal import Decimal, InvalidOperation
import base64
import json
import math
from pathlib import Path
import threading
import time
from typing import Callable
from urllib.parse import quote
from urllib.request import urlopen

import httpx
from openai import APIError, APIStatusError
from openai.types.audio import Transcription

from lib.Models import LLMError

METRICS_INTERVAL = 5 * 60
METRICS_RETRY = 60
REQUEST_BUDGET = 20


def is_free_model(model: dict) -> bool:
    pricing = model.get('pricing', {})
    try:
        return {'prompt', 'completion'} <= pricing.keys() and all(
            Decimal(str(value)).is_finite() and Decimal(str(value)) == 0 for value in pricing.values()
        )
    except (AttributeError, InvalidOperation, ValueError):
        return False


def latency_value(value):
    if isinstance(value, dict):
        value = value.get('p50')
    if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0:
        return float(value)
    return None


class FreeSTTSelector:
    def __init__(self, catalog, path: Path, changed: Callable[[], None]):
        self.catalog, self.path, self.changed = catalog, path, changed
        self.lock = threading.RLock()
        self.metrics: dict[str, dict] = {}
        self.failures: dict[str, float] = {}
        self.active = False
        self.refreshing = False
        self.timer = None
        self.ids: tuple[str, ...] = ()
        self.next_at = 0.0
        self.updated_at = 0.0
        try:
            saved = json.loads(path.read_text(encoding='utf-8'))
            timestamp = saved['updated_at']
            if not isinstance(timestamp, (int, float)) or not math.isfinite(timestamp) or not 0 < timestamp <= time.time():
                raise ValueError('Invalid timestamp')
            if saved.get('version') != 1 or not isinstance(saved['metrics'], dict):
                raise ValueError('Invalid metrics cache')
            for key, value in saved['metrics'].items():
                if not isinstance(key, str) or not isinstance(value, dict):
                    continue
                metric = {'latency': latency_value(value.get('latency')),
                          'observed_latency': latency_value(value.get('observed_latency')),
                          'available': value.get('available') if isinstance(value.get('available'), bool) else None}
                for field in ('observed_at', 'remote_updated_at'):
                    stamp = value.get(field, 0)
                    metric[field] = stamp if isinstance(stamp, (int, float)) and math.isfinite(stamp) and 0 <= stamp <= time.time() else 0
                self.metrics[key] = metric
            self.updated_at = timestamp
            self.next_at = timestamp + METRICS_INTERVAL
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def candidates(self):
        models = self.catalog.snapshot()[0]
        return {model['id']: model for model in models
                if 'transcription' in model['architecture']['output_modalities'] and is_free_model(model)}

    def ranked(self):
        ids = sorted(self.candidates())
        with self.lock:
            now = time.time()
            def rank(model):
                metric = self.metrics.get(model, {})
                latency = self._latency(metric, now)
                # Failed/unavailable models remain last-resort fallbacks. Unknown
                # latency is never represented as zero or advertised as fastest.
                unavailable = metric.get('available') is False and now - metric.get('remote_updated_at', 0) <= METRICS_INTERVAL
                return (self.failures.get(model, 0) > now or unavailable,
                        latency is None, latency if latency is not None else 0, model)
            return sorted(ids, key=rank)

    @staticmethod
    def _latency(metric, now):
        if now - metric.get('observed_at', 0) <= METRICS_INTERVAL:
            observed = latency_value(metric.get('observed_latency'))
            if observed is not None:
                return observed
        if now - metric.get('remote_updated_at', 0) <= METRICS_INTERVAL:
            return latency_value(metric.get('latency'))
        return None

    def set_active(self, active):
        with self.lock:
            if self.active == active:
                return
            self.active = active
            self._schedule()

    def request_refresh(self):
        with self.lock:
            self.next_at = 0
            self._schedule()

    def catalog_changed(self):
        ids = tuple(sorted(self.candidates()))
        with self.lock:
            if ids != self.ids:
                self.ids = ids
                # Existing persisted measurements can be reused after restart.
                if any(model not in self.metrics for model in ids):
                    self.next_at = 0
                self._schedule()

    def _schedule(self):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if self.active and not self.refreshing:
            self.timer = threading.Timer(max(0, self.next_at - time.time()), self._refresh)
            self.timer.daemon = True
            self.timer.start()

    def _refresh(self):
        with self.lock:
            if not self.active or self.refreshing:
                return
            self.refreshing = True
            requested = self.ids
        any_success = False
        for model in requested:
            with self.lock:
                if not self.active:
                    break
            try:
                url = 'https://openrouter.ai/api/v1/models/' + quote(model, safe='/:') + '/endpoints'
                with urlopen(url, timeout=5) as response:
                    endpoints = json.load(response)['data']['endpoints']
                if not isinstance(endpoints, list):
                    raise ValueError('Invalid endpoints')
                usable = [endpoint for endpoint in endpoints if endpoint.get('uptime_last_5m') != 0
                          and endpoint.get('status', 0) == 0]
                latencies = [value for endpoint in usable
                             if (value := latency_value(endpoint.get('latency_last_30m'))) is not None]
                with self.lock:
                    self.metrics.setdefault(model, {}).update(
                        latency=min(latencies) if latencies else None,
                        available=bool(usable) if endpoints else False,
                        remote_updated_at=time.time(),
                    )
                any_success = True
            except (OSError, ValueError, KeyError, TypeError):
                # Retain previous measurements when metrics are unavailable.
                continue
        with self.lock:
            if any_success:
                self.updated_at = time.time()
            self.next_at = time.time() + (METRICS_INTERVAL if any_success else METRICS_RETRY)
            if self.ids != requested:
                self.next_at = 0
            self.refreshing = False
            self._save()
            self._schedule()
        self.changed()

    def _save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.path.with_suffix('.tmp')
            temporary.write_text(json.dumps({'version': 1, 'updated_at': self.updated_at, 'metrics': self.metrics},
                                             allow_nan=False), encoding='utf-8')
            temporary.replace(self.path)
        except (OSError, ValueError):
            pass

    def record(self, model: str, duration: float, success: bool):
        with self.lock:
            if success:
                metric = self.metrics.setdefault(model, {})
                previous = latency_value(metric.get('observed_latency'))
                metric['observed_latency'] = duration if previous is None else 0.7 * previous + 0.3 * duration
                metric['available'] = True
                metric['observed_at'] = time.time()
                self.updated_at = time.time()
                self.failures.pop(model, None)
                self._save()
            else:
                self.failures[model] = time.time() + METRICS_RETRY

    def status(self):
        ids = self.ranked()
        with self.lock:
            measured = sum(self._latency(self.metrics.get(model, {}), time.time()) is not None for model in ids)
        if not ids:
            return 'Free STT: no verified free transcription models in the cached catalog.'
        return f'Free STT: {len(ids)} candidates, {measured} with latency measurements. Priority: ' + ', '.join(ids) + '.'


class FreeSTTTranscription:
    """Mixin: send native fallbacks and guarantee failover if STT ignores them."""
    selector: FreeSTTSelector
    native_fallbacks_supported = True

    def transcribe(self, audio):
        if not self.selector.catalog.snapshot()[0]:
            self.selector.catalog.refresh()
            self.selector.catalog.ready.wait(16)
        candidates = self.selector.ranked()
        if not candidates:
            raise LLMError('No verified free OpenRouter STT models are available. Refresh the model list or choose another preset.')
        deadline = time.monotonic() + REQUEST_BUDGET
        encoded = base64.b64encode(audio.get_wav_data(convert_rate=16000, convert_width=2)).decode('ascii')
        last_error = 'request failed'
        for index, model in enumerate(candidates):
            body = {'model': model, 'input_audio': {'data': encoded, 'format': 'wav'}}
            if self.language:
                body['language'] = self.language
            if self.prompt:
                body['prompt'] = self.prompt
            if self.native_fallbacks_supported and index + 1 < len(candidates):
                body['models'] = candidates[index + 1:]
            for attempt in range(2):
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise LLMError('Free OpenRouter STT fallback attempts exceeded the request time budget.')
                started = time.monotonic()
                try:
                    client = self.client.with_options(max_retries=0, timeout=httpx.Timeout(min(8, remaining), connect=min(5, remaining)))
                    result = client.post('audio/transcriptions', body=body, cast_to=Transcription)
                    if not isinstance(result.text, str):
                        raise ValueError('Invalid transcription response')
                    actual = getattr(result, 'model', None)
                    actual = actual if actual in candidates[index:] else model
                    for skipped in candidates[index:candidates.index(actual)]:
                        self.selector.record(skipped, 0, False)
                    self.model_name = actual
                    self.selector.record(actual, time.monotonic() - started, True)
                    return result.text
                except (APIError, ValueError, AttributeError) as exc:
                    if isinstance(exc, APIStatusError):
                        if exc.status_code in (401, 403):
                            raise LLMError('OpenRouter STT authentication or account access failed.', exc) from exc
                        # Older STT deployments may reject the chat-style fallback
                        # field. Retry without it, then use the same local order.
                        if exc.status_code in (400, 422) and 'models' in body and 'models' in str(exc).lower():
                            body.pop('models')
                            self.native_fallbacks_supported = False
                            continue
                        last_error = f'HTTP {exc.status_code}'
                    else:
                        last_error = type(exc).__name__
                    self.selector.record(model, time.monotonic() - started, False)
                    break
        raise LLMError(f'All verified free OpenRouter STT models failed ({last_error}).')
