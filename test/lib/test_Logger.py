import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.lib.Logger import ModelUsageStats, PromptUsageStats, log_llm_usage
from src.lib.Logger import AudioUsageStats, LatencyUsageStats, TextUsageStats, log_stt_usage, log_tts_usage
from src.lib.Logger import CacheUsageStats, log_action_cache_usage, log_embedding_usage
from src.lib.Logger import use_usage_recorder
from src.lib.Database import ConnectionProvider, ModelUsageStore
from src.lib.Models import OpenAIResponsesLLMModel, _get_reasoning_tokens, create_embedding_with_usage


@pytest.fixture
def usage_store(tmp_path: Path):
    provider = ConnectionProvider(tmp_path / "test_logger.db")
    store = ModelUsageStore(connection_provider=provider)
    try:
        with use_usage_recorder(store.insert):
            yield store
    finally:
        provider.close()


def test_recording_usage_twice_preserves_each_request_and_message(capsys, usage_store) -> None:
    log_llm_usage("generate", ModelUsageStats(input_tokens=2), PromptUsageStats(system_chars=3))
    log_llm_usage("generate", ModelUsageStats(input_tokens=5), PromptUsageStats(system_chars=7))

    messages = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    usage_messages = [message for message in messages if message.get("type") == "llm_usage"]
    assert [message["model_usage"]["input_tokens"] for message in usage_messages] == [2, 5]
    assert [message["prompt_usage"]["total_prompt_chars"] for message in usage_messages] == [3, 7]

    rows, total = usage_store.get_history(usage_kind="llm")
    assert total == 2
    assert [row["payload"] for row in reversed(rows)] == usage_messages


def test_usage_message_is_sent_when_persistence_fails(capsys, usage_store) -> None:
    def failing_recorder(**_):
        raise RuntimeError("usage store unavailable")

    with use_usage_recorder(failing_recorder):
        log_llm_usage("generate", ModelUsageStats(input_tokens=2), PromptUsageStats(system_chars=3))

    messages = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.strip()]
    usage_messages = [message for message in messages if message.get("type") == "llm_usage"]
    assert len(usage_messages) == 1
    assert usage_messages[0]["model_usage"]["input_tokens"] == 2
    assert usage_store.get_history(usage_kind="llm") == ([], 0)


def test_log_llm_usage_includes_provider_model_and_reasoning_tokens(
    capsys, usage_store
) -> None:
    usage = ModelUsageStats(
        input_tokens=120,
        output_tokens=45,
        total_tokens=165,
        cached_tokens=10,
        reasoning_tokens=7,
        provider="openai",
        model_name="gpt-5",
        response_ms=842,
        output_chars=17,
        retry_attempts=2,
    )

    log_llm_usage("assistant", usage, PromptUsageStats(system_chars=20))

    output_lines = [
        line for line in capsys.readouterr().out.splitlines() if line.strip()
    ]
    message = next(
        json.loads(line)
        for line in reversed(output_lines)
        if json.loads(line).get("type") == "llm_usage"
    )
    assert message["type"] == "llm_usage"
    assert message["provider"] == "openai"
    assert message["model_name"] == "gpt-5"
    assert message["schema_version"] == 2
    assert message["model_usage"]["reasoning_tokens"] == 7
    assert message["model_usage"]["provider"] == "openai"
    assert message["model_usage"]["model_name"] == "gpt-5"
    assert message["model_usage"]["retry_attempts"] == 2
    assert message["prompt_usage"]["total_prompt_chars"] == 20
    assert message["latency_usage"]["response_ms"] == 842
    assert message["text_usage"]["output_chars"] == 17

    rows, total = usage_store.get_history(usage_kind="llm")
    assert total == 1
    assert len(rows) == 1
    assert rows[0]["payload"]["context"] == "assistant"
    assert rows[0]["payload"]["provider"] == "openai"
    assert rows[0]["payload"]["model_usage"]["reasoning_tokens"] == 7
    assert rows[0]["payload"]["model_usage"]["retry_attempts"] == 2
    assert rows[0]["payload"]["prompt_usage"]["total_prompt_chars"] == 20
    assert rows[0]["payload"]["latency_usage"]["response_ms"] == 842
    assert rows[0]["payload"]["text_usage"]["output_chars"] == 17


