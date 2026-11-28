"""业务逻辑：批次、纸、挡位、复测、分组、领印、退回。"""

from __future__ import annotations

import sqlite3
from typing import Any, Iterable

from .db import Database, utcnow
from .errors import ApiError
from .grouping import Sheet, Slot, build_fit_map, cover_size, fits, grouping
from .schemas import RetestIn, SheetCreate, SlotCreate

MAX_SHEETS_PER_BATCH = 40
MAX_SLOTS_PER_BATCH = 12


# ---------------------------------------------------------------------------
# 读取辅助
# ---------------------------------------------------------------------------


def _batch_or_404(conn: sqlite3.Connection, batch_id: int) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM batches WHERE id = ?", (batch_id,)).fetchone()
    if row is None:
        raise ApiError(404, f"批次 {batch_id} 不存在")
    return row


def _slot_or_404(conn: sqlite3.Connection, batch_id: int, slot_no: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM slots WHERE batch_id = ? AND slot_no = ?", (batch_id, slot_no)
    ).fetchone()
    if row is None:
        raise ApiError(404, f"批次 {batch_id} 中不存在挡位 {slot_no}")
    return row


def _sheet_row(
    conn: sqlite3.Connection, batch_id: int, sheet_no: str
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM sheets WHERE batch_id = ? AND sheet_no = ?",
        (batch_id, sheet_no),
    ).fetchone()


def _to_sheet(row: sqlite3.Row) -> Sheet:
    return Sheet(
        id=row["id"],
        sheet_no=row["sheet_no"],
        tolerance=row["tolerance"],
        mark1_x=row["mark1_x"],
        mark1_y=row["mark1_y"],
        mark2_x=row["mark2_x"],
        mark2_y=row["mark2_y"],
    )


def _to_slot(row: sqlite3.Row) -> Slot:
    return Slot(
        id=row["id"],
        slot_no=row["slot_no"],
        sample1_x=row["sample1_x"],
        sample1_y=row["sample1_y"],
        sample2_x=row["sample2_x"],
        sample2_y=row["sample2_y"],
    )


def _load_waiting_sheets(conn: sqlite3.Connection, batch_id: int) -> list[Sheet]:
    rows = conn.execute(
        "SELECT * FROM sheets WHERE batch_id = ? AND status = 'waiting' ORDER BY sheet_no",
        (batch_id,),
    ).fetchall()
    return [_to_sheet(r) for r in rows]


def _load_open_slots(conn: sqlite3.Connection, batch_id: int) -> list[Slot]:
    rows = conn.execute(
        "SELECT * FROM slots WHERE batch_id = ? AND status = 'open' ORDER BY slot_no",
        (batch_id,),
    ).fetchall()
    return [_to_slot(r) for r in rows]


def _unassignable_sheet_nos(sheets: list[Sheet], slots: list[Slot]) -> list[str]:
    fit_map = build_fit_map(sheets, slots)
    return sorted(
        sheet.sheet_no
        for sheet in sheets
        if not any(sheet.id in fit_map[slot.id] for slot in slots)
    )


def _slot_out(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "batch_id": row["batch_id"],
        "slot_no": row["slot_no"],
        "sample1": (
            {"x": row["sample1_x"], "y": row["sample1_y"]}
            if row["sample1_x"] is not None
            else None
        ),
        "sample2": (
            {"x": row["sample2_x"], "y": row["sample2_y"]}
            if row["sample2_x"] is not None
            else None
        ),
        "status": row["status"],
        "created_at": row["created_at"],
    }


def _sheet_out(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "batch_id": row["batch_id"],
        "sheet_no": row["sheet_no"],
        "tolerance": row["tolerance"],
        "mark1": {"x": row["mark1_x"], "y": row["mark1_y"]},
        "mark2": {"x": row["mark2_x"], "y": row["mark2_y"]},
        "status": row["status"],
        "claimed_slot_id": row["claimed_slot_id"],
        "created_at": row["created_at"],
    }


# ---------------------------------------------------------------------------
# 批次
# ---------------------------------------------------------------------------


def _batch_body(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "created_at": row["created_at"],
        "max_sheets": MAX_SHEETS_PER_BATCH,
        "max_slots": MAX_SLOTS_PER_BATCH,
    }


def create_batch(db: Database, name: str) -> dict[str, Any]:
    with db.write_tx() as conn:
        cur = conn.execute(
            "INSERT INTO batches (name, created_at) VALUES (?, ?)", (name, utcnow())
        )
        row = conn.execute(
            "SELECT * FROM batches WHERE id = ?", (cur.lastrowid,)
        ).fetchone()
        return _batch_body(row)


