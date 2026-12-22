"""Explicit, ordered schema migrations.

* The schema version is an integer (``PRAGMA user_version``), and every applied
  migration is also recorded in ``schema_migrations``.
* Migrations run in order, each in ONE transaction (SQLite DDL is
  transactional): a failure rolls that migration back completely and startup
  stops (MIGRATION_FAILED). Sam never continues against a partial schema.
* A database from the future (a higher version than this build knows) is
  refused: no silent downgrade.
* A migration marked ``destructive`` runs only after a VERIFIED backup; there
  is no way to run it without one.
* Nothing is ever inferred from the models: every statement is written here.

Schema v1 highlights (all enforced by SQLite itself, not only by Python):

* ``external_attempts``: at most ONE blocking attempt (in_flight,
  outcome_unknown or verified_success) per (action, item): a partial UNIQUE
  index, so a second thread, a stale retry or a second Sam process cannot
  create a duplicate consequential attempt. A trigger allows only the
  monotonic transitions (in_flight -> verified_success | verified_failure |
  outcome_unknown; outcome_unknown -> verified_success | verified_failure |
  released_by_owner): nothing can ever turn an unknown or in-flight attempt
  back into something retryable. Attempts are never deleted.
* No table stores credentials: provider keys live in the Keychain.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sam.storage.database import Database, StorageError


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    statements: tuple[str, ...]
    destructive: bool = False


BLOCKING_STATES = "('in_flight','outcome_unknown','verified_success')"
# Durable idempotency (from schema v2): a verified success keeps its manifest
# blocked forever; an unresolved attempt keeps its whole item blocked.
UNRESOLVED_STATES = ("in_flight", "outcome_unknown")
MANIFEST_BLOCKING_STATES = ("in_flight", "outcome_unknown", "verified_success")

V1 = Migration(
    1,
    "initial_durable_state",
    (
        """CREATE TABLE schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )""",
        """CREATE TABLE documents (
            domain TEXT NOT NULL
                CHECK (domain IN ('professional','career','proactive')),
            kind TEXT NOT NULL CHECK (length(kind) BETWEEN 1 AND 40),
            key TEXT NOT NULL CHECK (length(key) BETWEEN 1 AND 200),
            body TEXT NOT NULL CHECK (length(body) <= 2000000),
            updated_at TEXT NOT NULL,
            PRIMARY KEY (domain, kind, key)
        ) WITHOUT ROWID""",
        """CREATE TABLE external_attempts (
            attempt_id TEXT PRIMARY KEY
                CHECK (attempt_id GLOB 'at_[0-9a-f]*' AND length(attempt_id) <= 64),
            action TEXT NOT NULL CHECK (action IN ('submit','send')),
            owner_id TEXT NOT NULL CHECK (length(owner_id) BETWEEN 1 AND 200),
            opportunity_id TEXT CHECK (length(opportunity_id) <= 64),
            item_id TEXT NOT NULL CHECK (length(item_id) BETWEEN 1 AND 64),
            item_version INTEGER NOT NULL CHECK (item_version >= 1),
            manifest_hash TEXT NOT NULL CHECK (length(manifest_hash) = 64),
            destination TEXT CHECK (length(destination) <= 300),
            state TEXT NOT NULL CHECK (state IN ('in_flight','verified_success',
                'verified_failure','outcome_unknown','released_by_owner')),
            reconciliation TEXT NOT NULL DEFAULT 'none' CHECK (reconciliation IN
                ('none','required','reconciled','released')),
            receipt_id TEXT CHECK (length(receipt_id) <= 128),
            reason_code TEXT CHECK (length(reason_code) <= 64),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            finished_at TEXT
        )""",
        f"""CREATE UNIQUE INDEX one_blocking_attempt_per_item
            ON external_attempts (action, item_id)
            WHERE state IN {BLOCKING_STATES}""",
        """CREATE INDEX attempts_by_state ON external_attempts (state)""",
        """CREATE TRIGGER attempts_are_monotonic
            BEFORE UPDATE OF state ON external_attempts
            WHEN NOT (
                OLD.state = NEW.state
                OR (OLD.state = 'in_flight' AND NEW.state IN
                    ('verified_success','verified_failure','outcome_unknown'))
                OR (OLD.state = 'outcome_unknown' AND NEW.state IN
                    ('verified_success','verified_failure','released_by_owner'))
            )
            BEGIN SELECT RAISE(ABORT, 'illegal_attempt_transition'); END""",
        """CREATE TRIGGER attempts_are_never_deleted
            BEFORE DELETE ON external_attempts
            BEGIN SELECT RAISE(ABORT, 'attempts_are_retained'); END""",
        """CREATE TABLE audit_events (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            occurred_at TEXT NOT NULL,
            domain TEXT NOT NULL CHECK (length(domain) BETWEEN 1 AND 32),
            operation TEXT NOT NULL CHECK (length(operation) BETWEEN 1 AND 40),
            status TEXT NOT NULL CHECK (length(status) BETWEEN 1 AND 40),
            reason_code TEXT CHECK (length(reason_code) <= 64),
            item_id TEXT CHECK (length(item_id) <= 64),
            attempt_id TEXT CHECK (length(attempt_id) <= 64),
            manifest_hash TEXT CHECK (length(manifest_hash) <= 64)
        )""",
        """CREATE TABLE owner_settings (
            key TEXT PRIMARY KEY CHECK (key IN ('proactive.scheduler.persistent')),
            value TEXT NOT NULL CHECK (value IN ('true','false')),
            updated_at TEXT NOT NULL
        )""",
        """CREATE TABLE revoked_bootstrap_grants (
            identity TEXT PRIMARY KEY CHECK (length(identity) BETWEEN 1 AND 300),
            revoked_at TEXT NOT NULL
        )""",
    ),
)

_DOCUMENT_TABLE = """CREATE TABLE {name} (
            kind TEXT NOT NULL CHECK (length(kind) BETWEEN 1 AND 40),
            key TEXT NOT NULL CHECK (length(key) BETWEEN 1 AND 300),
            body TEXT NOT NULL CHECK (length(body) <= 2000000),
            updated_at TEXT NOT NULL,
            PRIMARY KEY (kind, key)
        ) WITHOUT ROWID"""

V2 = Migration(
    2,
    "durable_idempotency_memory_knowledge",
    (
        # Idempotency (independent-review remediation): the SAME immutable
        # manifest can never be attempted again once an attempt for it is in
        # flight, of unknown outcome, or VERIFIED_SUCCESS: across restarts and
        # processes. Separately, at most one UNRESOLVED (in flight or unknown)
        # attempt exists per item, whatever its manifest. A proven
        # VERIFIED_FAILURE blocks nothing: a freshly reviewed and confirmed
        # retry may follow. Dropping an index removes no data.
        "DROP INDEX one_blocking_attempt_per_item",
        """CREATE UNIQUE INDEX one_unresolved_attempt_per_item
            ON external_attempts (action, item_id)
            WHERE state IN ('in_flight','outcome_unknown')""",
        """CREATE UNIQUE INDEX one_attempt_per_manifest
            ON external_attempts (action, item_id, manifest_hash)
            WHERE state IN ('in_flight','outcome_unknown','verified_success')""",
        # Durable Memory and Knowledge (separate tables: separate domains).
        _DOCUMENT_TABLE.format(name="memory_documents"),
        _DOCUMENT_TABLE.format(name="knowledge_documents"),
    ),
)

V3 = Migration(
    3,
    "owner_setting_voice_activation",
    (
        # One more owner setting: hands-free voice activation. SQLite cannot
        # alter a CHECK, so the (tiny) table is rebuilt inside this migration's
        # transaction with every existing row copied: no data is lost, and the
        # allow-list stays closed (only these two keys can ever be stored).
        """CREATE TABLE owner_settings_v3 (
            key TEXT PRIMARY KEY CHECK (key IN (
                'proactive.scheduler.persistent', 'voice.activation')),
            value TEXT NOT NULL CHECK (value IN ('true','false')),
            updated_at TEXT NOT NULL
        )""",
        """INSERT INTO owner_settings_v3 (key, value, updated_at)
            SELECT key, value, updated_at FROM owner_settings""",
        "DROP TABLE owner_settings",
        "ALTER TABLE owner_settings_v3 RENAME TO owner_settings",
    ),
)

V4 = Migration(
    4,
    "owner_approved_speech_mode",
    (
        """CREATE TABLE owner_settings_v4 (
            key TEXT PRIMARY KEY CHECK (key IN (
                'proactive.scheduler.persistent', 'voice.activation',
                'voice.responses', 'voice.external_speech')),
            value TEXT NOT NULL CHECK (value IN ('true','false')),
            updated_at TEXT NOT NULL
        )""",
        """INSERT INTO owner_settings_v4 (key, value, updated_at)
            SELECT key, value, updated_at FROM owner_settings""",
        "DROP TABLE owner_settings",
        "ALTER TABLE owner_settings_v4 RENAME TO owner_settings",
    ),
)

# V5: enumerated owner choices (AI mode, Sam Voice provider/voice/rate/style,
# barge-in), the Knowledge vector index, and owner-chosen folders. The settings
# key list stays CLOSED (code constants only); per-key values are validated in
# ``sam.storage.settings`` before any write, and on every read.
_V5_KEYS = (
    "proactive.scheduler.persistent",
    "voice.activation",
    "voice.responses",
    "voice.external_speech",
    "model.reasoning_mode",
    "voice.provider",
    "voice.rate",
    "voice.style",
    "voice.barge_in",
    "voice.premium_vendor",
    "voice.local_voice",
    "voice.premium_voice",
)
V5 = Migration(
    5,
    "owner_choices_knowledge_vectors_folders",
    (
        """CREATE TABLE owner_settings_v5 (
            key TEXT PRIMARY KEY CHECK (key IN ("""
        + ", ".join(f"'{k}'" for k in _V5_KEYS)
        + """)),
            value TEXT NOT NULL CHECK (length(value) BETWEEN 1 AND 120),
            updated_at TEXT NOT NULL
        )""",
        """INSERT INTO owner_settings_v5 (key, value, updated_at)
            SELECT key, value, updated_at FROM owner_settings""",
        "DROP TABLE owner_settings",
        "ALTER TABLE owner_settings_v5 RENAME TO owner_settings",
        # Derived data only: rebuilt from chunks if missing. Deleted with its
        # resource. Never contains document text.
        """CREATE TABLE knowledge_vectors (
            chunk_id TEXT PRIMARY KEY CHECK (length(chunk_id) BETWEEN 1 AND 200),
            resource_id TEXT NOT NULL CHECK (length(resource_id) BETWEEN 1 AND 100),
            model TEXT NOT NULL CHECK (length(model) BETWEEN 1 AND 100),
            text_sha256 TEXT NOT NULL CHECK (length(text_sha256) = 64),
            vector BLOB NOT NULL CHECK (length(vector) <= 16384)
        )""",
        "CREATE INDEX knowledge_vectors_resource ON knowledge_vectors (resource_id)",
        """CREATE TABLE allowed_folders (
            path TEXT PRIMARY KEY CHECK (length(path) BETWEEN 1 AND 1024),
            label TEXT NOT NULL CHECK (length(label) BETWEEN 1 AND 300),
            added_at TEXT NOT NULL
        )""",
    ),
)

# V6: per-language Sam voices (Voice Lab) and the Azure Speech region. Same
# closed-key rebuild; every existing row is copied.
_V6_KEYS = (*_V5_KEYS, "voice.en_voice", "voice.fa_voice", "voice.azure_region")
V6 = Migration(
    6,
    "per_language_voices",
    (
        """CREATE TABLE owner_settings_v6 (
            key TEXT PRIMARY KEY CHECK (key IN ("""
        + ", ".join(f"'{k}'" for k in _V6_KEYS)
        + """)),
            value TEXT NOT NULL CHECK (length(value) BETWEEN 1 AND 120),
            updated_at TEXT NOT NULL
        )""",
        """INSERT INTO owner_settings_v6 (key, value, updated_at)
            SELECT key, value, updated_at FROM owner_settings""",
        "DROP TABLE owner_settings",
        "ALTER TABLE owner_settings_v6 RENAME TO owner_settings",
    ),
)

# V7: the language lock (default conversation language, temporary-language
# permission) and Local AI (routing mode, on-device model). Same closed-key
# rebuild; every existing row is copied.
_V7_KEYS = (
    *_V6_KEYS,
    "language.default",
    "language.allow_temporary",
    "model.routing_mode",
    "model.local_model",
)
V7 = Migration(
    7,
    "language_lock_and_local_ai",
    (
        """CREATE TABLE owner_settings_v7 (
            key TEXT PRIMARY KEY CHECK (key IN ("""
        + ", ".join(f"'{k}'" for k in _V7_KEYS)
        + """)),
            value TEXT NOT NULL CHECK (length(value) BETWEEN 1 AND 120),
            updated_at TEXT NOT NULL
        )""",
        """INSERT INTO owner_settings_v7 (key, value, updated_at)
            SELECT key, value, updated_at FROM owner_settings""",
        "DROP TABLE owner_settings",
        "ALTER TABLE owner_settings_v7 RENAME TO owner_settings",
        # Owner-approved Mac applications and named places (folders).
        """CREATE TABLE app_access (
            bundle_id TEXT PRIMARY KEY CHECK (length(bundle_id) BETWEEN 2 AND 155),
            state TEXT NOT NULL CHECK (state IN ('allowed', 'confirm')),
            updated_at TEXT NOT NULL
        )""",
        """CREATE TABLE app_places (
            name TEXT PRIMARY KEY CHECK (length(name) BETWEEN 1 AND 60),
            path TEXT NOT NULL CHECK (length(path) BETWEEN 1 AND 1024),
            updated_at TEXT NOT NULL
        )""",
    ),
)

# V8: CDI owner controls (in-app control, Power User mode). Same closed-key
# rebuild; every existing row is copied.
_V8_KEYS = (*_V7_KEYS, "apps.control", "apps.power_user")
V8 = Migration(
    8,
    "cdi_owner_controls",
    (
        """CREATE TABLE owner_settings_v8 (
            key TEXT PRIMARY KEY CHECK (key IN ("""
        + ", ".join(f"'{k}'" for k in _V8_KEYS)
        + """)),
            value TEXT NOT NULL CHECK (length(value) BETWEEN 1 AND 120),
            updated_at TEXT NOT NULL
        )""",
        """INSERT INTO owner_settings_v8 (key, value, updated_at)
            SELECT key, value, updated_at FROM owner_settings""",
        "DROP TABLE owner_settings",
        "ALTER TABLE owner_settings_v8 RENAME TO owner_settings",
    ),
)

# V9: Local Creative Mode (owner-selected on-device image generation).
_V9_KEYS = (*_V8_KEYS, "image.creative_mode", "image.resolution")
V9 = Migration(
    9,
    "local_creative_mode",
    (
        """CREATE TABLE owner_settings_v9 (
            key TEXT PRIMARY KEY CHECK (key IN ("""
        + ", ".join(f"'{k}'" for k in _V9_KEYS)
        + """)),
            value TEXT NOT NULL CHECK (length(value) BETWEEN 1 AND 120),
            updated_at TEXT NOT NULL
        )""",
        """INSERT INTO owner_settings_v9 (key, value, updated_at)
            SELECT key, value, updated_at FROM owner_settings""",
        "DROP TABLE owner_settings",
        "ALTER TABLE owner_settings_v9 RENAME TO owner_settings",
    ),
)

# V10: Personal Life Memory (relational: domains, kinds, time semantics,
# provenance, links), the separate Engineering Lessons store, and the
# SelfImprovementEngine's proposals/signals. Closed vocabularies are CHECKed
# here so no caller (or model) can write an unknown kind of memory. Deleting a
# memory cascades to its evidence and links (real forgetting; secure_delete).
_V10_KEYS = (
    *_V9_KEYS,
    "memory.personal_reflection",
    "memory.temporary",
    "memory.temporary_uses_memory",
)


def _in(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(f"'{v}'" for v in values) + ")"


LIFE_DOMAINS = (
    "preference", "personal_context", "life_event", "relationship", "goal",
    "project", "work", "reflection", "routine", "decision",
)  # fmt: skip
LIFE_KINDS = (
    "owner_stated_fact", "owner_preference", "observed_pattern", "sam_inference",
    "life_event", "decision", "manual_owner_entry",
)  # fmt: skip
LIFE_SOURCES = (
    "conversation", "owner_explicit", "manual_edit", "project", "professional",
    "connected_app", "outcome", "legacy_memory",
)  # fmt: skip
PROPOSAL_STATES = (
    "observed", "proposed", "investigating", "implementing", "testing",
    "security_regression", "building", "verifying", "checkpointed",
    "rejected", "needs_security_review",
)  # fmt: skip

V10 = Migration(
    10,
    "personal_life_memory_and_self_improvement",
    (
        """CREATE TABLE owner_settings_v10 (
            key TEXT PRIMARY KEY CHECK (key IN ("""
        + ", ".join(f"'{k}'" for k in _V10_KEYS)
        + """)),
            value TEXT NOT NULL CHECK (length(value) BETWEEN 1 AND 120),
            updated_at TEXT NOT NULL
        )""",
        """INSERT INTO owner_settings_v10 (key, value, updated_at)
            SELECT key, value, updated_at FROM owner_settings""",
        "DROP TABLE owner_settings",
        "ALTER TABLE owner_settings_v10 RENAME TO owner_settings",
        f"""CREATE TABLE life_memories (
            memory_id TEXT PRIMARY KEY CHECK (length(memory_id) BETWEEN 4 AND 64),
            domain TEXT NOT NULL CHECK (domain IN {_in(LIFE_DOMAINS)}),
            kind TEXT NOT NULL CHECK (kind IN {_in(LIFE_KINDS)}),
            layer TEXT NOT NULL CHECK (layer IN
                ('episodic','semantic','project','personal')),
            content TEXT NOT NULL CHECK (length(content) BETWEEN 3 AND 1000),
            subject TEXT CHECK (subject IS NULL OR length(subject) BETWEEN 1 AND 120),
            scope TEXT NOT NULL CHECK (length(scope) BETWEEN 1 AND 120),
            temporal TEXT NOT NULL CHECK (temporal IN
                ('current','historical','temporary','superseded')),
            importance TEXT NOT NULL CHECK (importance IN ('high','medium','low')),
            confidence REAL NOT NULL CHECK (confidence BETWEEN 0 AND 1),
            evidence_count INTEGER NOT NULL CHECK (evidence_count >= 1),
            pinned INTEGER NOT NULL CHECK (pinned IN (0,1)),
            status TEXT NOT NULL CHECK (status IN ('active','candidate','archived')),
            sensitive INTEGER NOT NULL CHECK (sensitive IN (0,1)),
            source TEXT NOT NULL CHECK (source IN {_in(LIFE_SOURCES)}),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            valid_until TEXT,
            superseded_by TEXT
        )""",
        "CREATE INDEX life_memories_by_status ON life_memories (status, domain)",
        "CREATE INDEX life_memories_by_subject ON life_memories (subject)",
        """CREATE TABLE life_memory_evidence (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            memory_id TEXT NOT NULL REFERENCES life_memories(memory_id)
                ON DELETE CASCADE,
            observed_at TEXT NOT NULL,
            source TEXT NOT NULL CHECK (length(source) BETWEEN 1 AND 40),
            conversation_ref TEXT CHECK (length(conversation_ref) <= 64),
            excerpt TEXT CHECK (length(excerpt) <= 240)
        )""",
        "CREATE INDEX life_evidence_by_memory ON life_memory_evidence (memory_id)",
        """CREATE TABLE life_memory_links (
            from_id TEXT NOT NULL REFERENCES life_memories(memory_id)
                ON DELETE CASCADE,
            relation TEXT NOT NULL CHECK (length(relation) BETWEEN 1 AND 40),
            to_id TEXT NOT NULL REFERENCES life_memories(memory_id)
                ON DELETE CASCADE,
            PRIMARY KEY (from_id, relation, to_id)
        ) WITHOUT ROWID""",
        """CREATE TABLE engineering_lessons (
            lesson_id TEXT PRIMARY KEY CHECK (length(lesson_id) BETWEEN 4 AND 64),
            area TEXT NOT NULL CHECK (length(area) BETWEEN 1 AND 80),
            issue TEXT NOT NULL CHECK (length(issue) BETWEEN 3 AND 600),
            root_cause TEXT NOT NULL CHECK (length(root_cause) <= 800),
            fix TEXT NOT NULL CHECK (length(fix) <= 800),
            benchmark TEXT NOT NULL CHECK (length(benchmark) <= 400),
            rejected TEXT NOT NULL CHECK (length(rejected) <= 600),
            regression_tests TEXT NOT NULL CHECK (length(regression_tests) <= 400),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        f"""CREATE TABLE improvement_proposals (
            proposal_id TEXT PRIMARY KEY CHECK (length(proposal_id) BETWEEN 4 AND 64),
            title TEXT NOT NULL CHECK (length(title) BETWEEN 3 AND 200),
            area TEXT NOT NULL CHECK (length(area) BETWEEN 1 AND 80),
            signal TEXT NOT NULL CHECK (length(signal) BETWEEN 1 AND 40),
            status TEXT NOT NULL CHECK (status IN {_in(PROPOSAL_STATES)}),
            security_critical INTEGER NOT NULL CHECK (security_critical IN (0,1)),
            detail TEXT NOT NULL CHECK (length(detail) <= 20000),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        """CREATE TABLE improvement_signals (
            signal_key TEXT PRIMARY KEY CHECK (length(signal_key) BETWEEN 3 AND 160),
            count INTEGER NOT NULL CHECK (count >= 1),
            first_at TEXT NOT NULL,
            last_at TEXT NOT NULL
        ) WITHOUT ROWID""",
    ),
)

# V11: conversation continuity. Readable History threads and their turns
# persist on this Mac (owner text + Sam's reply, bounded, secret-looking text
# never stored) so a New Chat, a sleep or a restart does not reset Sam. Each
# thread has ONE compact checkpoint (what was discussed, decisions, open
# items) rebuilt deterministically after each turn. Deleting a thread
# cascades to its turns and checkpoint. Plus the owner's response style.
_V11_KEYS = (*_V10_KEYS, "response.style")
V11 = Migration(
    11,
    "conversation_continuity",
    (
        """CREATE TABLE owner_settings_v11 (
            key TEXT PRIMARY KEY CHECK (key IN ("""
        + ", ".join(f"'{k}'" for k in _V11_KEYS)
        + """)),
            value TEXT NOT NULL CHECK (length(value) BETWEEN 1 AND 120),
            updated_at TEXT NOT NULL
        )""",
        """INSERT INTO owner_settings_v11 (key, value, updated_at)
            SELECT key, value, updated_at FROM owner_settings""",
        "DROP TABLE owner_settings",
        "ALTER TABLE owner_settings_v11 RENAME TO owner_settings",
        """CREATE TABLE conversation_threads (
            thread_id TEXT PRIMARY KEY CHECK (length(thread_id) BETWEEN 8 AND 64),
            title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 80),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""",
        "CREATE INDEX conversation_threads_recent ON conversation_threads (updated_at)",
        """CREATE TABLE conversation_turns (
            seq INTEGER PRIMARY KEY AUTOINCREMENT,
            thread_id TEXT NOT NULL REFERENCES conversation_threads(thread_id)
                ON DELETE CASCADE,
            role TEXT NOT NULL CHECK (role IN ('owner', 'sam')),
            channel TEXT NOT NULL CHECK (channel IN ('text', 'voice')),
            content TEXT NOT NULL CHECK (length(content) BETWEEN 1 AND 8000),
            language TEXT CHECK (language IS NULL OR length(language) <= 8),
            created_at TEXT NOT NULL
        )""",
        "CREATE INDEX conversation_turns_by_thread"
        " ON conversation_turns (thread_id, seq)",
        """CREATE TABLE conversation_checkpoints (
            thread_id TEXT PRIMARY KEY REFERENCES conversation_threads(thread_id)
                ON DELETE CASCADE,
            summary TEXT NOT NULL CHECK (length(summary) BETWEEN 1 AND 2000),
            open_items TEXT NOT NULL CHECK (length(open_items) <= 1000),
            turn_count INTEGER NOT NULL CHECK (turn_count >= 0),
            reason TEXT NOT NULL CHECK (length(reason) BETWEEN 1 AND 40),
            updated_at TEXT NOT NULL
        )""",
    ),
)

# V12: the owner's switch for live web research (Sam-owned, bounded web
# tools; default on, off in Offline Only mode regardless).
_V12_KEYS = (*_V11_KEYS, "web.research")
V12 = Migration(
    12,
    "web_research_setting",
    (
        """CREATE TABLE owner_settings_v12 (
            key TEXT PRIMARY KEY CHECK (key IN ("""
        + ", ".join(f"'{k}'" for k in _V12_KEYS)
        + """)),
            value TEXT NOT NULL CHECK (length(value) BETWEEN 1 AND 120),
            updated_at TEXT NOT NULL
        )""",
        """INSERT INTO owner_settings_v12 (key, value, updated_at)
            SELECT key, value, updated_at FROM owner_settings""",
        "DROP TABLE owner_settings",
        "ALTER TABLE owner_settings_v12 RENAME TO owner_settings",
    ),
)

# V13: when (and by which signed build) Sam last asked macOS for computer
# control (System & App Protection Override, macOS 27.3+).
_V13_KEYS = (*_V12_KEYS, "control.requested")
V13 = Migration(
    13,
    "computer_control_request",
    (
        """CREATE TABLE owner_settings_v13 (
            key TEXT PRIMARY KEY CHECK (key IN ("""
        + ", ".join(f"'{k}'" for k in _V13_KEYS)
        + """)),
            value TEXT NOT NULL CHECK (length(value) BETWEEN 1 AND 120),
            updated_at TEXT NOT NULL
        )""",
        """INSERT INTO owner_settings_v13 (key, value, updated_at)
            SELECT key, value, updated_at FROM owner_settings""",
        "DROP TABLE owner_settings",
        "ALTER TABLE owner_settings_v13 RENAME TO owner_settings",
    ),
)

MIGRATIONS: tuple[Migration, ...] = (
    V1, V2, V3, V4, V5, V6, V7, V8, V9, V10, V11, V12, V13,
)  # fmt: skip
CURRENT_VERSION = MIGRATIONS[-1].version

assert [m.version for m in MIGRATIONS] == list(range(1, len(MIGRATIONS) + 1))


class MigrationError(StorageError):
    pass


@dataclass(frozen=True)
class MigrationReport:
    from_version: int
    to_version: int
    applied: tuple[int, ...]
    backup: Path | None = None


BackupFn = Callable[[str], Path]


def migrate(
    db: Database,
    *,
    migrations: tuple[Migration, ...] = MIGRATIONS,
    backup: BackupFn | None = None,
) -> MigrationReport:
    """Bring ``db`` to the newest schema, or raise ``MigrationError`` with the
    database exactly as it was before the failing migration."""

    target = migrations[-1].version
    current = db.user_version()
    if current > target:
        raise MigrationError("schema_from_future")
    pending = [m for m in migrations if m.version > current]
    backup_path: Path | None = None
    if any(m.destructive for m in pending):
        if backup is None:
            raise MigrationError("backup_required_for_destructive_migration")
        try:
            backup_path = backup(f"pre-migration-v{current}")
        except Exception:
            raise MigrationError("pre_migration_backup_failed") from None
    applied: list[int] = []
    for migration in pending:
        try:
            with db.transaction() as conn:
                for statement in migration.statements:
                    conn.execute(statement)
                if migration.version == 1 or _has_migrations_table(conn):
                    conn.execute(
                        "INSERT INTO schema_migrations (version, name, applied_at)"
                        " VALUES (?, ?, ?)",
                        (migration.version, migration.name, _now()),
                    )
                conn.execute(f"PRAGMA user_version = {int(migration.version)}")
        except MigrationError:
            raise
        except Exception:
            raise MigrationError("migration_failed") from None
        applied.append(migration.version)
    return MigrationReport(current, db.user_version(), tuple(applied), backup_path)


def _has_migrations_table(conn: sqlite3.Connection) -> bool:
    rows = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
    ).fetchall()
    return bool(rows)


def _now() -> str:
    return datetime.now(UTC).isoformat()


__all__ = [
    "CURRENT_VERSION",
    "MIGRATIONS",
    "Migration",
    "MigrationError",
    "MigrationReport",
    "migrate",
]
