# UI 实现（按队长稿子翻译）（v1.4）

## 1. 目标

按队长（罗铭熙）的 UI 设计稿，把事件弹窗、右侧面板、等待房间、角色创建界面翻译成 pygame 的渲染/输入代码；同时实现网络层的名称进 hello、事件弹窗广播同步与读档入口。

## 2. 范围

- 含：
  - `ui/render.py` / `ui/input.py`：按稿实现右侧面板（大卡+小卡）、等待房间（四竖卡 + 房间码 + 准备/开始）、事件弹窗（两段式）、角色创建界面（属性分配 + 职业 + 技能/法术选择）。
  - 主菜单玩家名称输入（`game.menu`），并逐层透传到握手 `hello` / `claim_host`（页面与交互见 `docs/specs/shangfendaji/主界面与联机准备.md` 第 7 节）。
  - 等待房间按 `lobby.seats[].name` 显示竖卡标题与「待创建 / 已创建 / 已恢复」状态。
  - 角色创建界面提交 `create_character`、渲染广播 `character_created`（协议见 `docs/specs/shangfendaji/UI设计稿与网络协议.md` 3.6）。
  - 配色枚举：实现为常量字典/枚举，切换主题只改一处。
  - 竖卡背景用职业图（复用 `ROLE_ASSET_FILES` 或新增职业背景图）。
  - 网络层：`hello` / `claim_host` 携带 `name`；服务器 `seat → name`；事件弹窗三态广播；读档入口。
- 不含：
  - UI 设计稿本身（罗铭熙）；角色模型/结算（丁铭/谢诗祺）；美术素材制作。

## 3. 需求点

1. 渲染/输入忠实于队长稿（位置/尺寸/颜色/交互一致）。
2. 配色枚举切换只改一处。
3. 竖卡背景按职业加载。
4. `hello` 带 `name`，客户端发送、服务器接收并记录。
5. 事件弹窗三态（prompt/confirm/result）的客户端渲染与输入触发。
6. 读档入口：创建房间后可选「读档 / 新开」。
7. 渲染/输入保持纯函数 + 最小画布接口，可无 pygame 测试。
8. 主菜单名称输入：支持中文、上限 32 字符、留空不发送；创建与加入共用同一名称，
   经 `MenuAction.name` 透传到 `Client.connect(name=...)`。
9. 等待房间竖卡标题取 `lobby.seats[].name`（`null` 显示「seat N」），并按 `character_created`
   与读档 `has_save` 显示「待创建 / 已创建 / 已恢复」。
10. 角色创建界面：六大属性 ± 与剩余点数、职业四选一、技能/法术勾选（来源
    `config.skills_for_role` / `config.spells_for_role`）、派生值预览，确认后发
    `create_character`；收到 `character_created` 后收起创建界面。

## 4. 验收标准

1. 用记录画布渲染队长稿定义的界面，文本/矩形/图片位置与稿一致。
2. 切换配色枚举，界面颜色整体变化。
3. `hello` 带名称后，服务器 `seat → name` 正确。
4. 事件弹窗三态能正确渲染与触发输入。
5. 读档/新开入口可用。
6. 全量 `pytest -q` 通过。
7. 主菜单输入中文名后创建/加入房间，握手带 `name`，等待房间竖卡显示该名称；留空时角色名保持「玩家N」。
8. 角色创建界面能走完「属性分配 → 职业 → 技能/法术 → 确认」，服务器按 3.6 校验并广播 `character_created`；未创建时 Host 开局被拒。
9. 等待房间三种创建状态（待创建/已创建/已恢复）与名称同时可见。

## 5. 依赖 / 接口

- 依赖：`game.ui.render` / `game.ui.input`、`game.net`、`game.character`、`game.save`、`game.menu`、队长 UI 稿。
- 对外接口：扩展 `render` / `input` 支持四类界面；网络层名称与事件弹窗广播；`game.menu` 名称输入与 `MenuAction.name`；客户端新增 `create_character` 发送、等待房间读取 `lobby.seats[].name` 与 `character_created`。
- 状态机快照（v1.4）：`session._player_view` 在原有字段后追加 `attributes`（六大属性）与 `ac` / `move` / `attack` / `strength` / `hit_bonus` / `damage_dice` / `stamina` / `max_stamina` / `mana` / `max_mana`，供右侧信息卡直接读取（与 #74 的角色模型对齐；命中=力量调整值+武器加成、伤害=伤害骰+力量调整值）。
- 配色枚举：`game.ui.theme.Theme` + `THEMES`（`default` / `dark`）+ `active_theme()` / `use_theme(name)`；`render` 与 `menu` 都从 `active_theme()` 取色，切换只改一处。

## 6. 不确定项

- 队长稿已定稿（#73/#77，见 `docs/specs/shangfendaji/UI设计稿与网络协议.md` 3.1/3.2），本 spec 以该稿为准。
- 事件弹窗三态字段与读档入口字段随 #71/#72 落地后回填；按队长 #75 决定，先做不依赖别块的第一阶段（右侧信息卡 / 等待房间 / 配色枚举 / 竖卡背景 fallback），第二阶段（名称输入 + 角色创建界面）在 #74/#71 合并后开工（两者均已合并）。
- 第二阶段依赖已齐：名称输入页面由 `主界面与联机准备.md` 第 7 节定稿，角色创建协议由
  `UI设计稿与网络协议.md` 3.6 定稿，`lobby.seats[].name` 字段已按 3.3 定稿，可直接实现。
  角色 `skills` / `spells` 字段依赖角色模型票，未落地前服务器按职业全量填充，客户端只需
  照 3.6 发送勾选结果。