@pytest.mark.parametrize("request_provider,request_model,expected_provider,expected_model", [
    ("response-endpoint", "served-model", "response-endpoint", "served-model"),
    (" response-endpoint ", " served-model ", "response-endpoint", "served-model"),
    (None, None, "action-router", "router-model"),
    (" ", "", "action-router", "router-model"),
    ("response-endpoint", None, "response-endpoint", "router-model"),
    (None, "served-model", "action-router", "served-model"),
])
def test_log_llm_usage_prefers_request_identity_with_wrapper_as_fallback(
    capsys, usage_store, request_provider, request_model, expected_provider, expected_model,
) -> None:
    wrapper = SimpleNamespace(provider_name="action-router", model_name="router-model")
    usage = ModelUsageStats(provider=request_provider, model_name=request_model)

    log_llm_usage("assistant", usage, PromptUsageStats(), llm_model=wrapper)

    message = next(
        payload for line in capsys.readouterr().out.splitlines() if line.strip()
        if (payload := json.loads(line)).get("type") == "llm_usage"
    )
    rows, total = usage_store.get_history(usage_kind="llm")
    assert total == 1
    for payload in (message, rows[0]["payload"]):
        assert payload["provider"] == expected_provider
        assert payload["model_name"] == expected_model
        assert payload["model_usage"]["provider"] == expected_provider
        assert payload["model_usage"]["model_name"] == expected_model
    assert wrapper.model_name == "router-model"


@pytest.mark.parametrize("usage_model", ["local-router", "endpoint-model", "plugin-defined-model"])
def test_log_llm_usage_attributes_to_plugin_without_replacing_usage_model(
    capsys, usage_store, usage_model,
) -> None:
    wrapper = SimpleNamespace(
        plugin_name="Action Router Plugin", provider_name="router", model_name="fixed-wrapper-model",
    )
    usage = ModelUsageStats(provider="delegated-endpoint", model_name=usage_model)

    log_llm_usage("assistant", usage, PromptUsageStats(), llm_model=wrapper)

    message = next(
        payload for line in capsys.readouterr().out.splitlines() if line.strip()
        if (payload := json.loads(line)).get("type") == "llm_usage"
    )
    rows, total = usage_store.get_history(usage_kind="llm")
    assert total == 1
    for payload in (message, rows[0]["payload"]):
        assert payload["provider"] == "Action Router Plugin"
        assert payload["model_name"] == usage_model
        assert payload["model_usage"]["provider"] == "Action Router Plugin"
        assert payload["model_usage"]["model_name"] == usage_model
    # Display attribution must not modify the plugin's returned usage or model.
    assert usage.provider == "delegated-endpoint"
    assert usage.model_name == usage_model
    assert wrapper.model_name == "fixed-wrapper-model"


def test_log_stt_and_tts_usage_persist_new_metric_groups(
    capsys, usage_store
) -> None:

    log_stt_usage(
        "speech",
        provider="openai",
        model_name="gpt-4o-mini-transcribe",
        latency_usage=LatencyUsageStats(response_ms=321),
        audio_usage=AudioUsageStats(input_audio_duration_ms=2500),
        text_usage=TextUsageStats(output_chars=42),
    )
    log_tts_usage(
        "assistant",
        provider="edge-tts",
        model_name="edge-tts",
        latency_usage=LatencyUsageStats(response_ms=555, time_to_first_byte_ms=120),
        audio_usage=AudioUsageStats(output_audio_duration_ms=4200),
        text_usage=TextUsageStats(input_chars=88),
    )

    output_lines = [
        json.loads(line)
        for line in capsys.readouterr().out.splitlines()
        if line.strip()
    ]
    usage_messages = [
        line for line in output_lines if line.get("type") in {"stt_usage", "tts_usage"}
    ]

    assert len(usage_messages) == 2
    assert usage_messages[0]["audio_usage"]["input_audio_duration_ms"] == 2500
    assert usage_messages[0]["text_usage"]["output_chars"] == 42
    assert usage_messages[1]["latency_usage"]["time_to_first_byte_ms"] == 120
    assert usage_messages[1]["audio_usage"]["output_audio_duration_ms"] == 4200
    assert usage_messages[1]["text_usage"]["input_chars"] == 88

    rows, total = usage_store.get_history(limit=10)
    assert total == 2
    assert rows[0]["usage_kind"] == "tts"
    assert rows[0]["payload"]["latency_usage"]["time_to_first_byte_ms"] == 120
    assert rows[1]["usage_kind"] == "stt"
    assert rows[1]["payload"]["audio_usage"]["input_audio_duration_ms"] == 2500