def get_batch(db: Database, batch_id: int) -> dict[str, Any]:
    with db.read() as conn:
        batch = _batch_or_404(conn, batch_id)
        counts = conn.execute(
            """SELECT
                 (SELECT COUNT(*) FROM sheets WHERE batch_id = ?) AS sheets,
                 (SELECT COUNT(*) FROM sheets WHERE batch_id = ? AND status = 'waiting') AS waiting,
                 (SELECT COUNT(*) FROM slots WHERE batch_id = ?) AS slots,
                 (SELECT COUNT(*) FROM slots WHERE batch_id = ? AND status = 'open') AS open_slots
            """,
            (batch_id, batch_id, batch_id, batch_id),
        ).fetchone()
        body = _batch_body(batch)
        body.update(
            sheet_count=counts["sheets"],
            waiting_sheet_count=counts["waiting"],
            slot_count=counts["slots"],
            open_slot_count=counts["open_slots"],
        )
        return body


def list_batches(db: Database) -> list[dict[str, Any]]:
    with db.read() as conn:
        ids = [r["id"] for r in conn.execute("SELECT id FROM batches ORDER BY id")]
    return [get_batch(db, batch_id) for batch_id in ids]


# ---------------------------------------------------------------------------
# 纸
# ---------------------------------------------------------------------------


