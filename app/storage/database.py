"""Gestion de conexiones SQLite reutilizables, modo WAL, integridad referencial y transacciones."""

from contextlib import contextmanager
from pathlib import Path
import sqlite3
import threading
from typing import Iterator

from config.settings import DB_FILE


class DatabaseError(Exception):
    """Error controlado de infraestructura SQLite."""


class SQLiteDatabase:
    """Administrador ligero y seguro de conexiones SQLite para FinTrack.

    - Reutiliza una conexion persistente por hilo en lugar de abrir/cerrar por consulta.
    - Activa `PRAGMA foreign_keys = ON` en cada conexion.
    - Activa `PRAGMA journal_mode = WAL` y `synchronous = NORMAL` en bases en disco.
    - Provee transacciones SQL breves y explicitas mediante `transaction()`.
    """

    def __init__(
        self,
        db_path: Path | str = DB_FILE,
        *,
        migrations_dir: Path | None = None,
        busy_timeout_ms: int = 5000,
    ) -> None:
        self.raw_path = str(db_path)
        self.is_memory = self.raw_path == ":memory:" or self.raw_path.startswith("file::memory:")
        self.db_path = None if self.is_memory else Path(db_path)
        self.migrations_dir = migrations_dir
        self.busy_timeout_ms = busy_timeout_ms

        self._lock = threading.RLock()
        self._local = threading.local()
        self._connections: list[sqlite3.Connection] = []
        self._initialized = False

    def _open_connection(self) -> sqlite3.Connection:
        if not self.is_memory and self.db_path is not None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            target = str(self.db_path)
        else:
            target = self.raw_path

        conn = sqlite3.connect(
            target,
            isolation_level=None,  # Control explicito de BEGIN / COMMIT / ROLLBACK
            check_same_thread=False,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute(f"PRAGMA busy_timeout = {int(self.busy_timeout_ms)};")
        if not self.is_memory:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("PRAGMA synchronous = NORMAL;")
        return conn

    def get_connection(self) -> sqlite3.Connection:
        """Devuelve la conexion reutilizable del hilo actual."""
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is not None:
            return conn

        with self._lock:
            conn = getattr(self._local, "conn", None)
            if conn is None:
                conn = self._open_connection()
                self._local.conn = conn
                self._local.tx_depth = 0
                self._connections.append(conn)
        return conn

    @contextmanager
    def transaction(self, *, immediate: bool = False) -> Iterator[sqlite3.Connection]:
        """Context manager para transacciones SQL breves y atomicas."""
        conn = self.get_connection()
        depth = int(getattr(self._local, "tx_depth", 0))
        if depth == 0:
            conn.execute("BEGIN IMMEDIATE;" if immediate else "BEGIN;")
        self._local.tx_depth = depth + 1
        try:
            yield conn
        except Exception:
            self._local.tx_depth = depth
            if depth == 0 and conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise
        else:
            self._local.tx_depth = depth
            if depth == 0 and conn.in_transaction:
                conn.execute("COMMIT;")

    def initialize(self) -> list[int]:
        """Inicializa la base de datos (WAL en disco) y aplica migraciones pendientes."""
        from storage.migrations import MigrationRunner

        self.get_connection()
        runner = MigrationRunner(self, migrations_dir=self.migrations_dir)
        applied = runner.apply_pending()
        self._initialized = True
        return applied

    def get_pragma(self, name: str):
        """Consulta el valor efectivo de un PRAGMA sobre la conexion activa."""
        allowed = {"foreign_keys", "journal_mode", "synchronous", "busy_timeout"}
        if name not in allowed:
            raise ValueError(f"PRAGMA no permitido en consulta: {name}")
        row = self.get_connection().execute(f"PRAGMA {name};").fetchone()
        return row[0] if row is not None else None

    def explain_query_plan(self, sql: str, params: tuple | list = ()) -> list[dict]:
        """Ejecuta EXPLAIN QUERY PLAN para validar el uso de indices en consultas reales."""
        rows = self.get_connection().execute(f"EXPLAIN QUERY PLAN {sql}", params).fetchall()
        return [
            {"id": r["id"], "parent": r["parent"], "notused": r["notused"], "detail": r["detail"]}
            for r in rows
        ]

    def close(self) -> None:
        """Cierra todas las conexiones abiertas administradas por esta instancia."""
        with self._lock:
            for conn in self._connections:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            self._connections.clear()
            if hasattr(self._local, "conn"):
                self._local.conn = None
                self._local.tx_depth = 0
