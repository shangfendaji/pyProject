# 事件链 flags

## 1. 目标

为事件引擎（EventEngine）引入事件触发前置条件与执行后打标能力，使章节内事件能够按条件解锁、形成有向链式推进（例如：打完林中伏兵 → 解锁猎人小屋宝箱 → 开启 Boss 战）。

## 2. 范围

- 含：
  - `event.py`：`EventEngine` 构造函数新增可选 `flags: set[str]` 参数；`run()` 在执行前检查 `flag_gated` 前置、执行后产出 `EventResult.flags_set`；EventEngine 只**读取** flags（检查前置）、不**修改**外部传入的 flags set，写标由消费侧落地。
  - `event.py`：`EventResult` 新增 `flags_set: list[str]` 字段（默认空列表），携带本次事件执行后应打的所有 flag。
  - `event.py`：四类事件（combat / reward / trap / check）顶层 schema 支持 `"flag_set": str | list[str]`；check 事件的 `on_success` / `on_failure` 分支也各自支持 `"flag_set"`（分支级打标）。
  - 不支持 flag 机制的现有事件（chapter1.json 全部现有事件）**行为完全不变**，不传 `flag_gated` / `flag_set` 即视为无前置、不打标。
  - `session.py`：调用 `EventEngine.run()` 时传递章节当前 flags 集合；拿到 `EventResult` 后把 `result.flags_set` 合并进自身 flags。
  - 测试：新增 `tests/test_event_flags.py` 覆盖 gate 检查、分支打标、多 flag、无 flag 事件回归；`test_session.py` 新增 1 条 session 侧 flag 落地测试。
  - 存档 / 协议层：本次 spec **不要求**把 flags 写入存档或快照广播（v1 不做持久化）。
- 不含：
  - flags 的持久化（存档 JSON、Net 协议 sync_state），由后续独立 spec 覆盖。
  - flags 的类型扩展（当前 v1 只做布尔 `set[str]`，不做 `{"key": value}` dict）。
  - 关卡设计层面的具体事件链配置（E_003 → E_BOSS 等），留给关卡设计者按需在 chapterN.json 里写 `flag_gated` / `flag_set`，本次不改动 chapter1.json 的事件数据。

## 3. 需求点

1. `EventEngine.run(event_id, ...)` 支持可选 `flags: set[str]` 参数。
2. 事件 JSON 可声明 `"flag_gated": "flag_name"` 或 `"flag_gated": ["flag_a", "flag_b"]`；若调用时传入的 flags 集合未包含全部 gated flag，`run()` 返回 `None`（与 once 已消耗的返回值一致）。
3. 事件 JSON 顶层可声明 `"flag_set": "flag_name"` 或 `"flag_set": ["flag_a", "flag_b"]`；执行成功后这些 flag 全部写入 `EventResult.flags_set`。
4. check 事件的 `on_success` / `on_failure` 分支也可声明 `"flag_set"`；命中分支的 flag 与顶层 `flag_set` 合并后写入 `EventResult.flags_set`。
5. 四类事件的 `consumed` 字段行为不变（`once=true` 事件仍在第一次执行后标记 consumed；flag 只是额外条件、不替代 once）。
6. 不传任何 flag 相关字段的事件、不传 flags 参数调用 run，行为与本次改动前**完全一致**。
7. `EventEngine` 只读取外部传入的 flags set，不做任何写入修改；写入由消费侧（session）拿到 `EventResult.flags_set` 后自己合并。
8. 回归：现有全部事件相关测试通过。

## 4. 验收标准

1. 事件 E 声明 `flag_gated: ["X", "Y"]`；调用 run 时 flags 只含 X → run 返回 None；flags 含 X+Y → run 正常执行返回 EventResult。
2. 事件 E 声明 `flag_set: "E_cleared"`；run 正常执行 → `EventResult.flags_set == ["E_cleared"]`。
3. check 事件声明顶层 `flag_set: "Z"` + `on_success.flag_set: "E_4_ok"` + `on_failure.flag_set: "E_4_fail"`；检定成功 → flags_set 为 `["Z", "E_4_ok"]`；检定失败 → `["Z", "E_4_fail"]`。
4. 现有 chapter1.json 所有事件不传 flag 相关字段 → `EventEngine.run("E_001", ...)` 等行为与本次改动前完全一致（flag_gated 视为空、flag_set 视为空列表）。
5. `EventEngine` 构造时传入的外部 flags set，run 后内容**不变**（EventEngine 只读不写）。
6. `pytest tests/test_event_flags.py -q` 全部通过；`pytest tests/ -q` 全量回归通过。

## 5. 依赖 / 接口

- 依赖：`game.event`（已有）、`game.character`（已有）、`data/events/chapter1.json`（**本次不改动**）。
- 对外接口变更：
  - `EventEngine.run()` 新增可选参数 `flags: set[str] | None = None`。
  - `EventResult` 新增字段 `flags_set: list[str]`（默认 `[]`）。
- 消费侧（session.py）调用 `EventEngine.run()` 时需传入自身 flags 集合；拿到 EventResult 后执行 `flags |= result.flags_set`（或逐 add）。

## 6. 不确定项

- **v1 不做持久化**：flags 生命周期跟 session 进程同长，重启就丢。若后续要存档 / 联机同步，需要在 save.py 和 net/protocol.py 加 flags 字段，届时另写 spec。
- **gated 事件是否还保留 once 检查**：v1 保留 once 优先 —— 先检查 `once && consumed`，已消耗直接返回 None；再检查 flag_gated。顺序定案。
- **flag_set 是否与 consumed 行为重叠**：v1 分开 —— `consumed` 控制事件只执行一次；`flag_set` 打标供其他事件 gate 用。一个 once 事件可以有 flag_set（执行一次后打标，后续事件靠 flag_gated 判断）；一个非 once 事件也可以有 flag_set（每次执行都打标，但由于 flag set 语义，重复 add 不改变集合）。
