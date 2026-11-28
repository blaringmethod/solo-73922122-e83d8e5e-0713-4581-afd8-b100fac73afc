# 双色版画补印 API

补第二色前，版师把能共用纸挡的纸分到一起。本服务用 FastAPI + SQLite
管理批次、纸（两个底色十字坐标与容差）、挡位校样、复测、分组查询与领印单。

## 启动

```bash
docker compose up --build
```

服务监听 `http://localhost:8000`，交互文档在 <http://localhost:8000/docs>，
数据持久化在命名卷 `print-data` 的 `/data/print.sqlite3`。

本地不带 Docker 运行：

```bash
python3 -m pip install -r requirements-dev.txt
PRINT_DB_PATH=./data/print.sqlite3 uvicorn app.main:app --reload
```

## 业务规则

- **合挡**：一张纸两个底色十字的横、纵坐标，与某挡位校样的对应坐标偏差
  四处都 `<= 该纸容差`（整数毫米）才合挡。容差逐纸填写。
- **分组**：只在仍待印的纸与未领挡位中求覆盖全部纸的**最少挡位数**
  （每批 ≤ 12 挡，精确枚举子集，不依赖贪心近似）。排不全时
  `feasible=false`，并在 `unassignable_sheet_nos` 指出无挡可用的纸。
- **复测**：未领挡位可复测，新校样坐标立即落库并保留历史。复测可直接提交，
  也可随分组查询（`POST /grouping`）或领印（`POST /claims`）请求一并提交；
  这些请求内的复测会先独立落库——即使随后校验失败也不丢复测结果。
- **领印**：机手凭挡位号和一组纸号领印，每挡只领一次。落库前校验：
  1. 挡位未领且有校样；
  2. 所领纸仍待印（未被别的单领走）；
  3. 所领纸与该挡合挡；
  4. 领走后余纸能用剩余挡位排完，且剩余最少挡数 `= 领印前最少挡数 - 1`，
     即合计不超出领印前的最少挡数。
- **退回**：`POST /claims/{id}/return` 把纸放回待印、挡位放回未领；
  退回单不占纸也不占挡，之后可重新领、重新复测。

## 接口一览

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/batches` | 建批次 |
| GET | `/batches/{id}` | 批次统计 |
| POST | `/batches/{id}/sheets` | 单张纸（纸号、容差、两个十字） |
| POST | `/batches/{id}/sheets/bulk` | 批量纸（≤40） |
| GET | `/batches/{id}/sheets?status=` | 查纸 |
| POST | `/batches/{id}/slots` | 挡位与校样坐标（≤12） |
| POST | `/batches/{id}/slots/retest` | 复测未领挡位 |
| GET | `/batches/{id}/retests` | 复测历史 |
| GET | `/batches/{id}/grouping` | 查最少挡位分组 |
| POST | `/batches/{id}/grouping` | 可带复测的分组查询 |
| POST | `/batches/{id}/claims` | 领印（可带复测） |
| GET | `/batches/{id}/claims?status=` | 领印单列表 |
| GET | `/claims/{id}` | 领印单详情 |
| POST | `/claims/{id}/return` | 退回 |

坐标与容差均为整数毫米；请求体多传字段会返回 422。

## 从 /docs 试走

1. `POST /batches` 建批次，比如 `{"name":"试走"}`。
2. `POST /batches/{id}/sheets/bulk` 录入若干纸：
   ```json
   [{"sheet_no":"S-001","tolerance":2,
     "mark1":{"x":100,"y":50},"mark2":{"x":300,"y":90}}]
   ```
3. `POST /batches/{id}/slots` 录入挡位校样：
   ```json
   {"slot_no":1,"sample1":{"x":100,"y":50},"sample2":{"x":300,"y":90}}
   ```
4. 若挡位坐标要改，用 `POST /batches/{id}/slots/retest` 复测；
   也可在 `POST /batches/{id}/grouping` 的 `retests` 里一并提交。
5. `GET /batches/{id}/grouping` 看 `min_slots`、`groups`、`unassignable_sheet_nos`。
6. `POST /batches/{id}/claims` 领一组：
   ```json
   {"slot_no":1,"sheet_nos":["S-001"]}
   ```
   成功返回 201 与 `remaining_min_slots`；违反规则返回 409/404，`extra` 说明原因。
7. `POST /claims/{claim_id}/return` 可退回。

## 测试

```bash
PYTHONPATH=. python3 -m pytest -q
```

覆盖：合挡边界（四处偏差、容差含等号）、无校样挡位、最少挡位与无挡可用、
40 纸/12 挡满载、复测落库（含随请求落库后领印被拒仍保留）、
领印各拒绝路径、同挡重复领、并发领同一挡（一个 201 一个 409）、退回释放资源。