@pytest.mark.parametrize("usage_kind,logger,model_argument", [
    ("stt", log_stt_usage, "stt_model"),
    ("tts", log_tts_usage, "tts_model"),
    ("embedding", log_embedding_usage, "embedding_model"),
])
@pytest.mark.parametrize("plugin_name,request_provider,request_model,expected_provider,expected_model", [
    (" Owning Plugin ", "delegated-endpoint", "served-model", "Owning Plugin", "served-model"),
    ("Owning Plugin", None, None, "Owning Plugin", "wrapper-model"),
    ("Owning Plugin", " ", " ", "Owning Plugin", "wrapper-model"),
    (None, " endpoint ", " served-model ", "endpoint", "served-model"),
    (" ", "endpoint", "served-model", "endpoint", "served-model"),
    (None, None, None, "wrapper-provider", "wrapper-model"),
    (None, " ", "", "wrapper-provider", "wrapper-model"),
    (None, "endpoint", None, "endpoint", "wrapper-model"),
    (None, None, "served-model", "wrapper-provider", "served-model"),
])
def test_non_llm_usage_resolves_plugin_and_request_identity(
    capsys, usage_store, usage_kind, logger, model_argument,
    plugin_name, request_provider, request_model, expected_provider, expected_model,
) -> None:
    model = SimpleNamespace(
        plugin_name=plugin_name, provider_name="wrapper-provider", model_name="wrapper-model",
    )
    original_model = vars(model).copy()
    latency = LatencyUsageStats(response_ms=123)
    text = TextUsageStats(input_chars=42)

    logger(
        "test",
        provider=request_provider,
        model_name=request_model,
        latency_usage=latency,
        text_usage=text,
        **{model_argument: model},
    )

    message = next(
        payload for line in capsys.readouterr().out.splitlines() if line.strip()
        if (payload := json.loads(line)).get("type") == f"{usage_kind}_usage"
    )
    rows, total = usage_store.get_history(usage_kind=usage_kind)
    assert total == 1
    for payload in (message, rows[0]["payload"]):
        assert payload["provider"] == expected_provider
        assert payload["model_name"] == expected_model
        assert payload["schema_version"] == 2
        assert payload["latency_usage"]["response_ms"] == 123
        assert payload["text_usage"]["input_chars"] == 42
    assert vars(model) == original_model
    assert latency == LatencyUsageStats(response_ms=123)
    assert text == TextUsageStats(input_chars=42)


@pytest.mark.parametrize("usage_kind,logger", [
    ("stt", log_stt_usage), ("tts", log_tts_usage), ("embedding", log_embedding_usage),
])
def test_non_llm_usage_handles_missing_identity(capsys, usage_store, usage_kind, logger) -> None:
    logger("test")

    rows, total = usage_store.get_history(usage_kind=usage_kind)
    assert total == 1
    assert rows[0]["payload"]["provider"] is None
    assert rows[0]["payload"]["model_name"] is None


def test_embedding_request_persists_plugin_and_served_model(capsys, usage_store) -> None:
    embedding = [0.1, 0.2]
    model = SimpleNamespace(
        plugin_name="Embedding Plugin", provider_name="endpoint", model_name="router-model",
        create_embedding=MagicMock(return_value=("served-model", embedding)),
    )

    assert create_embedding_with_usage(model, "hello", context="memory_search") == ("served-model", embedding)

    rows, total = usage_store.get_history(usage_kind="embedding")
    assert total == 1
    payload = rows[0]["payload"]
    assert payload["provider"] == "Embedding Plugin"
    assert payload["model_name"] == "served-model"
    assert payload["context"] == "memory_search"
    assert payload["text_usage"]["input_chars"] == 5
    assert payload["latency_usage"]["response_ms"] >= 0
    assert model.model_name == "router-model"


