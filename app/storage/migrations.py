"""Ejecutor versionado e inmutable de migraciones SQL con validacion de checksum."""

from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import sqlite3

from storage.database import SQLiteDatabase

_DEFAULT_SQL_DIR = Path(__file__).resolve().parent / "sql"
_MIGRATION_FILE_RE = re.compile(r"^(\d{3,})_([a-zA-Z0-9_]+)\.sql$")


class MigrationError(Exception):
    """Error al validar o aplicar migraciones SQLite."""


@dataclass(frozen=True)
class MigrationFile:
    version: int
    name: str
    path: Path
    sql_text: str
    checksum: str


def _compute_checksum(sql_text: str) -> str:
    normalized = sql_text.replace("\r\n", "\n").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _split_sql_statements(sql_text: str) -> list[str]:
    """Divide un archivo SQL en sentencias individuales sin autocommit implicito."""
    statements: list[str] = []
    buffer: list[str] = []
    for line in sql_text.splitlines(keepends=True):
        stripped = line.strip()
        if not buffer and (not stripped or stripped.startswith("--")):
            continue
        buffer.append(line)
        candidate = "".join(buffer)
        if sqlite3.complete_statement(candidate):
            cleaned = candidate.strip()
            if cleaned:
                statements.append(cleaned)
            buffer.clear()
    leftover = "".join(buffer).strip()
    if leftover:
        if not sqlite3.complete_statement(leftover):
            raise MigrationError(f"Sentencia SQL incompleta en migracion: {leftover[:80]}")
        statements.append(leftover)
    return statements


class MigrationRunner:
    """Administra migraciones SQL versionadas e inmutables en `schema_migrations`."""

    def __init__(self, db: SQLiteDatabase, migrations_dir: Path | None = None) -> None:
        self.db = db
        self.migrations_dir = migrations_dir or _DEFAULT_SQL_DIR

    def _ensure_migrations_table(self) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at_utc TEXT NOT NULL,
                    checksum TEXT NOT NULL
                );
                """
            )

    def discover_migrations(self) -> list[MigrationFile]:
        if not self.migrations_dir.exists():
            raise MigrationError(f"Directorio de migraciones inexistente: {self.migrations_dir}")

        discovered: list[MigrationFile] = []
        seen_versions: set[int] = set()

        for path in sorted(self.migrations_dir.iterdir()):
            if not path.is_file() or path.suffix != ".sql":
                continue
            match = _MIGRATION_FILE_RE.match(path.name)
            if not match:
                raise MigrationError(
                    f"Nombre de archivo de migracion invalido '{path.name}'. "
                    "Debe seguir el formato NNN_nombre.sql."
                )
            version = int(match.group(1))
            name = match.group(2)
            if version in seen_versions:
                raise MigrationError(f"Version de migracion duplicada: {version}")
            seen_versions.add(version)

            sql_text = path.read_text(encoding="utf-8")
            discovered.append(
                MigrationFile(
                    version=version,
                    name=name,
                    path=path,
                    sql_text=sql_text,
                    checksum=_compute_checksum(sql_text),
                )
            )

        discovered.sort(key=lambda item: item.version)
        return discovered

    def get_applied_migrations(self) -> dict[int, tuple[str, str]]:
        self._ensure_migrations_table()
        rows = self.db.get_connection().execute(
            "SELECT version, name, checksum FROM schema_migrations ORDER BY version ASC;"
        ).fetchall()
        return {int(row["version"]): (str(row["name"]), str(row["checksum"])) for row in rows}

    def apply_pending(self) -> list[int]:
        """Verifica checksums aplicados y ejecuta migraciones pendientes de forma atomica."""
        self._ensure_migrations_table()
        discovered = self.discover_migrations()
        discovered_by_ver = {m.version: m for m in discovered}
        applied = self.get_applied_migrations()

        for version, (applied_name, applied_checksum) in applied.items():
            mig = discovered_by_ver.get(version)
            if mig is None:
                raise MigrationError(
                    f"La migracion aplicada v{version} ({applied_name}) ya no existe en disco."
                )
            if mig.checksum != applied_checksum:
                raise MigrationError(
                    f"La migracion v{version} ({mig.path.name}) fue modificada despues de aplicarse "
                    "(checksum inconsistente)."
                )

        newly_applied: list[int] = []
        for mig in discovered:
            if mig.version in applied:
                continue
            statements = _split_sql_statements(mig.sql_text)
            with self.db.transaction() as conn:
                for stmt in statements:
                    conn.execute(stmt)
                conn.execute(
                    """
                    INSERT INTO schema_migrations (version, name, applied_at_utc, checksum)
                    VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%fZ', 'now'), ?);
                    """,
                    (mig.version, mig.name, mig.checksum),
                )
            newly_applied.append(mig.version)

        return newly_applied