def _insert_sheet(
    conn: sqlite3.Connection, batch_id: int, payload: SheetCreate
) -> dict[str, Any]:
    count = conn.execute(
        "SELECT COUNT(*) AS n FROM sheets WHERE batch_id = ?", (batch_id,)
    ).fetchone()["n"]
    if count >= MAX_SHEETS_PER_BATCH:
        raise ApiError(
            409,
            f"每批最多 {MAX_SHEETS_PER_BATCH} 张纸，已满",
            {"limit": MAX_SHEETS_PER_BATCH, "current": count},
        )
    if _sheet_row(conn, batch_id, payload.sheet_no) is not None:
        raise ApiError(409, f"纸号 {payload.sheet_no} 在本批次已存在")
    cur = conn.execute(
        """INSERT INTO sheets
           (batch_id, sheet_no, mark1_x, mark1_y, mark2_x, mark2_y, tolerance, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            batch_id,
            payload.sheet_no,
            payload.mark1.x,
            payload.mark1.y,
            payload.mark2.x,
            payload.mark2.y,
            payload.tolerance,
            utcnow(),
        ),
    )
    return _sheet_out(
        conn.execute("SELECT * FROM sheets WHERE id = ?", (cur.lastrowid,)).fetchone()
    )


def add_sheet(db: Database, batch_id: int, payload: SheetCreate) -> dict[str, Any]:
    with db.write_tx() as conn:
        _batch_or_404(conn, batch_id)
        return _insert_sheet(conn, batch_id, payload)


def add_sheets_bulk(
    db: Database, batch_id: int, payloads: list[SheetCreate]
) -> list[dict[str, Any]]:
    with db.write_tx() as conn:
        _batch_or_404(conn, batch_id)
        existing = conn.execute(
            "SELECT COUNT(*) AS n FROM sheets WHERE batch_id = ?", (batch_id,)
        ).fetchone()["n"]
        if existing + len(payloads) > MAX_SHEETS_PER_BATCH:
            raise ApiError(
                409,
                f"每批最多 {MAX_SHEETS_PER_BATCH} 张纸，本次提交后将有 {existing + len(payloads)} 张",
                {
                    "limit": MAX_SHEETS_PER_BATCH,
                    "current": existing,
                    "submitted": len(payloads),
                },
            )
        seen: set[str] = set()
        for payload in payloads:
            if payload.sheet_no in seen:
                raise ApiError(409, f"纸号 {payload.sheet_no} 在本次提交中重复")
            seen.add(payload.sheet_no)
        return [_insert_sheet(conn, batch_id, payload) for payload in payloads]


def list_sheets(
    db: Database, batch_id: int, status: str | None = None
) -> list[dict[str, Any]]:
    with db.read() as conn:
        _batch_or_404(conn, batch_id)
        if status is None:
            rows = conn.execute(
                "SELECT * FROM sheets WHERE batch_id = ? ORDER BY sheet_no",
                (batch_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM sheets WHERE batch_id = ? AND status = ? ORDER BY sheet_no",
                (batch_id, status),
            ).fetchall()
        return [_sheet_out(r) for r in rows]


# ---------------------------------------------------------------------------
# 挡位与复测
# ---------------------------------------------------------------------------


def add_slot(db: Database, batch_id: int, payload: SlotCreate) -> dict[str, Any]:
    with db.write_tx() as conn:
        _batch_or_404(conn, batch_id)
        if payload.slot_no > MAX_SLOTS_PER_BATCH:
            raise ApiError(
                409,
                f"每批最多 {MAX_SLOTS_PER_BATCH} 个挡位，挡位号须在 1..{MAX_SLOTS_PER_BATCH}",
                {"limit": MAX_SLOTS_PER_BATCH},
            )
        count = conn.execute(
            "SELECT COUNT(*) AS n FROM slots WHERE batch_id = ?", (batch_id,)
        ).fetchone()["n"]
        if count >= MAX_SLOTS_PER_BATCH:
            raise ApiError(
                409,
                f"每批最多 {MAX_SLOTS_PER_BATCH} 个挡位，已满",
                {"limit": MAX_SLOTS_PER_BATCH, "current": count},
            )
        if conn.execute(
            "SELECT 1 FROM slots WHERE batch_id = ? AND slot_no = ?",
            (batch_id, payload.slot_no),
        ).fetchone():
            raise ApiError(409, f"挡位 {payload.slot_no} 在本批次已存在")
        cur = conn.execute(
            """INSERT INTO slots
               (batch_id, slot_no, sample1_x, sample1_y, sample2_x, sample2_y, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                batch_id,
                payload.slot_no,
                payload.sample1.x if payload.sample1 else None,
                payload.sample1.y if payload.sample1 else None,
                payload.sample2.x if payload.sample2 else None,
                payload.sample2.y if payload.sample2 else None,
                utcnow(),
            ),
        )
        return _slot_out(
            conn.execute(
                "SELECT * FROM slots WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
        )


def list_slots(
    db: Database, batch_id: int, status: str | None = None
) -> list[dict[str, Any]]:
    with db.read() as conn:
        _batch_or_404(conn, batch_id)
        if status is None:
            rows = conn.execute(
                "SELECT * FROM slots WHERE batch_id = ? ORDER BY slot_no",
                (batch_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM slots WHERE batch_id = ? AND status = ? ORDER BY slot_no",
                (batch_id, status),
            ).fetchall()
        return [_slot_out(r) for r in rows]


def _apply_retest(
    conn: sqlite3.Connection, batch_id: int, retest: RetestIn
) -> sqlite3.Row:
    slot = _slot_or_404(conn, batch_id, retest.slot_no)
    if slot["status"] != "open":
        raise ApiError(
            409,
            f"挡位 {retest.slot_no} 已领，不能复测；领印单退回后可复测",
            {"slot_no": retest.slot_no, "status": slot["status"]},
        )
    conn.execute(
        """UPDATE slots
           SET sample1_x = ?, sample1_y = ?, sample2_x = ?, sample2_y = ?
           WHERE id = ?""",
        (
            retest.sample1.x,
            retest.sample1.y,
            retest.sample2.x,
            retest.sample2.y,
            slot["id"],
        ),
    )
    conn.execute(
        """INSERT INTO retests
           (batch_id, slot_id, sample1_x, sample1_y, sample2_x, sample2_y, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?)""",
        (
            batch_id,
            slot["id"],
            retest.sample1.x,
            retest.sample1.y,
            retest.sample2.x,
            retest.sample2.y,
            utcnow(),
        ),
    )
    return conn.execute("SELECT * FROM slots WHERE id = ?", (slot["id"],)).fetchone()


def apply_retests(
    db: Database, batch_id: int, retests: Iterable[RetestIn]
) -> list[int]:
    """复测独立落库：即使随后的分组/领印校验失败，复测结果也已保存。"""
    retest_list = list(retests)
    if not retest_list:
        return []
    seen: set[int] = set()
    for retest in retest_list:
        if retest.slot_no in seen:
            raise ApiError(409, f"挡位 {retest.slot_no} 在同一次请求中重复复测")
        seen.add(retest.slot_no)
    with db.write_tx() as conn:
        _batch_or_404(conn, batch_id)
        for retest in retest_list:
            _apply_retest(conn, batch_id, retest)
    return [r.slot_no for r in retest_list]


def retest_slot(
    db: Database, batch_id: int, retest: RetestIn
) -> dict[str, Any]:
    with db.write_tx() as conn:
        _batch_or_404(conn, batch_id)
        row = _apply_retest(conn, batch_id, retest)
        return _slot_out(row)


def list_retests(db: Database, batch_id: int) -> list[dict[str, Any]]:
    with db.read() as conn:
        _batch_or_404(conn, batch_id)
        rows = conn.execute(
            """SELECT r.*, s.slot_no FROM retests r
               JOIN slots s ON s.id = r.slot_id
               WHERE r.batch_id = ? ORDER BY r.id""",
            (batch_id,),
        ).fetchall()
        return [
            {
                "id": r["id"],
                "slot_no": r["slot_no"],
                "sample1": {"x": r["sample1_x"], "y": r["sample1_y"]},
                "sample2": {"x": r["sample2_x"], "y": r["sample2_y"]},
                "created_at": r["created_at"],
            }
            for r in rows
        ]


# ---------------------------------------------------------------------------
# 分组
# ---------------------------------------------------------------------------


def compute_grouping(db: Database, batch_id: int) -> dict[str, Any]:
    with db.read() as conn:
        _batch_or_404(conn, batch_id)
        sheets = _load_waiting_sheets(conn, batch_id)
        slots = _load_open_slots(conn, batch_id)
        min_slots, groups, unassignable = grouping(sheets, slots)
        return {
            "batch_id": batch_id,
            "waiting_sheet_count": len(sheets),
            "open_slot_count": len(slots),
            "min_slots": min_slots,
            "feasible": min_slots is not None,
            "groups": [
                {
                    "slot_no": slot.slot_no,
                    "slot_id": slot.id,
                    "sheet_count": len(sheet_nos),
                    "sheet_nos": sheet_nos,
                }
                for slot, sheet_nos in groups
            ],
            "unassignable_sheet_nos": unassignable,
        }


# ---------------------------------------------------------------------------
# 领印
# ---------------------------------------------------------------------------


def create_claim(
    db: Database,
    batch_id: int,
    slot_no: int,
    sheet_nos: list[str],
    retests: Iterable[RetestIn] = (),
) -> dict[str, Any]:
    """领印一挡一组纸。

    顺序：
    1. 随附复测先独立事务落库（未领挡位才可复测）。
    2. 领印在一个 IMMEDIATE 事务内校验并写入，防止并发重复领挡。
    """
    apply_retests(db, batch_id, retests)

    with db.write_tx() as conn:
        _batch_or_404(conn, batch_id)
        slot = _slot_or_404(conn, batch_id, slot_no)
        if slot["status"] != "open":
            raise ApiError(
                409,
                f"挡位 {slot_no} 已被领取，每挡只领一次",
                {"slot_no": slot_no, "status": slot["status"]},
            )

        slot_obj = _to_slot(slot)
        if not slot_obj.has_sample:
            raise ApiError(
                409, f"挡位 {slot_no} 还没有校样坐标，无法合挡", {"slot_no": slot_no}
            )

        sheet_rows: list[sqlite3.Row] = []
        missing: list[str] = []
        for sheet_no in sheet_nos:
            row = _sheet_row(conn, batch_id, sheet_no)
            if row is None:
                missing.append(sheet_no)
            else:
                sheet_rows.append(row)
        if missing:
            raise ApiError(404, "以下纸号不在本批次", {"sheet_nos": missing})

        not_waiting = [r["sheet_no"] for r in sheet_rows if r["status"] != "waiting"]
        if not_waiting:
            raise ApiError(
                409,
                "以下纸已不处于待印状态，不能领印",
                {"not_waiting_sheet_nos": not_waiting},
            )

        not_fitting = [
            r["sheet_no"] for r in sheet_rows if not fits(_to_sheet(r), slot_obj)
        ]
        if not_fitting:
            raise ApiError(
                409,
                "以下纸与该挡位校样不合挡（两处十字横纵偏差须均在容差内）",
                {"not_fitting_sheet_nos": not_fitting},
            )

        waiting = _load_waiting_sheets(conn, batch_id)
        open_slots = _load_open_slots(conn, batch_id)
        min_before = cover_size(waiting, open_slots)
        if min_before is None:
            raise ApiError(
                409,
                "领印前已有纸没有可用挡位，无法核算最少挡数",
                {"unassignable_sheet_nos": _unassignable_sheet_nos(waiting, open_slots)},
            )

        claimed_ids = {r["id"] for r in sheet_rows}
        remaining = [s for s in waiting if s.id not in claimed_ids]
        remaining_slots = [s for s in open_slots if s.id != slot_obj.id]
        remaining_min = cover_size(remaining, remaining_slots)
        if remaining_min != min_before - 1:
            raise ApiError(
                409,
                "领走这挡后余纸无法用剩余挡位排完，合计会超过领印前的最少挡数",
                {
                    "min_slots_before": min_before,
                    "remaining_min_slots": remaining_min,
                    "required_remaining_min_slots": min_before - 1,
                    "unassignable_sheet_nos": (
                        _unassignable_sheet_nos(remaining, remaining_slots)
                        if remaining_min is None
                        else []
                    ),
                },
            )

        now = utcnow()
        claim_id = conn.execute(
            """INSERT INTO claims
               (batch_id, slot_id, status, min_slots_before, sheet_count, created_at)
               VALUES (?, ?, 'claimed', ?, ?, ?)""",
            (batch_id, slot_obj.id, min_before, len(sheet_rows), now),
        ).lastrowid
        for row in sheet_rows:
            conn.execute(
                "UPDATE sheets SET status = 'printing', claimed_slot_id = ? WHERE id = ?",
                (slot_obj.id, row["id"]),
            )
            conn.execute(
                "INSERT INTO claim_sheets (claim_id, sheet_id) VALUES (?, ?)",
                (claim_id, row["id"]),
            )
        conn.execute(
            "UPDATE slots SET status = 'claimed' WHERE id = ?", (slot_obj.id,)
        )
        return _claim_body(conn, claim_id, remaining_min, len(remaining))


def _claim_body(
    conn: sqlite3.Connection,
    claim_id: int,
    remaining_min: int | None = None,
    remaining_count: int | None = None,
) -> dict[str, Any]:
    claim = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
    slot = conn.execute(
        "SELECT * FROM slots WHERE id = ?", (claim["slot_id"],)
    ).fetchone()
    sheet_nos = [
        r["sheet_no"]
        for r in conn.execute(
            """SELECT s.sheet_no FROM claim_sheets cs
               JOIN sheets s ON s.id = cs.sheet_id
               WHERE cs.claim_id = ? ORDER BY s.sheet_no""",
            (claim_id,),
        ).fetchall()
    ]
    body = {
        "id": claim["id"],
        "batch_id": claim["batch_id"],
        "slot_no": slot["slot_no"],
        "slot_id": claim["slot_id"],
        "status": claim["status"],
        "sheet_nos": sheet_nos,
        "sheet_count": claim["sheet_count"],
        "min_slots_before": claim["min_slots_before"],
        "created_at": claim["created_at"],
        "returned_at": claim["returned_at"],
    }
    if remaining_min is not None:
        body["remaining_min_slots"] = remaining_min
        body["remaining_sheet_count"] = remaining_count
    return body


def list_claims(
    db: Database, batch_id: int, status: str | None = None
) -> list[dict[str, Any]]:
    with db.read() as conn:
        _batch_or_404(conn, batch_id)
        if status is None:
            rows = conn.execute(
                "SELECT id FROM claims WHERE batch_id = ? ORDER BY id", (batch_id,)
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id FROM claims WHERE batch_id = ? AND status = ? ORDER BY id",
                (batch_id, status),
            ).fetchall()
        return [_claim_body(conn, r["id"]) for r in rows]


def get_claim(db: Database, claim_id: int) -> dict[str, Any]:
    with db.read() as conn:
        if conn.execute("SELECT 1 FROM claims WHERE id = ?", (claim_id,)).fetchone() is None:
            raise ApiError(404, f"领印单 {claim_id} 不存在")
        return _claim_body(conn, claim_id)


def return_claim(db: Database, claim_id: int) -> dict[str, Any]:
    with db.write_tx() as conn:
        claim = conn.execute("SELECT * FROM claims WHERE id = ?", (claim_id,)).fetchone()
        if claim is None:
            raise ApiError(404, f"领印单 {claim_id} 不存在")
        if claim["status"] == "returned":
            raise ApiError(409, f"领印单 {claim_id} 已退回", {"claim_id": claim_id})

        conn.execute(
            "UPDATE claims SET status = 'returned', returned_at = ? WHERE id = ?",
            (utcnow(), claim_id),
        )
        # 只释放这张单实际领着、且仍处于已领状态的纸与挡，避免误伤后续单据。
        conn.execute(
            """UPDATE sheets SET status = 'waiting', claimed_slot_id = NULL
               WHERE claimed_slot_id = ? AND status = 'printing'
                 AND id IN (SELECT sheet_id FROM claim_sheets WHERE claim_id = ?)""",
            (claim["slot_id"], claim_id),
        )
        still_used = conn.execute(
            "SELECT COUNT(*) AS n FROM sheets WHERE claimed_slot_id = ? AND status = 'printing'",
            (claim["slot_id"],),
        ).fetchone()["n"]
        if still_used == 0:
            conn.execute(
                "UPDATE slots SET status = 'open' WHERE id = ?", (claim["slot_id"],)
            )
        return _claim_body(conn, claim_id)
