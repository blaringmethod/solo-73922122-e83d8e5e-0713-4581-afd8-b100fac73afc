"""SQLite 访问层。

表结构：
- batches:  批次（每批最多 40 张纸、12 个挡位）
- sheets:   待印纸（纸号、两个底色十字坐标、每张纸的容差、状态）
- slots:    挡位（挡位号、校样对应坐标、状态 open/claimed）
- claims:   领印单（挡位、纸号列表、领印前最少挡数、状态 claimed/returned）
- retests:  复测历史（每次复测挡位的新校样坐标）

状态约定：
- sheets.status: waiting（待印）/ printing（已领待印）
- slots.status:  open（未领，可复测）/ claimed（已领）
- 退回后纸回到 waiting、挡位回到 open，因此退回单不占纸也不占挡。

所有写操作走 IMMEDIATE 事务，使「校验状态 + 写入」原子化，避免并发重复领挡。
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator


SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS slots (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id     INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    slot_no      INTEGER NOT NULL CHECK (slot_no BETWEEN 1 AND 12),
    -- 校样对应坐标，整数毫米；未录时为空
    sample1_x    INTEGER,
    sample1_y    INTEGER,
    sample2_x    INTEGER,
    sample2_y    INTEGER,
    status       TEXT NOT NULL DEFAULT 'open'
                 CHECK (status IN ('open', 'claimed')),
    created_at   TEXT NOT NULL,
    UNIQUE (batch_id, slot_no)
);

CREATE TABLE IF NOT EXISTS sheets (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id         INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    sheet_no         TEXT NOT NULL,
    -- 两个底色十字，整数毫米
    mark1_x          INTEGER NOT NULL,
    mark1_y          INTEGER NOT NULL,
    mark2_x          INTEGER NOT NULL,
    mark2_y          INTEGER NOT NULL,
    tolerance        INTEGER NOT NULL CHECK (tolerance >= 0),
    status           TEXT NOT NULL DEFAULT 'waiting'
                     CHECK (status IN ('waiting', 'printing')),
    claimed_slot_id  INTEGER REFERENCES slots(id),
    created_at       TEXT NOT NULL,
    UNIQUE (batch_id, sheet_no)
);

CREATE TABLE IF NOT EXISTS claims (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id           INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    slot_id            INTEGER NOT NULL REFERENCES slots(id),
    status             TEXT NOT NULL DEFAULT 'claimed'
                       CHECK (status IN ('claimed', 'returned')),
    min_slots_before   INTEGER NOT NULL CHECK (min_slots_before >= 1),
    sheet_count        INTEGER NOT NULL CHECK (sheet_count >= 1),
    created_at         TEXT NOT NULL,
    returned_at        TEXT
);

CREATE TABLE IF NOT EXISTS claim_sheets (
    claim_id   INTEGER NOT NULL REFERENCES claims(id) ON DELETE CASCADE,
    sheet_id   INTEGER NOT NULL REFERENCES sheets(id),
    PRIMARY KEY (claim_id, sheet_id)
);

CREATE TABLE IF NOT EXISTS retests (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id      INTEGER NOT NULL REFERENCES batches(id) ON DELETE CASCADE,
    slot_id       INTEGER NOT NULL REFERENCES slots(id),
    sample1_x     INTEGER NOT NULL,
    sample1_y     INTEGER NOT NULL,
    sample2_x     INTEGER NOT NULL,
    sample2_y     INTEGER NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sheets_batch ON sheets(batch_id, status);
CREATE INDEX IF NOT EXISTS idx_slots_batch ON slots(batch_id, status);
CREATE INDEX IF NOT EXISTS idx_claims_slot ON claims(slot_id, status);
"""


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: str | Path):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn

    def init(self) -> None:
        with self.read() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA)

    @contextmanager
    def write_tx(self) -> Iterator[sqlite3.Connection]:
        """IMMEDIATE 事务：进入即取得写锁，读-判断-写不会被并发穿插。"""
        conn = self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE")
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            conn.close()

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()