def test_log_action_cache_usage_persists_saved_llm_calls(
    capsys, usage_store
) -> None:

    log_action_cache_usage(
        "assistant",
        provider="openai",
        model_name="gpt-5",
        cache_usage=CacheUsageStats(llm_calls_saved=1),
    )

    output_lines = [
        json.loads(line)
        for line in capsys.readouterr().out.splitlines()
        if line.strip()
    ]
    message = next(
        line for line in reversed(output_lines) if line.get("type") == "action_cache_usage"
    )

    assert message["context"] == "assistant"
    assert message["cache_usage"]["llm_calls_saved"] == 1

    rows, total = usage_store.get_history(usage_kind="llm")
    assert total == 1
    assert rows[0]["payload"]["type"] == "action_cache_usage"
    assert rows[0]["payload"]["cache_usage"]["llm_calls_saved"] == 1


def test_openai_responses_model_usage_captures_reasoning_tokens(
    monkeypatch, usage_store
) -> None:
    response = SimpleNamespace(
        usage=SimpleNamespace(
            input_tokens=10,
            output_tokens=6,
            total_tokens=16,
            input_tokens_details=SimpleNamespace(cached_tokens=2),
            output_tokens_details=SimpleNamespace(reasoning_tokens=4),
        ),
        output_text="ok",
        output=[],
        error=None,
    )
    raw_response = SimpleNamespace(
        parse=MagicMock(return_value=response),
        retries_taken=2,
    )
    client = SimpleNamespace(
        responses=SimpleNamespace(
            with_raw_response=SimpleNamespace(
                create=MagicMock(return_value=raw_response),
            ),
        ),
        models=SimpleNamespace(list=MagicMock(return_value=[])),
    )

    monkeypatch.setattr("src.lib.Models.OpenAI", lambda **kwargs: client)

    model = OpenAIResponsesLLMModel(
        base_url="https://api.openai.com/v1",
        api_key="test-key",
        model_name="gpt-5",
        temperature=1.0,
        provider_name="openai",
    )

    text, tool_calls, usage = model.generate(
        [
            {"role": "user", "content": "Hello"},
        ]
    )

    assert text == "ok"
    assert tool_calls is None
    assert usage.input_tokens == 10
    assert usage.output_tokens == 6
    assert usage.total_tokens == 16
    assert usage.cached_tokens == 2
    assert usage.reasoning_tokens == 4
    assert usage.provider == "openai"
    assert usage.model_name == "gpt-5"
    assert usage.response_ms is not None
    assert usage.output_chars == 2
    assert usage.retry_attempts == 2


def test_get_reasoning_tokens_falls_back_to_usage_totals() -> None:
    usage = SimpleNamespace(
        prompt_tokens=100,
        completion_tokens=40,
        total_tokens=155,
        completion_tokens_details=None,
        output_tokens_details=None,
    )

    assert _get_reasoning_tokens(usage) == 15


def test_get_reasoning_tokens_falls_back_to_response_usage_totals() -> None:
    usage = SimpleNamespace(
        input_tokens=1276,
        output_tokens=55,
        total_tokens=1437,
        completion_tokens_details=None,
        output_tokens_details=None,
    )

    assert _get_reasoning_tokens(usage) == 106


def test_usage_worker_binding_survives_thread_handoff(tmp_path):
    from threading import Thread
    from src.lib.DatabaseWorker import DatabaseWorker
    from src.lib.Logger import bind_usage_recorder

    worker = DatabaseWorker(str(tmp_path / "session.db"))
    try:
        store = worker.store(ModelUsageStore)
        with use_usage_recorder(store.insert):
            target = bind_usage_recorder(log_llm_usage)
        thread = Thread(target=target, args=("generate", ModelUsageStats(input_tokens=2), PromptUsageStats()))
        thread.start()
        thread.join()
        assert store.get_history(usage_kind="llm")[1] == 1
    finally:
        worker.close()


def test_default_recorder_recreates_rolled_back_schema(tmp_path, monkeypatch):
    from src.lib import Database
    from src.lib.Logger import _default_usage_recorder

    provider = ConnectionProvider(tmp_path / "rollback.db")
    monkeypatch.setattr(Database, "ModelUsageStore", lambda: ModelUsageStore(connection_provider=provider))
    try:
        with pytest.raises(ValueError):
            with provider.transaction():
                _default_usage_recorder()
                raise ValueError("rollback")
        _default_usage_recorder()(timestamp="2026-01-01", usage_kind="llm", payload={})
        assert ModelUsageStore(connection_provider=provider).get_history()[1] == 1
    finally:
        provider.close()
