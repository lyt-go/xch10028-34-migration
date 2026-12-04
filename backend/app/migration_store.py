"""样包关系迁移的独立持久层。

旧版土样/测年记录仍保存在通用 modules 表（JSON 记录级），本模块只新增记录级的
样包关系表，迁移、暂停、回切都不修改旧档，保证：

* 生效前的样品记录 id、旧查询字段（样品编号/送检样品）原样保留；
* 样包迁移对照凭据（migration_ref）把旧编号、送检申请和实验室受理串起来；
* 同一实际样包只允许一份在途送检，未知受理回执只登记为待核，不算检测通过。
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import sqlite3
from typing import Any, Iterator

# 样包关系版本状态机
STATE_LEGACY = "legacy"        # 旧格式服务（迁移未启用）
STATE_ENABLING = "enabling"    # 迁移启用中（新格式开始换写样包关系）
STATE_ENABLED = "enabled"      # 新格式生效
STATE_PAUSED = "paused"        # 迁移暂停（恢复原格式服务，但迁移数据保留可查）
STATE_ROLLED_BACK = "rolled_back"  # 回切到旧格式

# 送检申请状态
REQ_OPEN = "待回执"            # 已递交，等待实验室受理回执
REQ_ACCEPTED = "已受理"        # 实验室已签收实物
REQ_DUPLICATE = "重复拦截"     # 同一实际样包已有在途送检，被拦截
REQ_RESENT = "已补报"          # 超时后从旧版页面补发的送检

# 实验室受理状态
ACC_PENDING_REVIEW = "待核"    # 凭据对不上旧档，不能算检测通过
ACC_ACCEPTED = "已签收"        # 实物已签收且凭据可对照
ACC_UNKNOWN = "未知回执"       # 未知那次回执，绝不算检测通过


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class MigrationStore:
    """样包迁移数据仓库：独立连接、独立表，与通用 store 互不写入。"""

    def __init__(self) -> None:
        # 与通用 store 同一个 SQLite 文件，但使用独立表，避免任何旧档改写。
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            self._create_schema(db)
            db.execute(
                "INSERT OR IGNORE INTO migration_meta(meta_key, meta_value) VALUES (?, ?)",
                ("state", STATE_LEGACY),
            )
            db.execute(
                "INSERT OR IGNORE INTO migration_meta(meta_key, meta_value) VALUES (?, ?)",
                ("effective_at", ""),
            )

    def connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @staticmethod
    def _create_schema(db: sqlite3.Connection) -> None:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS migration_meta (
                meta_key   TEXT PRIMARY KEY,
                meta_value TEXT NOT NULL
            );

            -- 记录级样包关系：一个旧土样记录对应一个记录级样包
            CREATE TABLE IF NOT EXISTS sample_packages (
                id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                package_code       TEXT NOT NULL UNIQUE,           -- 新格式样包号 PKG-xxxx
                legacy_sample_id   INTEGER NOT NULL,               -- 生效前样品记录 id（保留）
                legacy_sample_code TEXT NOT NULL,                  -- 旧查询字段 样品编号（保留）
                migration_ref      TEXT NOT NULL UNIQUE,           -- 样包迁移对照凭据
                physical_fingerprint TEXT NOT NULL,                -- 实际样包指纹，用于去重送检
                format_version     TEXT NOT NULL DEFAULT 'v2',
                created_at         TEXT NOT NULL,
                UNIQUE (legacy_sample_id, legacy_sample_code)
            );

            -- 保管员递交的送检申请（旧版工作台/新格式都写入这里）
            CREATE TABLE IF NOT EXISTS dating_submissions (
                id                INTEGER PRIMARY KEY AUTOINCREMENT,
                submit_no         TEXT NOT NULL UNIQUE,            -- 送检号（同一送检号补报幂等）
                migration_ref     TEXT,                            -- 对照凭据，旧版页面补报可空后补
                legacy_sample_id  INTEGER,                         -- 旧土样记录 id（保留可溯）
                legacy_sample_code TEXT NOT NULL,                  -- 旧查询字段 送检样品（保留）
                package_id        INTEGER REFERENCES sample_packages(id),
                channel           TEXT NOT NULL,                   -- legacy_workbench|new_format
                state             TEXT NOT NULL,
                submitted_at      TEXT NOT NULL,
                latest_event_at   TEXT NOT NULL,
                note              TEXT NOT NULL DEFAULT ''
            );

            -- 实验室对实际样包的受理/签收
            CREATE TABLE IF NOT EXISTS lab_acceptances (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                lab_no           TEXT NOT NULL UNIQUE,             -- 实验室受理号 LAB-xxxx
                migration_ref    TEXT,                             -- 随实物携带的对照凭据
                package_id       INTEGER REFERENCES sample_packages(id),
                legacy_sample_code TEXT,                           -- 能对照时回填旧编号
                submit_no        TEXT,                             -- 能对照时关联送检号
                state            TEXT NOT NULL,
                accepted_at      TEXT NOT NULL,
                note             TEXT NOT NULL DEFAULT ''
            );

            -- 版本切换留痕：启用/暂停/回切全过程可回溯
            CREATE TABLE IF NOT EXISTS migration_ledger (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                action      TEXT NOT NULL,
                from_state  TEXT NOT NULL,
                to_state    TEXT NOT NULL,
                acted_at    TEXT NOT NULL,
                note        TEXT NOT NULL DEFAULT ''
            );
            """
        )

    # ---- 基础事务 ----
    @contextmanager
    def txn(self) -> Iterator[sqlite3.Connection]:
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    # ---- 版本状态 ----
    def get_state(self, db: sqlite3.Connection | None = None) -> dict[str, str]:
        own = db is None
        if own:
            db = self.connect()
        try:
            rows = dict(db.execute("SELECT meta_key, meta_value FROM migration_meta").fetchall())
            return {"state": rows.get("state", STATE_LEGACY),
                    "effective_at": rows.get("effective_at", "")}
        finally:
            if own:
                db.close()

    def _set_state(self, db: sqlite3.Connection, state: str, effective_at: str | None = None) -> None:
        db.execute("UPDATE migration_meta SET meta_value=? WHERE meta_key='state'", (state,))
        if effective_at is not None:
            db.execute(
                "UPDATE migration_meta SET meta_value=? WHERE meta_key='effective_at'",
                (effective_at,),
            )

    def write_ledger(self, db: sqlite3.Connection, action: str, from_state: str,
                     to_state: str, note: str = "") -> None:
        db.execute(
            "INSERT INTO migration_ledger(action, from_state, to_state, acted_at, note) "
            "VALUES (?,?,?,?,?)",
            (action, from_state, to_state, _now(), note),
        )

    # ---- 样包与对照凭据 ----
    @staticmethod
    def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
        return dict(row) if row is not None else None

    def find_package_by_ref(self, db: sqlite3.Connection, migration_ref: str) -> dict[str, Any] | None:
        row = db.execute(
            "SELECT * FROM sample_packages WHERE migration_ref=?", (migration_ref,)
        ).fetchone()
        return self._row_to_dict(row)

    def find_package_by_legacy_code(self, db: sqlite3.Connection, legacy_code: str) -> dict[str, Any] | None:
        row = db.execute(
            "SELECT * FROM sample_packages WHERE legacy_sample_code=?", (legacy_code,)
        ).fetchone()
        return self._row_to_dict(row)

    def list_packages(self, db: sqlite3.Connection) -> list[dict[str, Any]]:
        return [dict(r) for r in db.execute(
            "SELECT * FROM sample_packages ORDER BY id").fetchall()]

    def upsert_package(self, db: sqlite3.Connection, *, package_code: str,
                       legacy_sample_id: int, legacy_sample_code: str,
                       migration_ref: str, physical_fingerprint: str) -> dict[str, Any]:
        existing = self.find_package_by_ref(db, migration_ref)
        if existing:
            return existing
        db.execute(
            "INSERT INTO sample_packages(package_code, legacy_sample_id, legacy_sample_code, "
            "migration_ref, physical_fingerprint, format_version, created_at) "
            "VALUES (?,?,?,?,?, 'v2', ?)",
            (package_code, legacy_sample_id, legacy_sample_code,
             migration_ref, physical_fingerprint, _now()),
        )
        return self.find_package_by_ref(db, migration_ref)  # type: ignore[return-value]

    # ---- 送检申请 ----
    def find_open_submission_for_package(self, db: sqlite3.Connection, package_id: int) -> dict[str, Any] | None:
        """同一实际样包是否已有在途（待回执/已补报，尚未受理结案）送检。"""
        row = db.execute(
            "SELECT * FROM dating_submissions WHERE package_id=? "
            "AND state IN (?, ?) ORDER BY id LIMIT 1",
            (package_id, REQ_OPEN, REQ_RESENT),
        ).fetchone()
        return self._row_to_dict(row)

    def has_accepted_acceptance_for_package(self, db: sqlite3.Connection, package_id: int) -> bool:
        """该实际样包是否已被实验室签收（已接收的样包不得重复送检）。"""
        row = db.execute(
            "SELECT 1 FROM lab_acceptances WHERE package_id=? AND state=? LIMIT 1",
            (package_id, ACC_ACCEPTED),
        ).fetchone()
        return row is not None

    def find_submission_by_no(self, db: sqlite3.Connection, submit_no: str) -> dict[str, Any] | None:
        row = db.execute(
            "SELECT * FROM dating_submissions WHERE submit_no=?", (submit_no,)
        ).fetchone()
        return self._row_to_dict(row)

    def list_submissions(self, db: sqlite3.Connection) -> list[dict[str, Any]]:
        return [dict(r) for r in db.execute(
            "SELECT * FROM dating_submissions ORDER BY id").fetchall()]

    def insert_submission(self, db: sqlite3.Connection, *, submit_no: str, migration_ref: str | None,
                          legacy_sample_id: int | None, legacy_sample_code: str,
                          package_id: int | None, channel: str, state: str, note: str = "") -> dict[str, Any]:
        ts = _now()
        db.execute(
            "INSERT INTO dating_submissions(submit_no, migration_ref, legacy_sample_id, "
            "legacy_sample_code, package_id, channel, state, submitted_at, latest_event_at, note) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (submit_no, migration_ref, legacy_sample_id, legacy_sample_code, package_id,
             channel, state, ts, ts, note),
        )
        return self.find_submission_by_no(db, submit_no)  # type: ignore[return-value]

    def update_submission(self, db: sqlite3.Connection, submit_no: str, *, state: str,
                          migration_ref: str | None = None, package_id: int | None = None,
                          note: str | None = None) -> dict[str, Any] | None:
        current = self.find_submission_by_no(db, submit_no)
        if current is None:
            return None
        db.execute(
            "UPDATE dating_submissions SET state=?, migration_ref=COALESCE(?, migration_ref), "
            "package_id=COALESCE(?, package_id), note=COALESCE(?, note), latest_event_at=? "
            "WHERE submit_no=?",
            (state, migration_ref, package_id, note, _now(), submit_no),
        )
        return self.find_submission_by_no(db, submit_no)

    # ---- 实验室受理 ----
    def find_acceptance_by_lab_no(self, db: sqlite3.Connection, lab_no: str) -> dict[str, Any] | None:
        row = db.execute(
            "SELECT * FROM lab_acceptances WHERE lab_no=?", (lab_no,)
        ).fetchone()
        return self._row_to_dict(row)

    def list_acceptances(self, db: sqlite3.Connection) -> list[dict[str, Any]]:
        return [dict(r) for r in db.execute(
            "SELECT * FROM lab_acceptances ORDER BY id").fetchall()]

    def insert_acceptance(self, db: sqlite3.Connection, *, lab_no: str, migration_ref: str | None,
                          package_id: int | None, legacy_sample_code: str | None,
                          submit_no: str | None, state: str, note: str = "") -> dict[str, Any]:
        db.execute(
            "INSERT INTO lab_acceptances(lab_no, migration_ref, package_id, legacy_sample_code, "
            "submit_no, state, accepted_at, note) VALUES (?,?,?,?,?,?,?,?)",
            (lab_no, migration_ref, package_id, legacy_sample_code, submit_no,
             state, _now(), note),
        )
        return self.find_acceptance_by_lab_no(db, lab_no)  # type: ignore[return-value]

    def update_acceptance(self, db: sqlite3.Connection, lab_no: str, *, state: str,
                          migration_ref: str | None = None, package_id: int | None = None,
                          legacy_sample_code: str | None = None, submit_no: str | None = None,
                          note: str | None = None) -> dict[str, Any] | None:
        if self.find_acceptance_by_lab_no(db, lab_no) is None:
            return None
        db.execute(
            "UPDATE lab_acceptances SET state=?, migration_ref=COALESCE(?, migration_ref), "
            "package_id=COALESCE(?, package_id), legacy_sample_code=COALESCE(?, legacy_sample_code), "
            "submit_no=COALESCE(?, submit_no), note=COALESCE(?, note), accepted_at=? "
            "WHERE lab_no=?",
            (state, migration_ref, package_id, legacy_sample_code, submit_no, note,
             _now(), lab_no),
        )
        return self.find_acceptance_by_lab_no(db, lab_no)

    # ---- 留痕查询 ----
    def list_ledger(self, db: sqlite3.Connection) -> list[dict[str, Any]]:
        return [dict(r) for r in db.execute(
            "SELECT * FROM migration_ledger ORDER BY id").fetchall()]


migration_store = MigrationStore()
