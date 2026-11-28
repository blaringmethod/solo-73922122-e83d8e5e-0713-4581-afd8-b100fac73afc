"""FastAPI 入口：双色版画补印。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from . import service
from .db import Database
from .errors import ApiError
from .schemas import (
    BatchCreate,
    ClaimRequest,
    GroupingRequest,
    RetestIn,
    SheetCreate,
    SheetOut,
    SlotCreate,
    SlotOut,
)

DEFAULT_DB_PATH = "data/print.sqlite3"
MAX_SHEETS = service.MAX_SHEETS_PER_BATCH
MAX_SLOTS = service.MAX_SLOTS_PER_BATCH


def create_app(db_path: str | Path | None = None) -> FastAPI:
    database = Database(db_path or os.environ.get("PRINT_DB_PATH", DEFAULT_DB_PATH))
    database.init()

    app = FastAPI(
        title="双色版画补印 API",
        version="1.0.0",
        description=(
            "补第二色前的排挡与领印服务。\n\n"
            "**合挡规则**：一张纸两个底色十字的横、纵坐标，与某个挡位校样的对应坐标偏差"
            "四处都 ≤ 该纸容差（整数毫米）才合挡。\n\n"
            "**分组**：在未领挡位中求覆盖所有待印纸的最少挡位数；排不全时返回无挡可用的纸号。\n\n"
            "**复测**：未领挡位可复测；复测可直接提交，也可随分组查询或领印请求一并提交并落库。\n\n"
            f"**领印**：每挡只领一次；所领纸必须仍待印且与挡位合挡；领走后余纸必须能用剩余挡位排完，"
            "且合计仍等于领印前的最少挡数。领印单可退回，退回的纸和挡位恢复可用。\n\n"
            f"**限制**：每批最多 {MAX_SHEETS} 张纸、{MAX_SLOTS} 个挡位。"
        ),
        openapi_tags=[
            {"name": "批次", "description": "建立批次，查看纸/挡位统计"},
            {"name": "纸", "description": "录入每张纸两个底色十字坐标与容差"},
            {"name": "挡位", "description": "录入挡位校样坐标、复测"},
            {"name": "分组", "description": "查询最少挡位分组"},
            {"name": "领印", "description": "领印、退回"},
        ],
    )
    app.state.db = database

    def db_dep(request: Request) -> Database:
        return request.app.state.db

    @app.exception_handler(ApiError)
    async def _api_error_handler(_request: Request, exc: ApiError) -> JSONResponse:
        body: dict = {"detail": exc.detail}
        if exc.extra is not None:
            body["extra"] = exc.extra
        return JSONResponse(status_code=exc.status_code, content=body)

    @app.get("/health", tags=["批次"])
    def health() -> dict:
        return {"status": "ok"}

    # ------------------------------------------------------------------
    # 批次
    # ------------------------------------------------------------------

    @app.post("/batches", status_code=201, tags=["批次"])
    def create_batch(payload: BatchCreate, db: Database = Depends(db_dep)) -> dict:
        return service.create_batch(db, payload.name)

    @app.get("/batches", tags=["批次"])
    def list_batches(db: Database = Depends(db_dep)) -> list[dict]:
        return service.list_batches(db)

    @app.get("/batches/{batch_id}", tags=["批次"])
    def get_batch(batch_id: int, db: Database = Depends(db_dep)) -> dict:
        return service.get_batch(db, batch_id)

    # ------------------------------------------------------------------
    # 纸
    # ------------------------------------------------------------------

    @app.post(
        "/batches/{batch_id}/sheets", status_code=201, tags=["纸"], response_model=SheetOut
    )
    def add_sheet(
        batch_id: int, payload: SheetCreate, db: Database = Depends(db_dep)
    ) -> dict:
        return service.add_sheet(db, batch_id, payload)

    @app.post(
        "/batches/{batch_id}/sheets/bulk",
        status_code=201,
        tags=["纸"],
        response_model=list[SheetOut],
    )
    def add_sheets_bulk(
        batch_id: int, payload: list[SheetCreate], db: Database = Depends(db_dep)
    ) -> list[dict]:
        return service.add_sheets_bulk(db, batch_id, payload)

    @app.get(
        "/batches/{batch_id}/sheets", tags=["纸"], response_model=list[SheetOut]
    )
    def list_sheets(
        batch_id: int,
        status: Literal["waiting", "printing"] | None = None,
        db: Database = Depends(db_dep),
    ) -> list[dict]:
        return service.list_sheets(db, batch_id, status)

    # ------------------------------------------------------------------
    # 挡位与复测
    # ------------------------------------------------------------------

    @app.post(
        "/batches/{batch_id}/slots", status_code=201, tags=["挡位"], response_model=SlotOut
    )
    def add_slot(
        batch_id: int, payload: SlotCreate, db: Database = Depends(db_dep)
    ) -> dict:
        return service.add_slot(db, batch_id, payload)

    @app.get(
        "/batches/{batch_id}/slots", tags=["挡位"], response_model=list[SlotOut]
    )
    def list_slots(
        batch_id: int,
        status: Literal["open", "claimed"] | None = None,
        db: Database = Depends(db_dep),
    ) -> list[dict]:
        return service.list_slots(db, batch_id, status)

    @app.post(
        "/batches/{batch_id}/slots/retest", tags=["挡位"], response_model=SlotOut
    )
    def retest_slot(
        batch_id: int, payload: RetestIn, db: Database = Depends(db_dep)
    ) -> dict:
        """复测一个未领挡位；新校样坐标立即落库。"""
        return service.retest_slot(db, batch_id, payload)

    @app.get("/batches/{batch_id}/retests", tags=["挡位"])
    def list_retests(batch_id: int, db: Database = Depends(db_dep)) -> list[dict]:
        return service.list_retests(db, batch_id)

    # ------------------------------------------------------------------
    # 分组
    # ------------------------------------------------------------------

    @app.get("/batches/{batch_id}/grouping", tags=["分组"])
    def get_grouping(batch_id: int, db: Database = Depends(db_dep)) -> dict:
        """按当前已落库的校样坐标查询待印纸的最少挡位分组。"""
        return service.compute_grouping(db, batch_id)

    @app.post("/batches/{batch_id}/grouping", tags=["分组"])
    def post_grouping(
        batch_id: int, payload: GroupingRequest, db: Database = Depends(db_dep)
    ) -> dict:
        """先落库随附的未领挡位复测，再查询分组。"""
        service.apply_retests(db, batch_id, payload.retests)
        return service.compute_grouping(db, batch_id)

    # ------------------------------------------------------------------
    # 领印
    # ------------------------------------------------------------------

    @app.post("/batches/{batch_id}/claims", status_code=201, tags=["领印"])
    def create_claim(
        batch_id: int, payload: ClaimRequest, db: Database = Depends(db_dep)
    ) -> dict:
        """机手凭挡位和纸号领一组。随附复测先落库，再核算并领印。"""
        return service.create_claim(
            db, batch_id, payload.slot_no, payload.sheet_nos, payload.retests
        )

    @app.get("/batches/{batch_id}/claims", tags=["领印"])
    def list_claims(
        batch_id: int,
        status: Literal["claimed", "returned"] | None = None,
        db: Database = Depends(db_dep),
    ) -> list[dict]:
        return service.list_claims(db, batch_id, status)

    @app.get("/claims/{claim_id}", tags=["领印"])
    def get_claim(claim_id: int, db: Database = Depends(db_dep)) -> dict:
        return service.get_claim(db, claim_id)

    @app.post("/claims/{claim_id}/return", tags=["领印"])
    def return_claim(claim_id: int, db: Database = Depends(db_dep)) -> dict:
        """退回领印单：纸回到待印、挡位回到未领，退回单不占纸也不占挡。"""
        return service.return_claim(db, claim_id)

    return app


app = create_app()
