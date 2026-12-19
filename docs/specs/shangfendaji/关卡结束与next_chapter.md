# 关卡结束与 next_chapter 接口（v1.3）

## 1. 目标

在主循环与联机层接住 v1.3 的关卡结束结果：过关后携带 `next_chapter` 的结构化广播，单图时正常结算/退出，多图时（后续版本）据此载入下一张地图；联机广播同步该字段。

## 2. 范围

- 含：
  - `main` 渲染与文本适配器：读取广播 `next_chapter`，单图为 `null` 时按「通关结束」展示；为 `章节ID` 时预留「载入下一图」分支（本版不实现载入，只识别字段）。
  - `net` 广播透传 `next_chapter`（已是快照字段，随 broadcast 原样下发，无额外改动；确认不遗漏）。
  - 控制台 `render_view` 在 `PHASE_OVER` 时显示 outcome 与 `next_chapter`（若有）。
- 不含：
  - 实际多图载入与章节切换逻辑；地图导入器。
  - 撤离判定、Boss 状态、`evacuated` 字段（谢诗祺 / 丁铭）。

## 3. 需求点

1. `main` 的结束展示能区分「胜利（单图结束）」与「胜利（下一章 next_chapter=X）」，前者提示通关、后者预留加载分支。
2. 联机广播把 `next_chapter` 原样带给所有客户端。
3. 控制台文本模式同样显示 `next_chapter`（有值则提示「即将进入下一章」）。
4. 回归：现有入口行为不变（单图 `null` 仍走原结算/退出路径）。

## 4. 验收标准

1. 模拟结束广播 `{"phase":"结束阶段","outcome":"胜利","next_chapter":null}` 时，`render_view` / 图形渲染展示通关提示，不尝试载入地图。
2. 结束广播带 `next_chapter="chapter2"` 时，渲染层能识别并展示（或记录）该字段，不报错。
3. 全量 `pytest -q` 通过；新增测试覆盖 `next_chapter` 的渲染/透传。

## 5. 依赖 / 接口

- 依赖：`game.session` 快照形状、`game.ui.render` / `main.render_view`、`game.net`。
- 对外接口：`main` 结束分支读取 `next_chapter`；联机广播透传不变。

## 6. 不确定项

- 多图版本「结算界面 vs 直接载入」的交互，随多图导入版本定案；本版只识别字段、不实现载入。
