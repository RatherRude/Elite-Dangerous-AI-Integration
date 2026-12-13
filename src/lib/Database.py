import json
import math
import os
import pysqlite3 as sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from typing import Any, Mapping, TypedDict, final
import sqlite_vec
import threading

from .Logger import log
from .Config import get_cn_appdata_path

def get_db_path() -> str:
    return os.path.join(get_cn_appdata_path(), 'covas.db')

def sanitize_fts5_query(query: str) -> str:
    """
    Sanitize a query string for FTS5 MATCH by escaping quotes and wrapping in quotes.
    This prevents syntax errors from special FTS5 characters like '.', ':', '(', ')', etc.
    """
    # Escape double quotes by doubling them (FTS5 syntax)
    escaped = query.replace('"', '""')
    # Wrap in double quotes to treat as literal phrase
    return f'"{escaped}"'

class ConnectionProvider:
    """Own a SQLite connection on the thread that first opens it."""

    def __init__(self, path: str | os.PathLike[str] | None = None, *, thread_local: bool = False):
        self._path = path
        self._state = threading.local() if thread_local else None
        self._owner: threading.Thread | None = None
        self._owner_lock = threading.Lock()
        self._connection: sqlite3.Connection | None = None
        self._closed = False

    def _check_owner(self) -> None:
        if self._state is not None:
            return
        current = threading.current_thread()
        with self._owner_lock:
            if self._owner is None:
                self._owner = current
            elif self._owner is not current:
                raise RuntimeError("SQLite connection must be used on its owning thread")
            if self._closed:
                raise RuntimeError("SQLite connection provider is closed")

    def get_connection(self) -> sqlite3.Connection:
        self._check_owner()
        if self._state is not None:
            conn = getattr(self._state, "connection", None)
        else:
            conn = self._connection
        if conn is None:
            conn = sqlite3.connect(self._path if self._path is not None else get_db_path(), timeout=3)
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.enable_load_extension(True)
                sqlite_vec.load(conn)
                conn.enable_load_extension(False)
            except BaseException:
                conn.close()
                raise
            if self._state is not None:
                self._state.connection = conn
            else:
                self._connection = conn
        return conn

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Commit one caller-owned group of writes or roll it back as a unit."""
        conn = self.get_connection()
        if conn.in_transaction:
            raise RuntimeError("A SQLite transaction is already active")
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """Run one store operation, joining a caller-owned transaction when active."""
        conn = self.get_connection()
        if not conn.in_transaction:
            with self.transaction() as conn:
                yield conn
            return

        conn.execute("SAVEPOINT store_write")
        try:
            yield conn
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK TO store_write")
                conn.execute("RELEASE store_write")
            raise
        else:
            conn.execute("RELEASE store_write")

    def close(self) -> None:
        """Close the current thread's connection and roll back outstanding writes."""
        if self._state is not None:
            conn = getattr(self._state, "connection", None)
            if conn is not None:
                conn.close()
                del self._state.connection
            return

        with self._owner_lock:
            if self._owner is not None and self._owner is not threading.current_thread():
                raise RuntimeError("SQLite connection must be closed on its owning thread")
            if self._connection is not None:
                self._connection.close()
                self._connection = None
            self._closed = True


default_connection_provider = ConnectionProvider(thread_local=True)


def get_connection() -> sqlite3.Connection:
    """Return the default connection for a legacy synchronous caller."""
    return default_connection_provider.get_connection()


def instantiate_class_by_name(classes: list[Any], class_name: str, data: dict[str, Any]) -> Any:
    for cls in classes:
        if cls.__name__ == class_name:
            if class_name == 'ConversationEvent':
                data.pop('character_index', None)
            return cls(**data)
    return None

@dataclass
class _HybridEntry:
    content: str
    metadata: dict[str, object]
    inserted_at: float
    vector_score: float | None = None
    keyword_score: float | None = None
    vector_rank: int | None = None
    keyword_rank: int | None = None


class VectorSearchResult(TypedDict):
    id: int
    content: str
    metadata: dict[str, object]
    inserted_at: float
    score: float
    vector_score: float | None
    keyword_score: float | None


class VectorStoreEntry(TypedDict):
    id: int
    content: str
    metadata: dict[str, object]
    inserted_at: float | None


class VectorStoreDateSummary(TypedDict):
    date: str
    count: int

class QuestState(TypedDict):
    quest_id: str
    stage_id: str
    active: bool
    updated_at: float | None
    version: str | None

class ModelUsageEntry(TypedDict):
    id: int
    timestamp: str
    usage_kind: str
    payload: dict[str, Any]
    inserted_at: float | None

@dataclass
class CodeEntry:
    code: str
    commit_message: str
    version: str
    inserted_at: float

