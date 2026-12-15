import pytest
import pysqlite3 as sqlite3
from datetime import datetime
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from typing import cast

import sys

ROOT_DIR = Path(__file__).resolve().parents[2]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
from src.lib.Database import ConnectionProvider, EventStore, KeyValueStore, ModelUsageStore, QuestDatabase, VectorStore
from src.lib.Event import ConversationEvent, ToolProcessingEvent
from src.lib.SystemDatabase import SystemDatabase


def test_conversation_history_loads_without_obsolete_character_index(mock_connection, connection_provider):
    store = EventStore('test_events', [ConversationEvent], connection_provider=connection_provider)
    mock_connection.execute(
        'INSERT INTO test_events_v1 (class, data, processed_at) VALUES (?, ?, ?)',
        ('ConversationEvent', '{"kind":"assistant","content":"Hello","character_name":"Tower","plugin_guid":"tower","character_index":2}', 1),
    )
    line, = store.get_latest()
    assert (line.content, line.character_name, line.plugin_guid) == ('Hello', 'Tower', 'tower')
    store.insert_event(line, 2)
    data, = mock_connection.execute('SELECT data FROM test_events_v1 WHERE processed_at = 2').fetchone()
    assert '"character_index"' not in data

# Test event classes
@dataclass
class SampleEvent1:
    name: str
    value: int

@dataclass 
class SampleEvent2:
    message: str

# Fixtures
@pytest.fixture
def db_path(tmp_path: Path) -> str:
    return str(tmp_path / "test.db")

@pytest.fixture
def connection_provider(db_path: str) -> Generator[ConnectionProvider, None, None]:
    provider = ConnectionProvider(db_path)
    try:
        yield provider
    finally:
        provider.close()


@pytest.fixture
def mock_connection(connection_provider: ConnectionProvider) -> sqlite3.Connection:
    return connection_provider.get_connection()


@pytest.fixture
def event_store(connection_provider: ConnectionProvider) -> EventStore:
    return EventStore("test_events", [SampleEvent1, SampleEvent2], connection_provider=connection_provider)


@pytest.fixture
def kv_store(connection_provider: ConnectionProvider) -> KeyValueStore:
    return KeyValueStore("test_store", connection_provider=connection_provider)


@pytest.fixture
def vector_store(connection_provider: ConnectionProvider) -> VectorStore:
    return VectorStore("test_vectors", connection_provider=connection_provider)


@pytest.fixture
def model_usage_store(connection_provider: ConnectionProvider) -> ModelUsageStore:
    return ModelUsageStore("test_model_usage", connection_provider=connection_provider)


# EventStore Tests
def test_event_store_init(event_store: EventStore, mock_connection: sqlite3.Connection) -> None:
    """Test EventStore initialization creates table"""
    assert isinstance(event_store, EventStore)
    cursor = mock_connection.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='test_events_v1'")
    assert cursor.fetchone() is not None

def test_event_store_insert(event_store: EventStore) -> None:
    """Test inserting events"""
    # Clean start
    event_store.delete_all()
    
    event = SampleEvent1(name="test", value=42)
    processed_at = datetime.now().timestamp()
    
    event_store.insert_event(event, processed_at)
    
    events = event_store.get_latest(1)
    assert len(events) == 1
    assert isinstance(events[0], SampleEvent1)
    assert events[0].name == "test"
    assert events[0].value == 42

def test_unrelated_writes_do_not_commit_staged_events(
    event_store: EventStore, connection_provider: ConnectionProvider, db_path: str
) -> None:
    event_store.insert_event(SampleEvent1("staged", 42), 1.0, commit=False)
    quests = QuestDatabase(connection_provider=connection_provider)
    quests.set("quest", "start", True, version=None)
    usage = ModelUsageStore(connection_provider=connection_provider)
    usage.insert("2026-01-01", "llm", {"context": "test"})

    reader = sqlite3.connect(db_path)
    try:
        assert reader.execute("SELECT COUNT(*) FROM test_events_v1").fetchone() == (0,)
        assert reader.execute("SELECT stage_id FROM quests_v1").fetchone() == ("start",)
        assert reader.execute("SELECT COUNT(*) FROM model_usage_v1").fetchone() == (1,)

        event_store.rollback()
        event_store.commit()
        assert reader.execute("SELECT COUNT(*) FROM test_events_v1").fetchone() == (0,)

        event_store.insert_event(SampleEvent1("next", 43), 2.0, commit=False)
        event_store.commit()
        assert reader.execute("SELECT processed_at FROM test_events_v1").fetchall() == [(2.0,)]
    finally:
        reader.close()


