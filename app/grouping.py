"""合挡与最少挡位计算（纯函数，便于单测）。

合挡规则：纸张两个底色十字的横、纵坐标与挡位校样对应坐标的偏差，
四处全部不超过该纸的容差（整数毫米）才合挡。

最少挡位：每挡可容纳任意多张合挡的纸，因此是集合覆盖问题。
一批最多 12 个挡位，直接枚举 2^12 个子集即可精确求最少挡数，
不会退化成贪心近似。
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import combinations


@dataclass(frozen=True)
class Sheet:
    id: int
    sheet_no: str
    tolerance: int
    mark1_x: int
    mark1_y: int
    mark2_x: int
    mark2_y: int


@dataclass(frozen=True)
class Slot:
    id: int
    slot_no: int
    sample1_x: int | None
    sample1_y: int | None
    sample2_x: int | None
    sample2_y: int | None

    @property
    def has_sample(self) -> bool:
        return None not in (
            self.sample1_x,
            self.sample1_y,
            self.sample2_x,
            self.sample2_y,
        )


def fits(sheet: Sheet, slot: Slot) -> bool:
    """四处偏差都在容差内才合挡；挡位无校样坐标视为不可用。"""
    if not slot.has_sample:
        return False
    tol = sheet.tolerance
    return (
        abs(sheet.mark1_x - slot.sample1_x) <= tol
        and abs(sheet.mark1_y - slot.sample1_y) <= tol
        and abs(sheet.mark2_x - slot.sample2_x) <= tol
        and abs(sheet.mark2_y - slot.sample2_y) <= tol
    )


def build_fit_map(sheets: list[Sheet], slots: list[Slot]) -> dict[int, set[int]]:
    """slot_id -> 合挡的 sheet_id 集合。"""
    return {
        slot.id: {sheet.id for sheet in sheets if fits(sheet, slot)}
        for slot in slots
    }


def minimum_cover(
    sheets: list[Sheet], slots: list[Slot]
) -> tuple[Slot, ...] | None:
    """求覆盖全部纸的最少挡位组合。

    - 无待印纸：返回空元组。
    - 存在无任何挡位可用的纸：返回 None。
    - 否则返回按 slot_no 升序的最少挡位组合；同挡数时取挡位号字典序最小者。
    """
    if not sheets:
        return ()

    fit_map = build_fit_map(sheets, slots)
    all_sheet_ids = {sheet.id for sheet in sheets}
    for sheet in sheets:
        if not any(sheet.id in fit_map[slot.id] for slot in slots):
            return None

    # 只保留至少能盖住一张纸的挡位，并按挡位号排序以保证确定性。
    usable = sorted(
        (slot for slot in slots if fit_map[slot.id]),
        key=lambda s: s.slot_no,
    )
    for size in range(1, len(usable) + 1):
        for combo in combinations(usable, size):
            covered: set[int] = set()
            for slot in combo:
                covered |= fit_map[slot.id]
            if all_sheet_ids <= covered:
                return combo
    return None  # 理论上不会到达


def cover_size(sheets: list[Sheet], slots: list[Slot]) -> int | None:
    cover = minimum_cover(sheets, slots)
    return None if cover is None else len(cover)


def grouping(
    sheets: list[Sheet], slots: list[Slot]
) -> tuple[int | None, list[tuple[Slot, list[str]]], list[str]]:
    """返回 (最少挡数, [(挡位, 纸号列表)], 无挡可用的纸号列表)。

    在选中的最少挡位组合内，把每张纸分给当前负载最小（再按挡位号）的合挡挡位，
    使分组尽量均衡且结果确定。
    """
    cover = minimum_cover(sheets, slots)
    if cover is None:
        fit_map = build_fit_map(sheets, slots)
        no_slot = sorted(
            sheet.sheet_no
            for sheet in sheets
            if not any(sheet.id in fit_map[slot.id] for slot in slots)
        )
        return None, [], no_slot

    fit_map = build_fit_map(sheets, slots)
    cover_sorted = sorted(cover, key=lambda s: s.slot_no)
    assigned: dict[int, list[str]] = {slot.id: [] for slot in cover_sorted}
    for sheet in sorted(sheets, key=lambda s: s.sheet_no):
        candidates = [slot for slot in cover_sorted if sheet.id in fit_map[slot.id]]
        # 每张纸至少有一个合挡挡位，否则 minimum_cover 会返回 None。
        chosen = min(candidates, key=lambda s: (len(assigned[s.id]), s.slot_no))
        assigned[chosen.id].append(sheet.sheet_no)

    result = [
        (slot, sorted(assigned[slot.id], key=_sheet_sort_key))
        for slot in cover_sorted
        if assigned[slot.id]
    ]
    return len(cover_sorted), result, []


def _sheet_sort_key(sheet_no: str) -> tuple[int, str]:
    """纸号排序：纯数字按数值，其余按字符串，保证 S-2 在 S-10 之前。"""
    return (int(sheet_no), "") if sheet_no.isdigit() else (10**18, sheet_no)