@final
class ModelUsageStore():
    def __init__(self, store_name: str = "model_usage", *, connection_provider: ConnectionProvider = default_connection_provider):
        self.connection_provider = connection_provider
        self.store_name = store_name
        self.table_name = f'{store_name}_v1'

        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            cursor.execute(f'''
                CREATE TABLE IF NOT EXISTS {self.table_name} (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    usage_kind TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    inserted_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            cursor.execute(f'''
                CREATE INDEX IF NOT EXISTS {self.table_name}_timestamp_idx
                ON {self.table_name} (timestamp)
            ''')
            cursor.execute(f'''
                CREATE INDEX IF NOT EXISTS {self.table_name}_kind_timestamp_idx
                ON {self.table_name} (usage_kind, timestamp)
            ''')

    def insert(self, timestamp: str, usage_kind: str, payload: Mapping[str, Any]) -> int:
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            cursor.execute(f'''
                INSERT INTO {self.table_name} (timestamp, usage_kind, payload_json)
                VALUES (?, ?, ?)
            ''', (timestamp, usage_kind, json.dumps(dict(payload))))
        return int(cursor.lastrowid)

    def get_history(
        self,
        usage_kind: str | None = None,
        start_time: str | None = None,
        end_time: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[ModelUsageEntry], int]:
        conn = self.connection_provider.get_connection()
        cursor = conn.cursor()

        where_clauses: list[str] = []
        params: list[Any] = []

        if usage_kind:
            where_clauses.append("usage_kind = ?")
            params.append(usage_kind)
        if start_time:
            where_clauses.append("timestamp >= ?")
            params.append(start_time)
        if end_time:
            where_clauses.append("timestamp <= ?")
            params.append(end_time)

        where_sql = ""
        if where_clauses:
            where_sql = "WHERE " + " AND ".join(where_clauses)

        cursor.execute(f'''
            SELECT COUNT(*)
            FROM {self.table_name}
            {where_sql}
        ''', params)
        total_row = cursor.fetchone()
        total = int(total_row[0]) if total_row and total_row[0] is not None else 0

        cursor.execute(f'''
            SELECT id, timestamp, usage_kind, payload_json, unixepoch(inserted_at)
            FROM {self.table_name}
            {where_sql}
            ORDER BY timestamp DESC, id DESC
            LIMIT ? OFFSET ?
        ''', [*params, limit, offset])
        rows = cursor.fetchall()

        entries: list[ModelUsageEntry] = []
        for row in rows:
            payload = json.loads(row[3]) if row[3] else {}
            if not isinstance(payload, dict):
                payload = {}
            entries.append(ModelUsageEntry(
                id=int(row[0]),
                timestamp=str(row[1]),
                usage_kind=str(row[2]),
                payload=payload,
                inserted_at=float(row[4]) if row[4] is not None else None,
            ))
        return (entries, total)

    def delete_all(self) -> None:
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            cursor.execute(f'''
                DELETE FROM {self.table_name}
            ''')

@final
class EventStore():
    def __init__(self, store_name: str, event_classes: list[Any], *, connection_provider: ConnectionProvider = default_connection_provider):
        self.connection_provider = connection_provider
        self.store_name = store_name
        self.table_name = f'{store_name}_v1'
        self.event_classes = event_classes
        self._pending = threading.local()
        
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            cursor.execute(f'''
                CREATE TABLE IF NOT EXISTS {self.table_name} (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    class TEXT,
                    data TEXT,
                    processed_at FLOAT,
                    inserted_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            ''')

            """Alter table to add deleted column if it doesn't exist yet"""
            cursor.execute(f'''
                PRAGMA table_info({self.table_name})
            ''')
            columns = cursor.fetchall()
            if not any(col[1] == 'responded_at' for col in columns):
                cursor.execute(f'''
                    ALTER TABLE {self.table_name}
                    ADD COLUMN responded_at FLOAT DEFAULT 0.0
                ''')
            if not any(col[1] == 'memorized_at' for col in columns):
                cursor.execute(f'''
                    ALTER TABLE {self.table_name}
                    ADD COLUMN memorized_at FLOAT DEFAULT null
                ''')

    def commit(self) -> None:
        """Write this thread's staged events in one transaction."""
        self.connection_provider.get_connection()
        rows = self._pending_rows()
        if rows:
            self._insert_rows(rows)
            rows.clear()

    def rollback(self) -> None:
        """Discard staged rows from this thread's batch."""
        self.connection_provider.get_connection()
        self._pending_rows().clear()

    def _pending_rows(self) -> list[tuple[str, str, float]]:
        rows = getattr(self._pending, "rows", None)
        if rows is None:
            rows = []
            self._pending.rows = rows
        return rows

    def insert_event(self, event: Any, processed_at: float, commit: bool = True) -> None:
        """Write immediately or stage a serialized event until commit is called."""
        row = (event.__class__.__name__, json.dumps(event.__dict__), processed_at)
        if commit:
            self._insert_rows([row])
        else:
            self.connection_provider.get_connection()
            self._pending_rows().append(row)

    def _insert_rows(self, rows: list[tuple[str, str, float]]) -> None:
        with self.connection_provider.write() as conn:
            conn.executemany(f'''
                INSERT INTO {self.table_name} (class, data, processed_at, memorized_at, responded_at)
                VALUES (?, ?, ?, NULL, NULL)
            ''', rows)

    def get_latest(self, limit: int = 100) -> list[Any]:
        conn = self.connection_provider.get_connection()
        cursor = conn.cursor()
        cursor.execute(f'''
            SELECT class, data, processed_at, memorized_at, responded_at
            FROM {self.table_name}
            WHERE memorized_at is NULL
            ORDER BY processed_at DESC, id DESC
            LIMIT (?)
        ''', (limit,))
        rows = cursor.fetchall()
        events = []
        for row in rows:
            instance = instantiate_class_by_name(self.event_classes, row[0], json.loads(row[1]))
            if instance is None:
                log("warn", "Skipping unknown event class from history:", row[0])
                continue
            instance.processed_at = row[2]
            instance.memorized_at = row[3]
            instance.responded_at = row[4]
            events.append(instance)
        return events

    def replied_before(self, processed_at: float) -> None:
        """Mark events as responded before a certain processed_at timestamp"""
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            _ = cursor.execute(f'''
                UPDATE {self.table_name}
                SET responded_at = ?
                WHERE processed_at <= ? and responded_at is NULL
            ''', (processed_at,processed_at,))

    def memorize_before(self, processed_at: float) -> None:
        """Mark events as memorized before a certain processed_at timestamp"""
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            _ = cursor.execute(f'''
                UPDATE {self.table_name}
                SET memorized_at = ?
                WHERE processed_at <= ? and memorized_at is NULL
            ''', (processed_at,processed_at,))

    def delete_all(self) -> None:
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            _ = cursor.execute(f'''
                DELETE FROM {self.table_name}
            ''')
        self._pending_rows().clear()

    def delete_classes(self, class_names: list[str]) -> None:
        if not class_names:
            return
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            placeholders = ",".join("?" for _ in class_names)
            _ = cursor.execute(f'''
                DELETE FROM {self.table_name}
                WHERE class IN ({placeholders})
            ''', class_names)
        pending = self._pending_rows()
        pending[:] = [row for row in pending if row[0] not in class_names]

@final
class VectorStore():
    RRF_K = 0

    def __init__(self, store_name: str, *, connection_provider: ConnectionProvider = default_connection_provider):
        self.connection_provider = connection_provider
        self.store_name = store_name
        self.table_name = f'{store_name}_v1'
        self.vector_table = f'{store_name}_vec_v1'
        self.meta_table = f'{store_name}_vec_meta_v1'
        self.keyword_table = f'{store_name}_vec_keywords_v1'
    
    @staticmethod
    def _load_metadata(raw: str | None) -> dict[str, object]:
        if raw is None:
            return {}
        loaded: object = json.loads(raw)
        if isinstance(loaded, dict):
            return {str(key): value for key, value in loaded.items()}
        return {}

    def _table_exists(self, table_name: str) -> bool:
        conn = self.connection_provider.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,),
        )
        return cursor.fetchone() is not None

    def get_current_embedding_dim(self) -> int | None:
        conn = self.connection_provider.get_connection()
        cursor = conn.cursor()
        cursor.execute(f'''
            PRAGMA table_info({self.vector_table})
        ''')
        columns = cursor.fetchall()
        if columns:
            # Table exists, check embedding dimension
            cursor.execute(f'''
                SELECT sql
                FROM sqlite_master
                WHERE type='table' AND name=?
            ''', (self.vector_table,))
            row = cursor.fetchone()
            if row:
                create_sql = row[0]
                start = create_sql.find('FLOAT[') + len('FLOAT[')
                end = create_sql.find(']', start)
                if start != -1 and end != -1:
                    try:
                        return int(create_sql[start:end])
                    except ValueError:
                        return None
        return None
    
    @property
    def initialized(self) -> bool:
        # Transactional DDL can be rolled back, so inspect this store's actual schema.
        return all(self._table_exists(name) for name in (self.table_name, self.vector_table, self.meta_table))

    @property
    def keywords_enabled(self) -> bool:
        return self._table_exists(self.keyword_table)

    def _matches_model(self, model_name: str, dimension: int) -> bool:
        if not self.initialized:
            return False
        conn = self.connection_provider.get_connection()
        metadata = dict(conn.execute(f"SELECT key, value FROM {self.meta_table}"))
        return metadata.get("model_name") == model_name and metadata.get("embedding_dim") == str(dimension)

    def initialize(self, model_name: str, embedding_dim: int) -> None:
        with self.connection_provider.write() as conn:
            current_dim = self.get_current_embedding_dim()
            cursor = conn.cursor()

            # Attempt to read existing model name metadata
            stored_model_name: str | None = None
            cursor.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
                (self.meta_table,),
            )
            if cursor.fetchone():
                cursor.execute(
                    f"SELECT value FROM {self.meta_table} WHERE key='model_name'"
                )
                row = cursor.fetchone()
                if row:
                    stored_model_name = row[0]

            # Determine mismatch conditions
            mismatches: list[str] = []
            if current_dim is not None and current_dim != embedding_dim:
                mismatches.append(f"dimension {current_dim} (expected {embedding_dim})")
            if stored_model_name is not None and stored_model_name != model_name:
                mismatches.append(f"model '{stored_model_name}' (expected '{model_name}')")

            # On any mismatch, drop existing tables to recreate them fresh
            if mismatches:
                log('warn', f"VectorStore '{self.store_name}' already initialized with {' and '.join(mismatches)}, dropping existing data.")
                # Tables created before sqlite-vec 0.1.6 lack the _info shadow
                # table, which newer versions unconditionally delete during DROP.
                info_table = f'{self.vector_table}_info'
                if self._table_exists(self.vector_table) and not self._table_exists(info_table):
                    cursor.execute(f'CREATE TABLE "{info_table}" (key TEXT PRIMARY KEY, value ANY)')
                cursor.execute(f'DROP TABLE IF EXISTS {self.vector_table}')
                cursor.execute(f'DROP TABLE IF EXISTS {self.table_name}')
                cursor.execute(f'DROP TABLE IF EXISTS {self.meta_table}')
                cursor.execute(f'DROP TABLE IF EXISTS {self.keyword_table}')


            # Always ensure required tables exist (recreate after drop or create if missing)
            # Create table for metadata/content
            cursor.execute(f'''
                CREATE TABLE IF NOT EXISTS {self.table_name} (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    content TEXT,
                    metadata TEXT,
                    inserted_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            ''')

            # Create virtual table for vector storage using sqlite-vec
            cursor.execute(f'''
                CREATE VIRTUAL TABLE IF NOT EXISTS {self.vector_table} USING vec0(
                    embedding FLOAT[{embedding_dim}],
                )
            ''')

            # Create table for store-level metadata and persist parameters
            cursor.execute(f'''
                CREATE TABLE IF NOT EXISTS {self.meta_table} (
                    key TEXT PRIMARY KEY,
                    value TEXT
                )
            ''')
            try:
                cursor.execute(f'''
                    CREATE VIRTUAL TABLE IF NOT EXISTS {self.keyword_table} USING fts5(
                        content,
                        tokenize='porter'
                    )
                ''')
            except Exception as exc:
                log('warn', f"VectorStore '{self.store_name}' keyword index unavailable: {exc}")
            cursor.execute(f'''
                INSERT INTO {self.meta_table} (key, value)
                VALUES ('model_name', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
            ''', (model_name,))
            cursor.execute(f'''
                INSERT INTO {self.meta_table} (key, value)
                VALUES ('embedding_dim', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
            ''', (str(embedding_dim),))
        

    def store(self, model_name: str, content: str, embedding: list[float], metadata: Mapping[str, object]) -> None:
        """
        Store an embedding vector with associated metadata. The AUTOINCREMENT id
        generated for the metadata/content row is reused as the rowid of the
        vector in the virtual table so both can be joined later.
        
        Args:
            content: Raw text/content tied to the embedding
            embedding: List of floats representing the embedding vector
            metadata: Dictionary of metadata to store with the embedding
        """
        if not self._matches_model(model_name, len(embedding)):
            self.initialize(model_name, len(embedding))
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            # Store metadata in the main table
            metadata_payload = dict(metadata)
            cursor.execute(f'''
                INSERT OR REPLACE INTO {self.table_name} (content, metadata)
                VALUES (?, ?)
            ''', (content, json.dumps(metadata_payload)))

            # Get the AUTOINCREMENT primary key for the just inserted row
            row_id = cursor.lastrowid

            # Convert embedding to JSON format for the vec table
            embedding_json = json.dumps(embedding)

            # Store the embedding in the vector table, using the id as rowid
            cursor.execute(f'''
                INSERT OR REPLACE INTO {self.vector_table} (rowid, embedding)
                VALUES (?, ?)
            ''', (row_id, embedding_json))

            if self.keywords_enabled:
                cursor.execute(f'''
                    INSERT OR REPLACE INTO {self.keyword_table} (rowid, content)
                    VALUES (?, ?)
                ''', (row_id, content))


    def search(self, query: str, model_name: str, query_embedding: list[float], n: int = 5) -> list[VectorSearchResult]:
        """
        Search for similar embeddings
        
        Args:
            query_embedding: The embedding vector to search for
            n: Number of results to return
            
        Returns:
            List of tuples containing (id, metadata, similarity_score)
        """
        if not self._matches_model(model_name, len(query_embedding)):
            self.initialize(model_name, len(query_embedding))
        conn = self.connection_provider.get_connection()
        cursor = conn.cursor()
        # Convert query embedding to JSON for the match query
        query_json = json.dumps(query_embedding)

        # Query for nearest neighbors using vector similarity
        cursor.execute(f'''
            with knn_matches as (
                select
                    rowid,
                    distance
                from {self.vector_table}
                where embedding match :query
                    and k = :n
            )
            select
            d.id,
            d.content,
            d.metadata,
            unixepoch(d.inserted_at),
            knn_matches.distance
            from knn_matches
            left join {self.table_name} d on d.id = knn_matches.rowid
        ''', {"query": query_json, "n": n})

        results = cursor.fetchall()

        combined: dict[int, _HybridEntry] = {}
        vector_entries: list[dict] = []
        for row in results:
            record_id = row[0]
            content = row[1]
            metadata = self._load_metadata(row[2])
            inserted_at = float(row[3]) if row[3] is not None else 0.0
            distance = float(row[4]) if row[4] is not None else 0.0
            vector_score = max(0.0, 1.0 - distance)
            vector_entries.append({
                "id": record_id,
                "content": content,
                "metadata": metadata,
                "inserted_at": inserted_at,
                "vector_score": vector_score,
            })

        vector_entries.sort(key=lambda item: item["inserted_at"], reverse=True)
        for rank, result in enumerate(vector_entries, start=1):
            entry = combined.get(result["id"])
            if entry is None:
                combined[result["id"]] = _HybridEntry(
                    content=result["content"],
                    metadata=result["metadata"],
                    inserted_at=result["metadata"].get('inserted_at', 0.0),
                    vector_score=result["vector_score"],
                    vector_rank=rank,
                )
            else:
                entry.content = result["content"]
                entry.metadata = result["metadata"]
                entry.vector_score = result["vector_score"]
                entry.vector_rank = rank

        keyword_rows: list[tuple[int, str, str, float, float]] = []
        if self.keywords_enabled and query.strip():
            sanitized_query = sanitize_fts5_query(query)
            cursor.execute(f'''
                SELECT d.id, d.content, d.metadata, unixepoch(d.inserted_at), bm25({self.keyword_table}) as score
                FROM {self.keyword_table}
                JOIN {self.table_name} d ON d.id = {self.keyword_table}.rowid
                WHERE {self.keyword_table} MATCH ?
                ORDER BY score
                LIMIT ?
            ''', (sanitized_query, max(n * 2, n)))
            keyword_rows = cursor.fetchall()

        keyword_entries: list[dict] = []
        for row in keyword_rows:
            record_id = row[0]
            content = row[1]
            metadata = self._load_metadata(row[2])
            inserted_at = float(row[3]) if row[3] is not None else 0.0
            raw_keyword_distance = float(row[4]) if row[4] is not None else None
            if raw_keyword_distance is None:
                continue
            if not math.isfinite(raw_keyword_distance):
                log('warn', "VectorStore keyword search returned non-finite bm25 distance", {
                    'store': self.store_name,
                    'record_id': record_id,
                    'bm25': raw_keyword_distance,
                })
                continue
            if raw_keyword_distance < 0.0:
                # Clamp to 0, because fts5 bm25 can be negative for very common terms
                #log('warn', "VectorStore keyword search returned negative bm25 distance", {
                #    'store': self.store_name,
                #    'record_id': record_id,
                #    'bm25': raw_keyword_distance,
                #})
                raw_keyword_distance = 0.0
            keyword_score = 1.0 / (1.0 + raw_keyword_distance)
            keyword_entries.append({
                "id": record_id,
                "content": content,
                "metadata": metadata,
                "inserted_at": inserted_at,
                "keyword_score": keyword_score,
            })

        keyword_entries.sort(key=lambda item: item["keyword_score"], reverse=True)
        for rank, result in enumerate(keyword_entries, start=1):
            entry = combined.get(result["id"])
            if entry is None:
                combined[result["id"]] = _HybridEntry(
                    content=result["content"],
                    metadata=result["metadata"],
                    inserted_at=result["inserted_at"],
                    keyword_score=result["keyword_score"],
                    keyword_rank=rank,
                )
            else:
                entry.content = result["content"]
                entry.metadata = result["metadata"]
                entry.inserted_at = result["inserted_at"]
                entry.keyword_score = result["keyword_score"]
                entry.keyword_rank = rank

        ranked: list[VectorSearchResult] = []
        for record_id, entry in combined.items():
            vector_score = entry.vector_score
            keyword_score = entry.keyword_score
            final_score = 0.0
            if entry.vector_rank is not None:
                final_score += 1.0 / (self.RRF_K + entry.vector_rank)
            if entry.keyword_rank is not None:
                final_score += 1.0 / (self.RRF_K + entry.keyword_rank)
            if final_score == 0.0:
                continue
            ranked.append(
                VectorSearchResult(
                    id=record_id,
                    content=entry.content,
                    metadata=entry.metadata,
                    inserted_at=entry.inserted_at,
                    score=final_score,
                    vector_score=vector_score,
                    keyword_score=keyword_score,
                )
            )

        ranked.sort(key=lambda item: item['score'], reverse=True)
        log('info', 'vectorstore search result', json.dumps(ranked))
        return ranked[:n]

    def delete(self, id: str) -> None:
        """Delete an embedding by id"""
        if not self._table_exists(self.vector_table):
            log('error', f"VectorStore '{self.store_name}' not initialized. Call 'initialize' first.")
            return
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            # Delete from metadata table
            cursor.execute(f'''
                DELETE FROM {self.table_name}
                WHERE id = ?
            ''', (id,))

            # Delete from vector table
            cursor.execute(f'''
                DELETE FROM {self.vector_table}
                WHERE rowid = ?
            ''', (id,))

            if self.keywords_enabled:
                cursor.execute(f'''
                    DELETE FROM {self.keyword_table}
                    WHERE rowid = ?
                ''', (id,))


    def delete_all(self) -> None:
        """Delete all embeddings"""
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()

            if self._table_exists(self.table_name):
                cursor.execute(f'''
                    DELETE FROM {self.table_name}
                ''')

            if self._table_exists(self.vector_table):
                cursor.execute(f'''
                    DELETE FROM {self.vector_table}
                ''')

            if self.keywords_enabled:
                cursor.execute(f'''
                    DELETE FROM {self.keyword_table}
                ''')

    
    def get_most_recent_entries(self, limit: int = 10) -> list[VectorStoreEntry]:
        """Return the most recently stored entries."""
        if not self._table_exists(self.table_name):
            return []
        conn = self.connection_provider.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            f'''
                SELECT id, content, metadata, unixepoch(inserted_at)
                FROM {self.table_name}
                ORDER BY inserted_at DESC
                LIMIT ?
            ''',
            (limit,),
        )
        rows = cursor.fetchall()
        entries: list[VectorStoreEntry] = []
        for row in rows:
            entries.append(
                VectorStoreEntry(
                    id=row[0],
                    content=row[1],
                    metadata=self._load_metadata(row[2]),
                    inserted_at=row[3],
                )
            )
        return entries

    def get_entries_by_date(self, target_date: date | str) -> list[VectorStoreEntry]:
        """Return stored entries for a given calendar date."""
        date_value = target_date.isoformat() if isinstance(target_date, date) else target_date
        if not self._table_exists(self.table_name):
            return []
        conn = self.connection_provider.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            f'''
                SELECT id, content, metadata, unixepoch(inserted_at)
                FROM {self.table_name}
                WHERE date(inserted_at) = ?
                ORDER BY inserted_at ASC
            ''',
            (date_value,),
        )
        rows = cursor.fetchall()
        entries: list[VectorStoreEntry] = []
        for row in rows:
            entries.append(
                VectorStoreEntry(
                    id=row[0],
                    content=row[1],
                    metadata=self._load_metadata(row[2]),
                    inserted_at=row[3],
                )
            )
        return entries

    def get_available_dates(self, limit: int = 365) -> list[VectorStoreDateSummary]:
        """Return the most recent dates that contain stored entries."""
        if not self._table_exists(self.table_name):
            return []
        conn = self.connection_provider.get_connection()
        cursor = conn.cursor()
        cursor.execute(
            f'''
                SELECT DATE(inserted_at) as date, COUNT(*) as count
                FROM {self.table_name}
                WHERE inserted_at IS NOT NULL
                GROUP BY DATE(inserted_at)
                ORDER BY date DESC
                LIMIT ?
            ''',
            (limit,),
        )
        rows = cursor.fetchall()
        summaries: list[VectorStoreDateSummary] = []
        for row in rows:
            summaries.append(
                VectorStoreDateSummary(
                    date=row[0],
                    count=int(row[1]) if row[1] is not None else 0,
                )
            )
        return summaries

@final
class KeyValueStore():
    def __init__(self, store_name: str, *, connection_provider: ConnectionProvider = default_connection_provider):
        self.connection_provider = connection_provider
        self.store_name = store_name
        self.table_name = f'{store_name}_v1'
        
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            cursor.execute(f'''
                CREATE TABLE IF NOT EXISTS {self.table_name} (
                    key TEXT PRIMARY KEY,
                    version TEXT,
                    value TEXT,
                    inserted_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            ''')
                        
    def get_version(self, key: str) -> str | None:
        conn = self.connection_provider.get_connection()
        cursor = conn.cursor()
        cursor.execute(f'''
            SELECT version
            FROM {self.table_name}
            WHERE key = ?
        ''', (key,))
        row = cursor.fetchone()
        if row:
            return row[0]
        return None
    
    def init(self, key: str, version: str, value: Any) -> Any:
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()

            # Check if the key already exists
            cursor.execute(f'''
                SELECT version, value
                FROM {self.table_name}
                WHERE key = ?
            ''', (key,))
            row = cursor.fetchone()

            if row is None:
                # Key doesn't exist, create it
                cursor.execute(f'''
                    INSERT INTO {self.table_name} (key, version, value)
                    VALUES (?, ?, ?)
                ''', (key, version, json.dumps(value)))
                return value

            existing_version, existing_value = row

            if existing_version != version:
                # Version is different, update it
                cursor.execute(f'''
                    UPDATE {self.table_name}
                    SET version = ?, value = ?
                    WHERE key = ?
                ''', (version, json.dumps(value), key))
                return value

            # Version is the same, return existing value without changing it
            return json.loads(existing_value)
    
    def set(self, key: str, value: Any) -> None:
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()

            # Check if the key exists
            cursor.execute(f'''
                SELECT COUNT(*)
                FROM {self.table_name}
                WHERE key = ?
            ''', (key,))
            row = cursor.fetchone()

            if row and row[0] > 0:
                # Key exists, update it
                cursor.execute(f'''
                    UPDATE {self.table_name}
                    SET value = ?
                    WHERE key = ?
                ''', (json.dumps(value), key))
            else:
                # Key doesn't exist, insert it with a default version
                cursor.execute(f'''
                    INSERT INTO {self.table_name} (key, version, value)
                    VALUES (?, ?, ?)
                ''', (key, "1.0", json.dumps(value)))

    
    def get(self, key: str, default: Any = None) -> Any:
        conn = self.connection_provider.get_connection()
        cursor = conn.cursor()
        cursor.execute(f'''
            SELECT value
            FROM {self.table_name}
            WHERE key = ?
        ''', (key,))
        row = cursor.fetchone()
        if row:
            return json.loads(row[0])
        return default

    def get_all(self) -> dict[str, Any]:
        conn = self.connection_provider.get_connection()
        cursor = conn.cursor()
        cursor.execute(f'''
            SELECT key, value
            FROM {self.table_name}
        ''')
        rows = cursor.fetchall()
        return {row[0]: json.loads(row[1]) for row in rows}
    
    def delete(self, key: str) -> None:
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            _ = cursor.execute(f'''
                DELETE FROM {self.table_name}
                WHERE key = ?
            ''', (key,))
    
    def delete_all(self) -> None:
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            _ = cursor.execute(f'''
                DELETE FROM {self.table_name}
            ''')


@final
class QuestDatabase():
    def __init__(self, *, connection_provider: ConnectionProvider = default_connection_provider) -> None:
        self.connection_provider = connection_provider
        self.table_name = 'quests_v1'
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            cursor.execute(f'''
                CREATE TABLE IF NOT EXISTS {self.table_name} (
                    quest_id TEXT PRIMARY KEY,
                    stage_id TEXT,
                    active INTEGER,
                    version TEXT,
                    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            cursor.execute(f'''
                PRAGMA table_info({self.table_name})
            ''')
            columns = cursor.fetchall()
            if not any(col[1] == 'version' for col in columns):
                cursor.execute(f'''
                    ALTER TABLE {self.table_name}
                    ADD COLUMN version TEXT
                ''')

    def exists(self, quest_id: str) -> bool:
        conn = self.connection_provider.get_connection()
        cursor = conn.cursor()
        cursor.execute(f'''
            SELECT 1
            FROM {self.table_name}
            WHERE quest_id = ?
            LIMIT 1
        ''', (quest_id,))
        return cursor.fetchone() is not None

    def get(self, quest_id: str) -> QuestState | None:
        conn = self.connection_provider.get_connection()
        cursor = conn.cursor()
        cursor.execute(f'''
            SELECT quest_id, stage_id, active, unixepoch(updated_at), version
            FROM {self.table_name}
            WHERE quest_id = ?
        ''', (quest_id,))
        row = cursor.fetchone()
        if not row:
            return None
        return QuestState(
            quest_id=row[0],
            stage_id=row[1],
            active=bool(row[2]),
            updated_at=row[3],
            version=row[4],
        )

    def get_all(self) -> list[QuestState]:
        conn = self.connection_provider.get_connection()
        cursor = conn.cursor()
        cursor.execute(f'''
            SELECT quest_id, stage_id, active, unixepoch(updated_at), version
            FROM {self.table_name}
        ''')
        rows = cursor.fetchall()
        return [
            QuestState(
                quest_id=row[0],
                stage_id=row[1],
                active=bool(row[2]),
                updated_at=row[3],
                version=row[4],
            )
            for row in rows
        ]

    def ensure(self, quest_id: str, stage_id: str, active: bool, version: str | None) -> None:
        if self.exists(quest_id):
            return
        self.set(quest_id, stage_id, active, version)

    def set(self, quest_id: str, stage_id: str, active: bool, version: str | None) -> None:
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            cursor.execute(f'''
                INSERT INTO {self.table_name} (quest_id, stage_id, active, version)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(quest_id) DO UPDATE SET
                    stage_id = excluded.stage_id,
                    active = excluded.active,
                    version = excluded.version,
                    updated_at = CURRENT_TIMESTAMP
            ''', (quest_id, stage_id, int(active), version))

    def set_active(self, quest_id: str, active: bool) -> None:
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            cursor.execute(f'''
                UPDATE {self.table_name}
                SET active = ?, updated_at = CURRENT_TIMESTAMP
                WHERE quest_id = ?
            ''', (int(active), quest_id))

    def delete(self, quest_id: str) -> None:
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            cursor.execute(f'''
                DELETE FROM {self.table_name}
                WHERE quest_id = ?
            ''', (quest_id,))

    def delete_all(self) -> None:
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            cursor.execute(f'''
                DELETE FROM {self.table_name}
            ''')

@final
class CodeStore():
    def __init__(self, store_name: str, *, connection_provider: ConnectionProvider = default_connection_provider):
        self.connection_provider = connection_provider
        self.store_name = store_name
        self.table_name = f'{store_name}_code_v1'
        
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            cursor.execute(f'''
                CREATE TABLE IF NOT EXISTS {self.table_name} (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    key TEXT,
                    code TEXT,
                    commit_message TEXT,
                    version TEXT,
                    inserted_at DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            ''')

    def init(self, key: str, default_code: str, default_commit_message: str, version: str = "1.0") -> CodeEntry:
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()

            cursor.execute(f'''
                SELECT code, commit_message, version, unixepoch(inserted_at)
                FROM {self.table_name}
                WHERE key = ?
                ORDER BY id DESC
                LIMIT 1
            ''', (key,))
            row = cursor.fetchone()

            if row:
                return CodeEntry(code=row[0], commit_message=row[1], version=row[2], inserted_at=row[3])

            cursor.execute(f'''
                INSERT INTO {self.table_name} (key, code, commit_message, version)
                VALUES (?, ?, ?, ?)
            ''', (key, default_code, default_commit_message, version))
        
        cursor.execute(f'''
            SELECT code, commit_message, version, unixepoch(inserted_at)
            FROM {self.table_name}
            WHERE key = ?
            ORDER BY id DESC
            LIMIT 1
        ''', (key,))
        row = cursor.fetchone()
        return CodeEntry(code=row[0], commit_message=row[1], version=row[2], inserted_at=row[3])

    def commit(self, key: str, code: str, commit_message: str, version: str) -> None:
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            cursor.execute(f'''
                INSERT INTO {self.table_name} (key, code, commit_message, version)
                VALUES (?, ?, ?, ?)
            ''', (key, code, commit_message, version))

    def get_latest(self, key: str) -> CodeEntry | None:
        conn = self.connection_provider.get_connection()
        cursor = conn.cursor()
        cursor.execute(f'''
            SELECT code, commit_message, version, unixepoch(inserted_at)
            FROM {self.table_name}
            WHERE key = ?
            ORDER BY id DESC
            LIMIT 1
        ''', (key,))
        row = cursor.fetchone()
        if row:
            return CodeEntry(code=row[0], commit_message=row[1], version=row[2], inserted_at=row[3])
        return None

    def get_history(self, key: str, limit: int = 100) -> list[CodeEntry]:
        conn = self.connection_provider.get_connection()
        cursor = conn.cursor()
        cursor.execute(f'''
            SELECT code, commit_message, version, unixepoch(inserted_at)
            FROM {self.table_name}
            WHERE key = ?
            ORDER BY id DESC
            LIMIT ?
        ''', (key, limit))
        rows = cursor.fetchall()
        return [CodeEntry(code=r[0], commit_message=r[1], version=r[2], inserted_at=r[3]) for r in rows]

    def delete_latest(self, key: str) -> bool:
        with self.connection_provider.write() as conn:
            cursor = conn.cursor()
            cursor.execute(f'''
                DELETE FROM {self.table_name}
                WHERE id = (
                    SELECT id
                    FROM {self.table_name}
                    WHERE key = ?
                    ORDER BY id DESC
                    LIMIT 1
                )
            ''', (key,))
        return cursor.rowcount > 0
