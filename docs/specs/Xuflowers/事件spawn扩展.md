# 事件 spawn_request 扩展（v1.1）

## 1. 目标

为战斗事件的 `spawn_request` 扩展敌人出场坐标，支持 Boss 指定固定位置，配合敌人占格机制（谢诗祺）确定敌人出场时的摆放来源。

## 2. 范围

- 含：
  - `data/events/chapter1.json`：`E_BOSS` 的 `spawn_request` 支持为 Boss 指定 `position`；普通敌人（杂兵/射手）继续只列敌种名，由摆放逻辑螺旋定位。
  - `event.py`：`EventResult.spawn_request` 结构扩展，兼容「敌种名列表」与「带坐标的敌种」两种形态（消费侧谢诗祺按「优先 position、缺失则螺旋」处理）。
  - `spawn_request` 形状定案并写入 spec 不确定项：保留 `{"enemies": [...]}`，其中每项可以是 `"杂兵"` 字符串，或 `{"name": "Boss", "position": [x, y]}` 对象。
  - 校验：`position` 必须是两个整数的列表（结构校验由 `event.py` 做；越界/落在阻挡地形由摆放逻辑判定）。
- 不含：
  - 敌人摆放算法（谢诗祺）；敌人渲染（刘雨杰）；存档字段若受坐标影响则同步跟进，否则不动存档。
  - 新增事件类型、新增敌人种类、事件平衡性数值。

## 3. 需求点

1. `spawn_request` 每项支持「敌种名」或「带坐标对象」两种形态。
2. Boss 可在事件 JSON 里指定 `position`；未指定则按普通敌人螺旋摆放。
3. `position` 必须是两个整数的列表；非整数或结构非法时 `event.py` 报错。越界或落在阻挡地形由摆放逻辑（消费侧）结算时报错。
4. 事件引擎保持纯函数 + 数据驱动，不实例化敌人对象（只产出 spawn_request）。
5. 回归：现有事件测试全部通过；新增测试覆盖带坐标 spawn_request 与非法坐标。

## 4. 验收标准

1. `E_BOSS` 的 `spawn_request` 含 `{"name":"Boss","position":[12,10]}`；`E_003` 仍为 `{"enemies":["杂兵","杂兵","射手"]}`。
2. `EventEngine.run("E_BOSS", ...)` 返回的 `spawn_request` 保留 Boss 的坐标。
3. 事件 JSON 里 `position` 非整数或结构非法时 `event.py` 报错；越界或落在阻挡地形时，摆放逻辑结算报错（不静默）。
4. 全量 `pytest -q` 通过；新增 `tests/test_event_spawn.py` 无需图形环境。

## 5. 依赖 / 接口

- 依赖：`game.event`（已有）、`data/events/chapter1.json`。坐标的越界/阻挡校验由消费侧摆放逻辑（谢诗祺）负责，`event.py` 不依赖 `game.board`。
- 对外接口：`EventResult.spawn_request` 结构扩展（`{"enemies": ["杂兵" | {"name","position"}]}`），消费方为谢诗祺的敌人摆放逻辑。

## 6. 不确定项

- 普通敌人是否也允许指定坐标：v1.1 只给 Boss 开放固定坐标，普通敌人仍螺旋摆放；如需扩展在后续版本放开。
- **坐标合法性校验的归属**：`event.py` 不持有地图尺寸（无法判定越界），也读不到阻挡地形；而消费侧（谢诗祺的摆放逻辑）在 `session` 内才接触地图。**已定案**：`event.py` 只做「字段类型与结构」校验（`position` 必须是两个整数的列表），越界 / 落在阻挡地形的合法性由**摆放逻辑（消费侧，谢诗祺）**在 `session` 结算时判定并报错，`event.py` 不校验地图内的位置。