def test_event_and_projection_checkpoint_share_one_atomic_transaction(
    event_store: EventStore, kv_store: KeyValueStore, connection_provider: ConnectionProvider, db_path: str
) -> None:
    kv_store.set("checkpoint", 0)
    event_store.insert_event(SampleEvent1("staged", 42), 1.0, commit=False)

    with pytest.raises(RuntimeError, match="checkpoint failed"):
        with connection_provider.transaction():
            event_store.commit()
            kv_store.set("checkpoint", 1)
            raise RuntimeError("checkpoint failed")

    reader = sqlite3.connect(db_path)
    try:
        assert reader.execute("SELECT COUNT(*) FROM test_events_v1").fetchone() == (0,)
        assert reader.execute("SELECT value FROM test_store_v1").fetchone() == ("0",)

        with connection_provider.transaction():
            event_store.insert_event(SampleEvent1("next", 43), 2.0)
            kv_store.set("checkpoint", 2)

        assert reader.execute("SELECT processed_at FROM test_events_v1").fetchall() == [(2.0,)]
        assert reader.execute("SELECT value FROM test_store_v1").fetchone() == ("2",)
    finally:
        reader.close()


def test_connection_provider_enforces_thread_affinity_and_closes_on_owner(db_path: str) -> None:
    provider = ConnectionProvider(db_path)
    with ThreadPoolExecutor(max_workers=1) as executor:
        conn = executor.submit(provider.get_connection).result()
        with pytest.raises(RuntimeError, match="owning thread"):
            provider.get_connection()
        with pytest.raises(RuntimeError, match="owning thread"):
            provider.close()

        executor.submit(provider.close).result()
        with pytest.raises(sqlite3.ProgrammingError, match="closed"):
            executor.submit(conn.execute, "SELECT 1").result()
        with pytest.raises(RuntimeError, match="closed"):
            executor.submit(provider.get_connection).result()


