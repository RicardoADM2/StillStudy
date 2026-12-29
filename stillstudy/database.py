from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
from pathlib import Path
from typing import Any

from .models import AppConfig, ContractRecord, EvaluationSample, utc_now_iso


class ContractLockedError(Exception):
    """Raised whenever any mutation is attempted while a study contract is ACTIVE."""


class Database:
    def __init__(self, db_path: str | Path = "data/stillstudy.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._hmac_key = self._load_or_create_hmac_key()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS config (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    json_blob TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS contracts (
                    id TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    started_at_utc TEXT NOT NULL,
                    deadline_at_utc TEXT NOT NULL,
                    json_blob TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    contract_id TEXT,
                    timestamp TEXT NOT NULL,
                    app_name TEXT,
                    window_title TEXT,
                    tab_url TEXT,
                    tab_title TEXT,
                    idle_seconds REAL,
                    webcam_present INTEGER,
                    ml_probability REAL,
                    vision_verdict TEXT,
                    is_studying INTEGER,
                    credit_mode TEXT,
                    reason TEXT,
                    distraction_source TEXT
                );
                CREATE TABLE IF NOT EXISTS training_feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text TEXT NOT NULL,
                    label INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_audit_contract ON audit_log(contract_id, id DESC);
                CREATE INDEX IF NOT EXISTS idx_contracts_status ON contracts(status, started_at_utc DESC);
                """
            )
            self._conn.commit()

    def _load_or_create_hmac_key(self) -> bytes:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM meta WHERE key = 'hmac_key'"
            ).fetchone()
            if row:
                return bytes.fromhex(row["value"])
            key_hex = secrets.token_hex(32)
            self._conn.execute(
                "INSERT INTO meta (key, value) VALUES ('hmac_key', ?)", (key_hex,)
            )
            self._conn.commit()
            return bytes.fromhex(key_hex)

    def sign_contract(self, contract: ContractRecord) -> str:
        payload = (
            f"{contract.id}|{contract.target_seconds:.2f}|"
            f"{contract.started_at_utc}|{contract.deadline_at_utc}|"
            f"{contract.monotonic_deadline_offset:.2f}"
        )
        return hmac.new(self._hmac_key, payload.encode("utf-8"), hashlib.sha256).hexdigest()

    def verify_contract_hmac(self, contract: ContractRecord) -> bool:
        if not contract.integrity_hmac:
            return False
        expected = self.sign_contract(contract)
        return hmac.compare_digest(expected, contract.integrity_hmac)

    # --- Config ---

    def load_config(self) -> AppConfig:
        with self._lock:
            row = self._conn.execute("SELECT json_blob FROM config WHERE id = 1").fetchone()
            if not row:
                cfg = AppConfig()
                self._write_config_unlocked(cfg)
                return cfg
            return AppConfig.model_validate(json.loads(row["json_blob"]))

    def _write_config_unlocked(self, cfg: AppConfig) -> None:
        blob = json.dumps(cfg.model_dump(), ensure_ascii=False)
        self._conn.execute(
            """
            INSERT INTO config (id, json_blob, updated_at)
            VALUES (1, ?, ?)
            ON CONFLICT(id) DO UPDATE SET json_blob = excluded.json_blob, updated_at = excluded.updated_at
            """,
            (blob, utc_now_iso()),
        )
        self._conn.commit()

    def save_config(self, cfg: AppConfig) -> AppConfig:
        with self._lock:
            self.require_unlocked()
            self._write_config_unlocked(cfg)
            return cfg

    # --- Active contract lock guard ---

    def get_active_contract(self) -> ContractRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT json_blob FROM contracts WHERE status = 'ACTIVE' ORDER BY started_at_utc DESC LIMIT 1"
            ).fetchone()
            if not row:
                return None
            return ContractRecord.model_validate(json.loads(row["json_blob"]))

    def has_active_contract(self) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM contracts WHERE status = 'ACTIVE' LIMIT 1"
            ).fetchone()
            return row is not None

    def require_unlocked(self) -> None:
        if self.has_active_contract():
            raise ContractLockedError(
                "Configuration is frozen while a study contract is ACTIVE. Zero bypass."
            )

    # --- Contracts ---

    def create_contract(self, contract: ContractRecord) -> ContractRecord:
        with self._lock:
            self.require_unlocked()
            contract.integrity_hmac = self.sign_contract(contract)
            blob = json.dumps(contract.model_dump(), ensure_ascii=False)
            self._conn.execute(
                """
                INSERT INTO contracts (id, status, started_at_utc, deadline_at_utc, json_blob)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    contract.id,
                    contract.status,
                    contract.started_at_utc,
                    contract.deadline_at_utc,
                    blob,
                ),
            )
            self._conn.commit()
            return contract

    def update_contract(self, contract: ContractRecord) -> None:
        with self._lock:
            # Keep immutable fields intact against accidental overwrite
            existing_row = self._conn.execute(
                "SELECT json_blob FROM contracts WHERE id = ?", (contract.id,)
            ).fetchone()
            if not existing_row:
                raise ValueError(f"Contract {contract.id} does not exist")
            existing = ContractRecord.model_validate(json.loads(existing_row["json_blob"]))
            if existing.status != "ACTIVE":
                return  # Terminal states are immutable
            contract.target_seconds = existing.target_seconds
            contract.started_at_utc = existing.started_at_utc
            contract.deadline_at_utc = existing.deadline_at_utc
            contract.monotonic_start = existing.monotonic_start
            contract.monotonic_deadline_offset = existing.monotonic_deadline_offset
            contract.recipients_snapshot = existing.recipients_snapshot
            contract.message_template_snapshot = existing.message_template_snapshot
            contract.integrity_hmac = existing.integrity_hmac

            blob = json.dumps(contract.model_dump(), ensure_ascii=False)
            self._conn.execute(
                "UPDATE contracts SET status = ?, json_blob = ? WHERE id = ?",
                (contract.status, blob, contract.id),
            )
            self._conn.commit()

    def list_contracts(self, limit: int = 30) -> list[ContractRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT json_blob FROM contracts ORDER BY started_at_utc DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [ContractRecord.model_validate(json.loads(r["json_blob"])) for r in rows]

    def get_contract(self, contract_id: str) -> ContractRecord | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT json_blob FROM contracts WHERE id = ?", (contract_id,)
            ).fetchone()
            if not row:
                return None
            return ContractRecord.model_validate(json.loads(row["json_blob"]))

    def abort_dry_run_contract(self) -> ContractRecord:
        """Cancel an ACTIVE contract ONLY if it was armed as dry_run_only=True."""
        with self._lock:
            active = self.get_active_contract()
            if active is None:
                raise ValueError("No active contract to abort.")
            if not active.dry_run_only:
                raise ContractLockedError(
                    "Real contracts cannot be cancelled or aborted. Zero bypass."
                )
            active.status = "CANCELLED"
            active.completed_at_utc = utc_now_iso()
            blob = json.dumps(active.model_dump(), ensure_ascii=False)
            self._conn.execute(
                "UPDATE contracts SET status = ?, json_blob = ? WHERE id = ?",
                (active.status, blob, active.id),
            )
            self._conn.commit()
            return active

    # --- Audit log ---

    def append_audit(self, contract_id: str | None, sample: EvaluationSample) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO audit_log (
                    contract_id, timestamp, app_name, window_title, tab_url, tab_title,
                    idle_seconds, webcam_present, ml_probability, vision_verdict,
                    is_studying, credit_mode, reason, distraction_source
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    contract_id,
                    sample.timestamp,
                    sample.app_name,
                    sample.window_title,
                    sample.tab_url,
                    sample.tab_title,
                    sample.idle_seconds,
                    1 if (sample.face_detected or sample.desk_motion > 4.0) else 0,
                    sample.ml_probability,
                    sample.vision_verdict,
                    1 if sample.is_studying else 0,
                    sample.credit_mode,
                    sample.reason,
                    sample.distraction_source,
                ),
            )
            self._conn.commit()

    def recent_audit(self, limit: int = 40, contract_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if contract_id:
                rows = self._conn.execute(
                    "SELECT * FROM audit_log WHERE contract_id = ? ORDER BY id DESC LIMIT ?",
                    (contract_id, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
            return [dict(r) for r in rows]

    # --- ML online feedback ---

    def add_feedback(self, text: str, is_studying: bool) -> None:
        with self._lock:
            self.require_unlocked()
            self._conn.execute(
                "INSERT INTO training_feedback (text, label, created_at) VALUES (?, ?, ?)",
                (text.strip(), 1 if is_studying else 0, utc_now_iso()),
            )
            self._conn.commit()

    def list_feedback(self) -> list[tuple[str, int]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT text, label FROM training_feedback ORDER BY id ASC"
            ).fetchall()
            return [(r["text"], int(r["label"])) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
