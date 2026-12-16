"""Forward-only versioned migrations."""
from __future__ import annotations

from ..db.database import Database

# Each migration: (version, description, sql executed in one transaction).
MIGRATIONS: list[tuple[int, str, str]] = [
    (
        1,
        "initial schema",
        """
        CREATE TABLE IF NOT EXISTS profiles (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            is_active INTEGER NOT NULL DEFAULT 0,
            doc TEXT NOT NULL,            -- full Profile JSON
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            profile_id TEXT NOT NULL REFERENCES profiles(id),
            status TEXT NOT NULL,          -- created|connected|disconnected|closed
            generation INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS provider_configs (
            id TEXT PRIMARY KEY,
            kind TEXT NOT NULL,            -- stt|llm|tts
            name TEXT NOT NULL,
            settings TEXT NOT NULL,        -- non-secret settings JSON
            UNIQUE(kind, name)
        );
        CREATE TABLE IF NOT EXISTS credentials (
            provider_ref TEXT PRIMARY KEY, -- kind:name
            enc_blob TEXT NOT NULL,        -- Fernet-encrypted JSON of secrets
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            turn_id TEXT NOT NULL,
            name TEXT NOT NULL,
            value_ms REAL NOT NULL,
            ts TEXT NOT NULL
        );
        """,
    ),
    (
        2,
        "app settings kv",
        """
        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,           -- JSON blob
            updated_at TEXT NOT NULL
        );
        """,
    ),
]


async def get_current_version(db: Database) -> int:
    row = await db.fetchone("SELECT MAX(version) AS v FROM schema_migrations")
    return int(row["v"]) if row and row["v"] is not None else 0


async def apply_migrations(db: Database) -> list[int]:
    await db.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    current = await get_current_version(db)
    applied: list[int] = []
    from datetime import datetime, timezone

    for version, _desc, sql in MIGRATIONS:
        if version <= current:
            continue
        await db.conn.executescript(sql)
        await db.conn.execute(
            "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
            (version, datetime.now(timezone.utc).isoformat()),
        )
        await db.conn.commit()
        applied.append(version)
    return applied