def test_cached_system_data_and_updates_run_on_owning_connection(
    db_path: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unexpected_network(*args, **kwargs):
        pytest.fail("A local cache operation attempted a network request")

    monkeypatch.setattr("aiohttp.ClientSession.request", unexpected_network)
    provider = ConnectionProvider(db_path)
    with ThreadPoolExecutor(max_workers=1) as storage:
        database = SystemDatabase(
            connection_provider=provider,
            run_database_operation=lambda operation: storage.submit(operation).result(),
        )
        try:
            assert database.get_cached_system_info("Sol") == {}
            with ThreadPoolExecutor(max_workers=2) as callers:
                first = callers.submit(database._with_system_info, "Sol", 42, lambda info: info.update(first=True))
                second = callers.submit(database._with_system_info, "Sol", 42, lambda info: info.update(second=True))
                first.result()
                second.result()

            assert database.get_cached_system_info("Sol") == {"first": True, "second": True}
        finally:
            storage.submit(provider.close).result()


def test_event_store_round_trips_tool_processing_event(connection_provider: ConnectionProvider) -> None:
    event_store = EventStore("test_events", [ToolProcessingEvent], connection_provider=connection_provider)
    event_store.delete_all()

    event = ToolProcessingEvent(
        tool_call_id="call_test",
        name="testAction",
        content={"status": "working"},
        text="Working",
    )
    event_store.insert_event(event, 123.0)

    events = event_store.get_latest(1)

    assert len(events) == 1
    assert isinstance(events[0], ToolProcessingEvent)
    assert events[0].kind == "tool_processing"
    assert events[0].tool_call_id == "call_test"
    assert events[0].name == "testAction"
    assert events[0].content == {"status": "working"}
    assert events[0].text == "Working"

def test_event_store_get_latest(event_store: EventStore) -> None:
    """Test retrieving latest events with limit"""
    # Clean start
    event_store.delete_all()
    
    for i in range(5):
        event = SampleEvent1(name=f"test_{i}", value=i)
        event_store.insert_event(event, float(i))
    
    events = event_store.get_latest(3)
    assert len(events) == 3
    assert isinstance(events[0], SampleEvent1)
    assert isinstance(events[2], SampleEvent1)
    assert events[0].value == 4  # Latest event first
    assert events[2].value == 2

def test_event_store_get_latest_skips_unknown_classes(event_store: EventStore, mock_connection: sqlite3.Connection) -> None:
    """Test stale persisted events from removed classes do not crash history loading."""
    event_store.delete_all()

    event_store.insert_event(SampleEvent1(name="known", value=1), 1.0)
    cursor = mock_connection.cursor()
    cursor.execute('''
        INSERT INTO test_events_v1 (class, data, processed_at, memorized_at, responded_at)
        VALUES (?, ?, ?, ?, ?)
    ''', ("RemovedEvent", '{"name": "stale"}', 2.0, None, None))
    mock_connection.commit()

    events = event_store.get_latest()

    assert len(events) == 1
    assert isinstance(events[0], SampleEvent1)
    assert events[0].name == "known"

def test_event_store_delete_all(event_store: EventStore) -> None:
    """Test deleting all events"""
    event = SampleEvent1(name="test", value=42)
    event_store.insert_event(event, 1.0)
    event_store.insert_event(event, 2.0, commit=False)
    
    event_store.delete_all()
    event_store.commit()
    events = event_store.get_latest()
    assert len(events) == 0

def test_event_store_delete_classes(event_store: EventStore) -> None:
    """Test deleting only selected event classes"""
    event_store.insert_event(SampleEvent1(name="keep", value=1), 1.0)
    event_store.insert_event(SampleEvent2(message="delete persisted"), 2.0)
    event_store.insert_event(SampleEvent2(message="delete staged"), 3.0, commit=False)

    event_store.delete_classes(["SampleEvent2"])
    event_store.commit()

    events = event_store.get_latest()
    assert len(events) == 1
    assert isinstance(events[0], SampleEvent1)
    assert events[0].name == "keep"

# KeyValueStore Tests
def test_kv_store_init(kv_store: KeyValueStore, mock_connection: sqlite3.Connection) -> None:
    """Test KeyValueStore initialization creates table"""
    assert isinstance(kv_store, KeyValueStore)
    cursor = mock_connection.cursor()
    cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='test_store_v1'")
    assert cursor.fetchone() is not None

def test_kv_store_init_method(kv_store: KeyValueStore) -> None:
    """Test init method with version check"""
    # Clean start
    kv_store.delete_all()
    
    value = {"data": "test"}
    
    # Initial set
    result = cast(dict[str, str], kv_store.init("key1", "10", value))
    assert result == value
    
    # Same version should return existing value
    new_value = {"data": "different"}
    assert kv_store.get_version("key1") == "10"
    result = cast(dict[str, str], kv_store.init("key1", "10", new_value))
    assert result == value
    
    # New version should update value
    result = cast(dict[str, str], kv_store.init("key1", "2.0", new_value))
    assert result == new_value

def test_kv_store_set_get(kv_store: KeyValueStore) -> None:
    """Test setting and getting values"""
    # Clean start
    kv_store.delete_all()
    
    kv_store.init("key1", "1.0", "test")
    kv_store.set("key1", "updated")
    
    assert kv_store.get("key1") == "updated"
    assert kv_store.get("nonexistent", "default") == "default"

def test_kv_store_get_all(kv_store: KeyValueStore) -> None:
    """Test getting all values"""
    # Clean start
    kv_store.delete_all()
    
    kv_store.init("key1", "1.0", "value1")
    kv_store.init("key2", "1.0", "value2")
    
    all_values = kv_store.get_all()
    assert len(all_values) == 2
    assert all_values["key1"] == "value1"
    assert all_values["key2"] == "value2"

def test_kv_store_delete(kv_store: KeyValueStore) -> None:
    """Test deleting specific key"""
    # Clean start
    kv_store.delete_all()
    
    kv_store.init("key1", "1.0", "value1")
    kv_store.delete("key1")
    
    assert kv_store.get("key1") is None

def test_kv_store_delete_all(kv_store: KeyValueStore) -> None:
    """Test deleting all keys"""
    # Clean start
    kv_store.delete_all()
    
    kv_store.init("key1", "1.0", "value1")
    kv_store.init("key2", "1.0", "value2")
    
    kv_store.delete_all()
    assert len(kv_store.get_all()) == 0


# VectorStore Tests
def test_sqlite_vec_table_lifecycle(mock_connection: sqlite3.Connection) -> None:
    mock_connection.execute('''
        CREATE VIRTUAL TABLE test_vector_lifecycle USING vec0(
            embedding FLOAT[2]
        )
    ''')
    mock_connection.execute('''
        INSERT INTO test_vector_lifecycle (rowid, embedding)
        VALUES (1, '[1.0, 0.0]')
    ''')

    result = mock_connection.execute('''
        SELECT rowid
        FROM test_vector_lifecycle
        WHERE embedding MATCH '[1.0, 0.0]' AND k = 1
    ''').fetchone()
    assert result == (1,)

    mock_connection.execute('DROP TABLE test_vector_lifecycle')


@pytest.mark.parametrize("model_name, embedding", [
    ("new-model", [0.1, 0.2, 0.3]),
    ("test-model", [0.1, 0.2]),
])
def test_vector_store_reinitializes_legacy_table(
    vector_store: VectorStore,
    mock_connection: sqlite3.Connection,
    model_name: str,
    embedding: list[float],
) -> None:
    vector_store.store("test-model", "old memory", [0.1, 0.2, 0.3], {})
    # Simulate a table created by sqlite-vec 0.1.3, before _info existed.
    mock_connection.execute(f'DROP TABLE {vector_store.vector_table}_info')
    mock_connection.commit()

    reopened_store = VectorStore(vector_store.store_name, connection_provider=vector_store.connection_provider)
    reopened_store.store(model_name, "new memory", embedding, {})

    entries = reopened_store.get_most_recent_entries()
    assert [entry["content"] for entry in entries] == ["new memory"]
    assert reopened_store.get_current_embedding_dim() == len(embedding)
    results = reopened_store.search("new memory", model_name, embedding, n=1)
    assert len(results) == 1
    assert results[0]["content"] == "new memory"


def test_vector_store_vector_and_keyword_search(vector_store: VectorStore, mock_connection: sqlite3.Connection) -> None:
    """Vector search ranks hybrid scores and returns typed payloads"""
    _ = mock_connection
    vector_store.delete_all()

    embedding_a = [0.1, 0.2, 0.3]
    embedding_b = [0.9, 0.8, 0.7]

    vector_store.store(
        model_name="test-model",
        content="apple banana smoothie",
        embedding=embedding_a,
        metadata={"tag": "fruit"},
    )
    vector_store.store(
        model_name="test-model",
        content="spicy chili pepper",
        embedding=embedding_b,
        metadata={"tag": "spice"},
    )

    results = vector_store.search(
        query="banana",
        model_name="test-model",
        query_embedding=embedding_a,
        n=2,
    )

    assert len(results) == 2
    first, second = results
    assert first["id"] != second["id"]
    assert first["score"] >= second["score"]
    assert first["metadata"]["tag"] == "fruit"
    assert first["vector_score"] is not None
    assert first["vector_score"] > 0
    assert first["keyword_score"] is not None
    assert first["keyword_score"] > 0
    # Second result should at least retain vector similarity, keyword may be missing
    assert second["vector_score"] is not None

def test_model_usage_store_time_window_history(model_usage_store: ModelUsageStore) -> None:
    model_usage_store.delete_all()

    model_usage_store.insert(
        timestamp="2026-03-20T09:00:00.000000Z",
        usage_kind="llm",
        payload={"context": "assistant", "model_usage": {"total_tokens": 11}},
    )
    model_usage_store.insert(
        timestamp="2026-03-20T10:00:00.000000Z",
        usage_kind="llm",
        payload={"context": "genui", "model_usage": {"total_tokens": 22}},
    )
    model_usage_store.insert(
        timestamp="2026-03-20T11:00:00.000000Z",
        usage_kind="tts",
        payload={"context": "speech", "model_usage": {"total_tokens": 33}},
    )

    rows, total = model_usage_store.get_history(
        usage_kind="llm",
        start_time="2026-03-20T09:30:00.000000Z",
        end_time="2026-03-20T10:30:00.000000Z",
        limit=10,
        offset=0,
    )

    assert total == 1
    assert len(rows) == 1
    assert rows[0]["usage_kind"] == "llm"
    assert rows[0]["timestamp"] == "2026-03-20T10:00:00.000000Z"
    assert rows[0]["payload"]["context"] == "genui"
    assert rows[0]["payload"]["model_usage"]["total_tokens"] == 22


def test_vector_store_transactional_schema_and_first_search(vector_store):
    provider = vector_store.connection_provider
    vector = [0.2, 0.3, 0.4]
    with pytest.raises(ValueError, match="rollback"):
        with provider.transaction():
            vector_store.store("model", "memory", vector, {})
            assert vector_store.search("memory", "model", vector)
            vector_store.delete("1")
            assert not vector_store.search("memory", "model", vector)
            raise ValueError("rollback")
    assert not vector_store.initialized
    with provider.transaction():
        vector_store.store("model", "memory", vector, {})
    assert vector_store.search("memory", "model", vector)
    reopened = VectorStore(vector_store.store_name, connection_provider=provider)
    assert reopened.search("memory", "model", vector)


def test_latest_events_break_timestamp_ties_by_insertion_order(event_store):
    for i in range(3):
        event_store.insert_event(SampleEvent1(str(i), i), 123.0)
    assert [event.name for event in event_store.get_latest(limit=2)] == ["2", "1"]


def test_vector_readiness_tracks_own_tables_across_rollback_and_unrelated_ddl(vector_store, monkeypatch):
    provider = vector_store.connection_provider
    conn = provider.get_connection()
    with pytest.raises(ValueError):
        with provider.transaction():
            vector_store.initialize("test", 2)
            version = conn.execute("PRAGMA schema_version").fetchone()[0]
            raise ValueError
    vector_store.delete_all()
    for i in range(version - conn.execute("PRAGMA schema_version").fetchone()[0]):
        conn.execute(f"CREATE TABLE unrelated_{i}(id INTEGER)")
    assert not vector_store.initialized
    vector_store.store("test", "entry", [0.2, 0.4], {})
    conn.execute("CREATE TABLE unrelated_more(id INTEGER)")
    monkeypatch.setattr(vector_store, "initialize", lambda *_: pytest.fail("unnecessary initialization"))
    assert vector_store.search("entry", "test", [0.2, 0.4])


def test_reopened_vector_store_deletes_keyword_rows(vector_store):
    vector_store.store("test", "entry", [0.2, 0.4], {})
    if not vector_store.keywords_enabled:
        pytest.skip("SQLite without FTS5")
    provider = vector_store.connection_provider
    reopened = VectorStore(vector_store.store_name, connection_provider=provider)
    reopened.delete("1")
    assert provider.get_connection().execute(f"SELECT count(*) FROM {vector_store.keyword_table}").fetchone()[0] == 0


def test_async_system_lookup_returns_partial_cache_without_waiting(connection_provider, monkeypatch):
    database = SystemDatabase(connection_provider=connection_provider)
    scheduled = []
    monkeypatch.setattr(database, "fetch_system_data_nonblocking", scheduled.append)
    assert database.get_system_info("Sol", async_fetch=True) == {}
    database._with_system_info("Sirius", 42, lambda info: info.update(name="Sirius"))
    assert database.get_system_info("Sirius", async_fetch=True) == {"name": "Sirius"}
    assert scheduled == ["Sol", "Sirius"]


def test_stale_system_reads_keep_cached_data_when_refresh_cannot_start(connection_provider, monkeypatch):
    database = SystemDatabase(connection_provider=connection_provider)
    database._upsert_system_fields("Sol", {
        "fetch_attempted": 1, "last_updated": 1,
        "system_info": {"bodies": [{"name": "Earth"}], "stations": [{"name": "Galileo"}]},
    })
    attempts = []

    def offline(name):
        attempts.append(name)
        raise RuntimeError("offline")

    monkeypatch.setattr(database, "fetch_system_data_nonblocking", offline)
    assert database.get_cached_system_info("Sol")["bodies"] == [{"name": "Earth"}]
    assert not attempts
    assert database.get_bodies("Sol") == [{"name": "Earth"}]
    assert database.get_stations("Sol") == [{"name": "Galileo"}]
    assert attempts == ["Sol", "Sol"]


def test_legacy_lookup_starts_do_not_count_as_completed_refreshes(connection_provider, monkeypatch):
    import time

    with connection_provider.write() as conn:
        conn.execute("""CREATE TABLE systems_v2 (
            name TEXT PRIMARY KEY, star_address INTEGER, system_info TEXT,
            fetch_attempted INTEGER DEFAULT 0, last_updated FLOAT DEFAULT 0)""")
        conn.executemany("INSERT INTO systems_v2 VALUES (?, NULL, ?, 1, ?)", [
            ("Cancelled", None, time.time()),
            ("Partial", '{"name":"Partial"}', time.time()),
            ("Fresh", '{"name":"Fresh","stations":[],"bodies":[]}', time.time()),
        ])
    db = SystemDatabase(connection_provider=connection_provider)
    scheduled = []
    monkeypatch.setattr(db, "fetch_system_data_nonblocking", scheduled.append)
    assert db.get_system_info("Cancelled") == {}
    assert db.get_system_info("Partial") == {"name": "Partial"}
    assert db.get_system_info("Fresh")["name"] == "Fresh"
    assert scheduled == ["Cancelled", "Partial"]
