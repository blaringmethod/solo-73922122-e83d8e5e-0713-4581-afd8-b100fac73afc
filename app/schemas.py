"""请求 / 响应模型。

坐标一律为整数毫米；容差是非负整数毫米。
"""

from __future__ import annotations

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    field_validator,
    model_validator,
)


class Point(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: StrictInt
    y: StrictInt


class BatchCreate(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"example": {"name": "双色版画-第 7 批"}},
    )

    name: str = Field(min_length=1, max_length=120)


class SheetCreate(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "sheet_no": "S-001",
                "tolerance": 2,
                "mark1": {"x": 100, "y": 50},
                "mark2": {"x": 300, "y": 90},
            }
        },
    )

    sheet_no: str = Field(min_length=1, max_length=64)
    tolerance: StrictInt = Field(
        ge=0, description="容差，整数毫米；两处十字的横纵偏差都不得超过"
    )
    mark1: Point = Field(description="第一处底色十字坐标")
    mark2: Point = Field(description="第二处底色十字坐标")


class SheetOut(BaseModel):
    id: int
    batch_id: int
    sheet_no: str
    tolerance: StrictInt
    mark1: Point
    mark2: Point
    status: str
    claimed_slot_id: int | None
    created_at: str


class SlotCreate(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "slot_no": 1,
                "sample1": {"x": 101, "y": 49},
                "sample2": {"x": 299, "y": 92},
            }
        },
    )

    slot_no: StrictInt = Field(ge=1)
    sample1: Point | None = Field(default=None, description="挡位校样第一处十字坐标")
    sample2: Point | None = Field(default=None, description="挡位校样第二处十字坐标")

    @model_validator(mode="after")
    def _both_or_neither(self) -> "SlotCreate":
        if (self.sample1 is None) != (self.sample2 is None):
            raise ValueError("sample1 与 sample2 必须同时提供或同时留空")
        return self


class SlotOut(BaseModel):
    id: int
    batch_id: int
    slot_no: StrictInt
    sample1: Point | None
    sample2: Point | None
    status: str
    created_at: str


class RetestIn(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "slot_no": 1,
                "sample1": {"x": 100, "y": 50},
                "sample2": {"x": 300, "y": 90},
            }
        },
    )

    slot_no: StrictInt = Field(ge=1)
    sample1: Point
    sample2: Point


class GroupingRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "retests": [
                    {
                        "slot_no": 2,
                        "sample1": {"x": 100, "y": 50},
                        "sample2": {"x": 300, "y": 90},
                    }
                ]
            }
        },
    )

    retests: list[RetestIn] = Field(default_factory=list, max_length=12)


class ClaimRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "slot_no": 1,
                "sheet_nos": ["S-001", "S-002"],
                "retests": [],
            }
        },
    )

    slot_no: StrictInt = Field(ge=1)
    sheet_nos: list[str] = Field(min_length=1, max_length=40)
    retests: list[RetestIn] = Field(default_factory=list, max_length=12)

    @field_validator("sheet_nos")
    @classmethod
    def _unique_sheet_nos(cls, value: list[str]) -> list[str]:
        if any(not v for v in value):
            raise ValueError("纸号不能为空")
        if len(set(value)) != len(value):
            raise ValueError("同一张纸不能在一张领印单里重复出现")
        return value
