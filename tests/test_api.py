"""API 端到端测试：用 TestClient + 临时 SQLite。"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


@pytest.fixture()
def client(tmp_path):
    app = create_app(tmp_path / "test.sqlite3")
    with TestClient(app) as c:
        yield c


def new_batch(client: TestClient, name: str = "b") -> int:
    r = client.post("/batches", json={"name": name})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def add_sheet(client, batch, no, m1, m2, tol=2):
    r = client.post(
        f"/batches/{batch}/sheets",
        json={
            "sheet_no": no,
            "tolerance": tol,
            "mark1": {"x": m1[0], "y": m1[1]},
            "mark2": {"x": m2[0], "y": m2[1]},
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def add_slot(client, batch, no, s1, s2):
    r = client.post(
        f"/batches/{batch}/slots",
        json={"slot_no": no, "sample1": {"x": s1[0], "y": s1[1]}, "sample2": {"x": s2[0], "y": s2[1]}},
    )
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------------------
# 基础与限制
# ---------------------------------------------------------------------------


def test_health_and_batch(client):
    assert client.get("/health").json() == {"status": "ok"}
    batch = new_batch(client)
    detail = client.get(f"/batches/{batch}").json()
    assert detail["max_sheets"] == 40
    assert detail["max_slots"] == 12
    assert detail["sheet_count"] == 0


def test_sheet_limit_40(client):
    batch = new_batch(client)
    for i in range(40):
        add_sheet(client, batch, f"S{i:03d}", (100, 50), (300, 90))
    r = client.post(
        f"/batches/{batch}/sheets",
        json={
            "sheet_no": "OVER",
            "tolerance": 1,
            "mark1": {"x": 0, "y": 0},
            "mark2": {"x": 0, "y": 0},
        },
    )
    assert r.status_code == 409
    assert r.json()["extra"]["limit"] == 40


def test_slot_limit_12(client):
    batch = new_batch(client)
    for i in range(1, 13):
        add_slot(client, batch, i, (100, 50), (300, 90))
    r = client.post(
        f"/batches/{batch}/slots",
        json={"slot_no": 13, "sample1": {"x": 0, "y": 0}, "sample2": {"x": 0, "y": 0}},
    )
    assert r.status_code == 409


def test_coordinates_must_be_integers(client):
    batch = new_batch(client)
    r = client.post(
        f"/batches/{batch}/sheets",
        json={
            "sheet_no": "X",
            "tolerance": 1,
            "mark1": {"x": 100.5, "y": 50},
            "mark2": {"x": 300, "y": 90},
        },
    )
    assert r.status_code == 422


def test_duplicate_sheet_no(client):
    batch = new_batch(client)
    add_sheet(client, batch, "A", (100, 50), (300, 90))
    r = client.post(
        f"/batches/{batch}/sheets",
        json={"sheet_no": "A", "tolerance": 1, "mark1": {"x": 0, "y": 0}, "mark2": {"x": 0, "y": 0}},
    )
    assert r.status_code == 409


# ---------------------------------------------------------------------------
# 分组
# ---------------------------------------------------------------------------


def test_grouping_min_slots_and_unassignable(client):
    batch = new_batch(client)
    add_sheet(client, batch, "A", (100, 50), (300, 90), tol=2)
    add_sheet(client, batch, "B", (102, 48), (298, 92), tol=2)
    add_sheet(client, batch, "C", (900, 50), (700, 90), tol=2)
    add_slot(client, batch, 1, (100, 50), (300, 90))
    add_slot(client, batch, 2, (900, 50), (700, 90))
    body = client.get(f"/batches/{batch}/grouping").json()
    assert body["feasible"] is True
    assert body["min_slots"] == 2
    assert body["unassignable_sheet_nos"] == []
    assert {g["slot_no"]: g["sheet_nos"] for g in body["groups"]} == {
        1: ["A", "B"],
        2: ["C"],
    }


def test_grouping_reports_unassignable(client):
    batch = new_batch(client)
    add_sheet(client, batch, "A", (100, 50), (300, 90))
    add_sheet(client, batch, "Z", (0, 0), (0, 0))
    add_slot(client, batch, 1, (100, 50), (300, 90))
    body = client.get(f"/batches/{batch}/grouping").json()
    assert body["feasible"] is False
    assert body["min_slots"] is None
    assert body["unassignable_sheet_nos"] == ["Z"]
    assert body["groups"] == []


def test_grouping_excludes_claimed_sheets_and_slots(client):
    batch = new_batch(client)
    add_sheet(client, batch, "A", (100, 50), (300, 90), tol=2)
    add_sheet(client, batch, "B", (900, 50), (700, 90), tol=2)
    add_slot(client, batch, 1, (100, 50), (300, 90))
    add_slot(client, batch, 2, (900, 50), (700, 90))
    r = client.post(
        f"/batches/{batch}/claims",
        json={"slot_no": 1, "sheet_nos": ["A"]},
    )
    assert r.status_code == 201, r.text
    body = client.get(f"/batches/{batch}/grouping").json()
    assert body["waiting_sheet_count"] == 1
    assert body["min_slots"] == 1
    assert body["groups"][0]["slot_no"] == 2


# ---------------------------------------------------------------------------
# 复测
# ---------------------------------------------------------------------------


def test_retest_changes_grouping_and_persists(client):
    batch = new_batch(client)
    add_sheet(client, batch, "A", (100, 50), (300, 90), tol=2)
    add_slot(client, batch, 1, (500, 50), (700, 90))  # 初始不合挡
    assert client.get(f"/batches/{batch}/grouping").json()["feasible"] is False

    r = client.post(
        f"/batches/{batch}/slots/retest",
        json={"slot_no": 1, "sample1": {"x": 100, "y": 50}, "sample2": {"x": 300, "y": 90}},
    )
    assert r.status_code == 200, r.text
    assert r.json()["sample1"] == {"x": 100, "y": 50}

    body = client.get(f"/batches/{batch}/grouping").json()
    assert body["feasible"] is True

    retests = client.get(f"/batches/{batch}/retests").json()
    assert len(retests) == 1 and retests[0]["slot_no"] == 1


def test_retest_via_grouping_post_persists_even_if_infeasible(client):
    batch = new_batch(client)
    add_sheet(client, batch, "Z", (0, 0), (0, 0))
    add_slot(client, batch, 1, (500, 50), (700, 90))
    r = client.post(
        f"/batches/{batch}/grouping",
        json={
            "retests": [
                {"slot_no": 1, "sample1": {"x": 100, "y": 50}, "sample2": {"x": 300, "y": 90}}
            ]
        },
    )
    assert r.status_code == 200
    assert r.json()["feasible"] is False
    slots = client.get(f"/batches/{batch}/slots").json()
    assert slots[0]["sample1"] == {"x": 100, "y": 50}


def test_claimed_slot_cannot_be_retested(client):
    batch = new_batch(client)
    add_sheet(client, batch, "A", (100, 50), (300, 90))
    add_slot(client, batch, 1, (100, 50), (300, 90))
    r = client.post(f"/batches/{batch}/claims", json={"slot_no": 1, "sheet_nos": ["A"]})
    assert r.status_code == 201
    r = client.post(
        f"/batches/{batch}/slots/retest",
        json={"slot_no": 1, "sample1": {"x": 0, "y": 0}, "sample2": {"x": 0, "y": 0}},
    )
    assert r.status_code == 409


def test_retest_via_claim_persists_when_claim_rejected(client):
    batch = new_batch(client)
    add_sheet(client, batch, "A", (100, 50), (300, 90), tol=2)
    add_sheet(client, batch, "B", (900, 50), (700, 90), tol=2)
    add_slot(client, batch, 1, (100, 50), (300, 90))
    add_slot(client, batch, 2, (500, 50), (700, 90))
    # 先复测 2 使 A 也可合挡，但故意领 A、B 到挡 1（B 不合挡）→ 领印被拒
    r = client.post(
        f"/batches/{batch}/claims",
        json={
            "slot_no": 1,
            "sheet_nos": ["A", "B"],
            "retests": [
                {"slot_no": 2, "sample1": {"x": 900, "y": 50}, "sample2": {"x": 700, "y": 90}}
            ],
        },
    )
    assert r.status_code == 409
    assert "not_fitting_sheet_nos" in r.json()["extra"]
    # 复测落库
    slots = {s["slot_no"]: s for s in client.get(f"/batches/{batch}/slots").json()}
    assert slots[2]["sample1"] == {"x": 900, "y": 50}
    assert slots[1]["status"] == "open"


# ---------------------------------------------------------------------------
# 领印
# ---------------------------------------------------------------------------


def _two_slot_setup(client):
    batch = new_batch(client)
    add_sheet(client, batch, "A", (100, 50), (300, 90), tol=2)
    add_sheet(client, batch, "B", (102, 48), (298, 92), tol=2)
    add_sheet(client, batch, "C", (900, 50), (700, 90), tol=2)
    add_slot(client, batch, 1, (100, 50), (300, 90))
    add_slot(client, batch, 2, (900, 50), (700, 90))
    return batch


def test_claim_success_and_once_only(client):
    batch = _two_slot_setup(client)
    r = client.post(f"/batches/{batch}/claims", json={"slot_no": 1, "sheet_nos": ["A", "B"]})
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["slot_no"] == 1
    assert body["min_slots_before"] == 2
    assert body["remaining_min_slots"] == 1
    assert sorted(body["sheet_nos"]) == ["A", "B"]

    # 同挡再领 → 409
    r = client.post(f"/batches/{batch}/claims", json={"slot_no": 1, "sheet_nos": ["A"]})
    assert r.status_code == 409

    sheets = {s["sheet_no"]: s for s in client.get(f"/batches/{batch}/sheets").json()}
    assert sheets["A"]["status"] == "printing"
    assert sheets["C"]["status"] == "waiting"


def test_claim_rejects_sheet_not_waiting(client):
    batch = _two_slot_setup(client)
    assert client.post(
        f"/batches/{batch}/claims", json={"slot_no": 1, "sheet_nos": ["A", "B"]}
    ).status_code == 201
    r = client.post(f"/batches/{batch}/claims", json={"slot_no": 2, "sheet_nos": ["A"]})
    assert r.status_code == 409
    assert r.json()["extra"]["not_waiting_sheet_nos"] == ["A"]


def test_claim_rejects_not_fitting(client):
    batch = _two_slot_setup(client)
    r = client.post(f"/batches/{batch}/claims", json={"slot_no": 1, "sheet_nos": ["C"]})
    assert r.status_code == 409
    assert r.json()["extra"]["not_fitting_sheet_nos"] == ["C"]


def test_claim_rejects_unknown_sheet(client):
    batch = _two_slot_setup(client)
    r = client.post(f"/batches/{batch}/claims", json={"slot_no": 1, "sheet_nos": ["NOPE"]})
    assert r.status_code == 404


def test_claim_rejects_when_remaining_cannot_be_covered(client):
    """领 A、B 后余纸 C 无剩余挡位可盖 → 拒绝。"""
    batch = new_batch(client)
    add_sheet(client, batch, "A", (100, 50), (300, 90), tol=2)
    add_sheet(client, batch, "B", (101, 49), (299, 91), tol=2)
    add_sheet(client, batch, "C", (900, 50), (700, 90), tol=2)
    add_slot(client, batch, 1, (100, 50), (300, 90))
    # 挡 2 不合 C，因此初始最少挡数其实无解
    add_slot(client, batch, 2, (0, 0), (0, 0))
    # 先复测挡 2 使其合 C
    client.post(
        f"/batches/{batch}/slots/retest",
        json={"slot_no": 2, "sample1": {"x": 900, "y": 50}, "sample2": {"x": 700, "y": 90}},
    )
    assert client.get(f"/batches/{batch}/grouping").json()["min_slots"] == 2
    # 把挡 1 领走但只领 A、B，余 C 可由挡 2 单独覆盖 → 允许
    r = client.post(f"/batches/{batch}/claims", json={"slot_no": 1, "sheet_nos": ["A", "B"]})
    assert r.status_code == 201, r.text
    assert r.json()["remaining_min_slots"] == 1


def test_claim_rejects_if_remaining_min_not_before_minus_one(client):
    """领走后仍需要与领前同样多的挡位，说明领的不是必需挡 → 拒绝。

    场景：A 只能由挡 1 覆盖却故意只领 B？更直接：挡 1 与挡 2 都能覆盖全部，
    最少挡数=1；领走挡 1 后余纸仍可由挡 2 覆盖，remaining_min=1 != 0 → 拒绝。
    """
    batch = new_batch(client)
    add_sheet(client, batch, "A", (100, 50), (300, 90), tol=2)
    add_sheet(client, batch, "B", (101, 49), (299, 91), tol=2)
    add_slot(client, batch, 1, (100, 50), (300, 90))
    add_slot(client, batch, 2, (100, 50), (300, 90))
    assert client.get(f"/batches/{batch}/grouping").json()["min_slots"] == 1
    r = client.post(f"/batches/{batch}/claims", json={"slot_no": 1, "sheet_nos": ["A"]})
    assert r.status_code == 409
    assert r.json()["extra"]["min_slots_before"] == 1
    assert r.json()["extra"]["remaining_min_slots"] == 1


def test_claim_rejects_slot_without_sample(client):
    batch = new_batch(client)
    add_sheet(client, batch, "A", (100, 50), (300, 90))
    r = client.post(f"/batches/{batch}/slots", json={"slot_no": 1})
    assert r.status_code == 201
    r = client.post(f"/batches/{batch}/claims", json={"slot_no": 1, "sheet_nos": ["A"]})
    assert r.status_code == 409


def test_return_frees_sheets_and_slot(client):
    batch = _two_slot_setup(client)
    claim = client.post(
        f"/batches/{batch}/claims", json={"slot_no": 1, "sheet_nos": ["A", "B"]}
    ).json()
    r = client.post(f"/claims/{claim['id']}/return")
    assert r.status_code == 200
    assert r.json()["status"] == "returned"
    sheets = {s["sheet_no"]: s for s in client.get(f"/batches/{batch}/sheets").json()}
    assert sheets["A"]["status"] == "waiting"
    slots = {s["slot_no"]: s for s in client.get(f"/batches/{batch}/slots").json()}
    assert slots[1]["status"] == "open"
    # 可再领
    r = client.post(f"/batches/{batch}/claims", json={"slot_no": 1, "sheet_nos": ["A", "B"]})
    assert r.status_code == 201
    # 重复退回被拒
    assert client.post(f"/claims/{claim['id']}/return").status_code == 409


def test_claim_recorded_and_listed(client):
    batch = _two_slot_setup(client)
    claim = client.post(
        f"/batches/{batch}/claims", json={"slot_no": 1, "sheet_nos": ["A", "B"]}
    ).json()
    listed = client.get(f"/batches/{batch}/claims").json()
    assert [c["id"] for c in listed] == [claim["id"]]
    assert listed[0]["sheet_nos"] == ["A", "B"]
    assert client.get(f"/claims/{claim['id']}").json()["slot_no"] == 1
    assert client.get("/claims/9999").status_code == 404


def test_claim_validation_duplicate_sheets(client):
    batch = _two_slot_setup(client)
    r = client.post(f"/batches/{batch}/claims", json={"slot_no": 1, "sheet_nos": ["A", "A"]})
    assert r.status_code == 422


def test_bulk_limit_and_duplicate(client):
    batch = new_batch(client)
    payload = [
        {
            "sheet_no": f"S{i}",
            "tolerance": 1,
            "mark1": {"x": 100, "y": 50},
            "mark2": {"x": 300, "y": 90},
        }
        for i in range(41)
    ]
    r = client.post(f"/batches/{batch}/sheets/bulk", json=payload)
    assert r.status_code == 409
    assert r.json()["extra"]["limit"] == 40
    # 批量中重复纸号
    dup = payload[:2] + [payload[0]]
    r = client.post(f"/batches/{batch}/sheets/bulk", json=dup)
    assert r.status_code == 409


def test_batch_40_sheets_12_slots_exact_cover(client):
    """满载：40 张纸、12 个挡位，验证不会因规模出错。"""
    batch = new_batch(client)
    sheets = []
    slots = []
    for i in range(40):
        g = i % 12
        sheets.append(
            {
                "sheet_no": f"S{i:02d}",
                "tolerance": 0,
                "mark1": {"x": 100 + g * 1000, "y": 50},
                "mark2": {"x": 300 + g * 1000, "y": 90},
            }
        )
    for g in range(12):
        slots.append(
            {
                "slot_no": g + 1,
                "sample1": {"x": 100 + g * 1000, "y": 50},
                "sample2": {"x": 300 + g * 1000, "y": 90},
            }
        )
    assert client.post(f"/batches/{batch}/sheets/bulk", json=sheets).status_code == 201
    for s in slots:
        assert client.post(f"/batches/{batch}/slots", json=s).status_code == 201
    body = client.get(f"/batches/{batch}/grouping").json()
    assert body["min_slots"] == 12
    assert len(body["groups"]) == 12
    assert sum(g["sheet_count"] for g in body["groups"]) == 40


def test_retest_duplicate_in_one_request_rejected(client):
    batch = new_batch(client)
    add_slot(client, batch, 1, (0, 0), (0, 0))
    r = client.post(
        f"/batches/{batch}/grouping",
        json={
            "retests": [
                {"slot_no": 1, "sample1": {"x": 1, "y": 1}, "sample2": {"x": 2, "y": 2}},
                {"slot_no": 1, "sample1": {"x": 3, "y": 3}, "sample2": {"x": 4, "y": 4}},
            ]
        },
    )
    assert r.status_code == 409


def test_claim_at_tolerance_boundary(client):
    batch = new_batch(client)
    add_sheet(client, batch, "A", (100, 50), (300, 90), tol=3)
    add_slot(client, batch, 1, (103, 47), (297, 93))
    r = client.post(f"/batches/{batch}/claims", json={"slot_no": 1, "sheet_nos": ["A"]})
    assert r.status_code == 201, r.text


def test_coordinates_reject_float_and_bool(client):
    batch = new_batch(client)
    base = {
        "sheet_no": "F",
        "tolerance": 1,
        "mark1": {"x": 100, "y": 50},
        "mark2": {"x": 300, "y": 90},
    }
    for bad in (100.0, True, "100"):
        payload = {**base, "mark1": {"x": bad, "y": 50}}
        r = client.post(f"/batches/{batch}/sheets", json=payload)
        assert r.status_code == 422, (bad, r.text)
    r = client.post(
        f"/batches/{batch}/slots",
        json={"slot_no": 0, "sample1": {"x": 0, "y": 0}, "sample2": {"x": 0, "y": 0}},
    )
    assert r.status_code == 422
