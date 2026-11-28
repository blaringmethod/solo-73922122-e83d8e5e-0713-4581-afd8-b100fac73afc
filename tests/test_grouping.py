"""核心算法单测：合挡判定与最少挡位分组。"""

from __future__ import annotations

from app.grouping import Sheet, Slot, cover_size, fits, grouping, minimum_cover


def sheet(sheet_no: str, m1: tuple[int, int], m2: tuple[int, int], tol: int = 2) -> Sheet:
    return Sheet(
        id=hash(sheet_no) & 0x7FFFFFFF,
        sheet_no=sheet_no,
        tolerance=tol,
        mark1_x=m1[0],
        mark1_y=m1[1],
        mark2_x=m2[0],
        mark2_y=m2[1],
    )


def slot(slot_no: int, s1: tuple[int, int], s2: tuple[int, int]) -> Slot:
    return Slot(
        id=slot_no * 100,
        slot_no=slot_no,
        sample1_x=s1[0],
        sample1_y=s1[1],
        sample2_x=s2[0],
        sample2_y=s2[1],
    )


def test_fits_requires_all_four_deviations_within_tolerance():
    s = sheet("A", (100, 50), (300, 90), tol=2)
    assert fits(s, slot(1, (102, 48), (298, 92)))
    # 只差一处超容差
    assert not fits(s, slot(2, (103, 50), (300, 90)))
    assert not fits(s, slot(3, (100, 53), (300, 90)))
    assert not fits(s, slot(4, (100, 50), (303, 90)))
    assert not fits(s, slot(5, (100, 50), (300, 87)))


def test_slot_without_sample_never_fits():
    s = sheet("A", (100, 50), (300, 90))
    empty = Slot(1, 1, None, None, None, None)
    assert not fits(s, empty)


def test_minimum_cover_picks_fewest_slots():
    sheets = [
        sheet("A", (100, 50), (300, 90)),
        sheet("B", (101, 51), (301, 91)),
        sheet("C", (500, 50), (700, 90)),
    ]
    slots = [
        slot(1, (100, 50), (300, 90)),
        slot(2, (500, 50), (700, 90)),
        slot(3, (100, 50), (300, 90)),  # 与 1 重复，不该选
    ]
    cover = minimum_cover(sheets, slots)
    assert cover is not None
    assert [s.slot_no for s in cover] == [1, 2]


def test_minimum_cover_returns_none_if_any_sheet_has_no_slot():
    sheets = [sheet("A", (100, 50), (300, 90)), sheet("Z", (0, 0), (0, 0))]
    slots = [slot(1, (100, 50), (300, 90))]
    assert minimum_cover(sheets, slots) is None
    _, groups, unassignable = grouping(sheets, slots)
    assert groups == []
    assert unassignable == ["Z"]


def test_minimum_cover_empty_sheets():
    assert minimum_cover([], [slot(1, (0, 0), (0, 0))]) == ()
    assert cover_size([], []) == 0


def test_grouping_balances_and_is_deterministic():
    sheets = [sheet(f"S{i}", (100, 50), (300, 90)) for i in range(4)]
    slots = [slot(1, (100, 50), (300, 90)), slot(2, (100, 50), (300, 90))]
    n, groups, unassignable = grouping(sheets, slots)
    assert n == 1  # 最少挡数：一挡即可盖住全部
    assert unassignable == []
    # 只选第 1 挡，全部纸归入
    assert [g[0].slot_no for g in groups] == [1]
    assert len(groups[0][1]) == 4

    # 若两张纸只能分别由两个挡位覆盖，则最少 2 挡
    sheets2 = [sheet("A", (100, 50), (300, 90)), sheet("B", (900, 50), (700, 90))]
    slots2 = [slot(1, (100, 50), (300, 90)), slot(2, (900, 50), (700, 90))]
    n2, groups2, _ = grouping(sheets2, slots2)
    assert n2 == 2
    assert {g[0].slot_no: g[1] for g in groups2} == {1: ["A"], 2: ["B"]}
