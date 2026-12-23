import threading
from copy import deepcopy
from typing import cast

from .CharacterManager import CharacterManager, PlaybackSettings, ResolvedCharacter
from .Config import Config
from .Logger import log, show_chat_message
from .Models import TTSModel
from .PluginManager import PluginManager
from .TTS import TTS
from .UI import emit_message


def parse_plugin_provider(provider: str) -> tuple[str, str] | None:
    parts = provider.split(':', 2)
    if len(parts) != 3 or parts[0] != 'plugin':
        return None
    return parts[1], parts[2]


def create_tts(config: Config, plugins: PluginManager, playback: PlaybackSettings,
               preview_cancel: threading.Event | None = None) -> TTS:
    provider = parse_plugin_provider(config['tts_provider'])
    model = cast(TTSModel | None, plugins.create_plugin_model(*provider, 'tts')) if provider else None
    if model is None:
        if preview_cancel is not None:
            raise RuntimeError('TTS provider unavailable')
        if config['tts_provider'] != 'none':
            show_chat_message('warning', 'Failed to create TTS model from plugin provider. TTS disabled.')
    elif hasattr(model, 'speed'):
        model.speed = playback.speed
    return TTS(
        tts_model=model, voice=playback.voice, voice_settings=playback.voice_settings,
        speed=playback.speed, postprocessing_config=playback.postprocessing_layers[0],
        output_device=config['output_device_name'],
        output_volume_multiplier=float(config.get('output_volume_multiplier', 1.0)),
        preview_cancel=preview_cancel,
    )


class TTSPreview:
    """One active pre-start preview. Never wait for a provider on the command loop."""

    def __init__(self, plugins: PluginManager):
        self.plugins = plugins
        self._active: tuple[str, threading.Event] | None = None
        self._lock = threading.Lock()

    def stop(self, request_id: str | None = None) -> None:
        with self._lock:
            if self._active and (request_id is None or request_id == self._active[0]):
                self._active[1].set()
                self._active = None

    def start(self, config: Config, data: dict) -> None:
        request_id = data.get('request_id')
        text = data.get('text')
        profile = data.get('character')
        if not isinstance(request_id, str):
            return
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 300 or not isinstance(profile, dict):
            emit_message('tts_preview_status', request_id=request_id, status='error', message='Invalid preview input.')
            return
        self.stop()
        cancel = threading.Event()
        with self._lock:
            self._active = request_id, cancel

        def finish(error: str = '') -> None:
            with self._lock:
                if cancel.is_set():
                    return
                cancel.set()
                self._active = None
            emit_message('tts_preview_status', request_id=request_id,
                         status='error' if error else 'done', message=error)

        snapshot = deepcopy(config)

        def run() -> None:
            timer = threading.Timer(60, finish, args=('Voice preview timed out.',))
            timer.start()
            try:
                playback = CharacterManager(snapshot, self.plugins).playback(ResolvedCharacter(None, profile))
                engine = create_tts(snapshot, self.plugins, playback, cancel)
                engine.play_preview(text.strip())
            except Exception as exc:
                log('error', 'Voice preview failed', exc)
                finish('Voice preview failed. Check the TTS provider, voice and output device.')
            else:
                finish()
            finally:
                timer.cancel()

        threading.Thread(target=run, daemon=True, name='TTS preview').start()
