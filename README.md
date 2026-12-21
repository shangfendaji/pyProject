# 新闻4要素（pyProject）

Python 期末作业项目：合作制 PvE 回合制桌面游戏（pygame + 局域网联机）。

## 环境要求

- Python ≥ 3.10（开发使用 3.12）
- Windows / macOS / Linux
- 运行依赖：`pygame`；测试依赖：`pytest`
- 联机只需局域网 TCP，无需数据库或公网

## 安装

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1

pip install -r requirements.txt        # 运行依赖
pip install -r requirements-dev.txt    # 需要跑测试时（含 pytest）
pip install -e .                       # 可选：安装本项目，`python -m game.main` 随处可用
```

或用 poetry（与 `pyproject.toml` 一致）：

```powershell
poetry install --with dev
```

`requirements.txt` 由 `scripts/export_requirements.py` 从 `poetry.lock` 生成，改依赖后执行：

```powershell
poetry lock
.\.venv\Scripts\python.exe scripts\export_requirements.py
```

## 运行

在 `pyProject/` 下执行；未 `pip install .` 时先设 `$env:PYTHONPATH="src"`。

### 主菜单启动（默认入口）

```powershell
python -m game.main
```

无参数启动会打开 pygame 主菜单（标题含游戏名与版本），三个按钮：

- **单机对局**：选 1–4 人 → 进入本地热座对局；
- **创建房间**：选 2–4 人与端口（默认 8765，可留空）→ 本机开房并以 Host 身份加入（seat 1）；
- **加入房间**：填 `ip[:port]`（如 `192.168.1.5:8765`）→ 连入 Host 的房间。

主菜单与命令行走同一套对局逻辑（`Server` / `Client` / `run_ui`），不是第二份实现。

### 命令行启动

```powershell
# 1) 本地单机：不联网玩一局（打开 pygame 窗口）
python -m game.main --single

# 2) 开房：本机作为 Host，并自己加入房间（默认端口 8765）
python -m game.main --host

# 3) 加入：另一台机器或另一个终端
python -m game.main --join 192.168.1.5:8765
```

默认用 pygame 主循环：地图取自 `data/maps/<章节>.json`，调查点由事件数据的
`position` 绑定，角色按 seat 落在出生点上。没有显示器 / 图形环境时加
`--console` 走控制台文本模式（同一份状态机，只是渲染与输入换成文本）。

可选参数：`--players 1..4`（开局角色数，默认 2）、`--port <端口>`、`--chapter <章节 ID>`（默认 `chapter1`）、`--console`（文本模式）。
`--single` / `--host` / `--join` 三者互斥；`--console` 单独使用（不带开局方式）时只打印用法并返回 1，因为控制台没有主菜单可画。
无参数进入主菜单时，人数与端口在菜单里选（`--players` / `--port` 不生效），`--chapter` 仍然生效。

## 操作说明

**主菜单（无参数启动）**

| 操作 | 说明 |
| --- | --- |
| 点击「单机对局」/「创建房间」/「加入房间」 | 进入对应参数页 |
| 参数页选人数（单机 1–4 人；创建房间 2–4 人） | 点击人数条 |
| 创建房间页输入端口 | 默认 `8765`，可留空；输入数字（1–65535），`Backspace` 删除 |
| 加入房间页输入 `ip[:port]` | 例如 `192.168.1.5:8765`；只接受 ASCII 可打印字符，`Backspace` 删除 |
| 「开始」按钮 / `Enter` | 确认当前页参数并进入流程 |
| 「返回」按钮 / `Esc`（参数页） | 回到主菜单 |
| `Esc`（主菜单页）或关闭窗口 | 退出 |
| 开局失败（端口被占 / 连不上 Host / 地图加载失败） | 自动回到主菜单，底部红字显示失败原因，可重新选择；进程不退出 |

**大厅界面（创建 / 加入房间后、对局开始前）**

| 操作 | 说明 |
| --- | --- |
| 查看四张竖卡 | 每位玩家一张：已准备显示职业背景（素材缺失时职业渐变），未准备为暗色；空位显示「＋ / 坑位暂空」；Host 有青色边框与「创建者」徽标 |
| 点击「准备 / 取消」或按 `R` | 加入者切换自己的准备状态（Host 始终视为准备，没有这个按钮） |
| 点击「开始游戏」 | 仅 Host 可见；只有 `can_start` 为真时按钮才高亮可点（全员准备且人数达标），否则置灰、点击无效果 |
| 查看「房间码」/ 点击「复制」 | 显示 Host 的 `ip:端口`（本机开房时展示局域网 IP），点击复制到剪贴板 |
| 大厅提示行 | 显示 `Host 提示：…`（如「还有玩家未准备：seat 2、seat 3」）、大厅摘要或断线提示 |
| `Esc` 或关闭窗口 | 退出大厅 |

全员准备后 Host 点「开始游戏」，服务器广播「对局开始」，随后进入对局界面。

**图形界面（对局中，默认）**

| 操作 | 说明 |
| --- | --- |
| 点击相邻格 / 方向键 / WASD | 移动当前玩家（消耗移动力，困难地形多耗 1） |
| `E` | 调查当前格调查点，触发事件（奖励 / 陷阱 / 检定 / 战斗） |
| 点击敌人面板某行 | 战斗阶段攻击该敌人 |
| 点击队友信息卡 | 治疗存活队友 / 复活倒地队友 |
| 点击信息卡「▸ 属性」/「▾ 属性」 | 展开 / 收起六大属性（收起态显示 HP / AC / 移动 / 命中 / 伤害 / 体力 / 魔力） |
| `Enter` 或点击「结束回合」 | 结束当前玩家回合 |
| `Esc` 或关闭窗口 | 退出对局 |

**控制台模式（`--console`）**：按提示输入指令（回车执行）：

| 指令 | 说明 |
| --- | --- |
| `move <x> <y>` | 走到相邻格，消耗移动力（困难地形多耗 1） |
| `investigate` | 调查当前格调查点，触发事件（奖励 / 陷阱 / 检定 / 战斗） |
| `attack <序号>` | 战斗阶段攻击指定敌人（序号见战斗面板） |
| `heal <seat>` / `revive <seat>` | 治疗存活队友 / 复活倒地队友 |
| `end` | 结束当前玩家回合 |
| `help` | 再次打印指令表 |
| `quit` | 退出对局 |

联机模式下所有操作都发给 Host 结算，客户端只显示 Host 广播的结果。

**联机准备流程（`--host` / `--join`）**

1. Host 开房后自动认领 seat 1，控制台会打印「房间已开启，端口 …」与加入地址；
2. 其他玩家 `--join` 加入，按连接顺序获得 seat 2/3/4（座位与对局角色数一致，满员拒绝）；
3. 每位玩家输入 `ready` 表示准备（Host 始终视为准备），输入 `unready` 取消；
4. 房间人数与角色数一致且全员准备后，Host 输入 `start` 开局，所有人收到「对局开始」；
5. 开局前各客户端收到对局意图会被拒绝（「对局尚未开始」）；Host 断开时其余客户端收到「本局结束」。

控制台联机额外指令：`ready`、`unready`、`start`（仅 Host）。

## 测试

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

测试不需要真实显示器与真实外网：图形用例用 SDL dummy 驱动，网络用例只走
`127.0.0.1` 回环。

## 打包交付

```powershell
powershell -ExecutionPolicy Bypass -File scripts/package.ps1
```

产物：`dist/新闻4要素__2024级软件工程3班__罗铭熙+丁铭+刘雨杰+谢诗祺_.zip`，内含源码、README、requirements、小论文（`docs/小论文*.md`）与截图（`screenshots/*.png`），排除 `.venv`、`.git`、`.tool`、`__pycache__` 等本机产物。

小论文与截图尚未就绪时脚本会列出缺失项并返回非零；先出草稿包可加 `-SkipMissing`。

## 团队成员

队名：**新闻4要素** ｜ 队长：**罗铭熙** ｜ 班级：2024级软件工程3班

见 [docs/team.md](docs/team.md)。

| 姓名 | GitHub 用户名 | 分工 |
| --- | --- | --- |
| 罗铭熙 | shangfendaji | 队长：工程脚手架(poetry/目录) + 网络层(net/) + 主循环(main) + 发布 |
| 丁铭 | Xuflowers | 角色 / 事件 / 存档（character + event + save + data JSON） |
| 刘雨杰 | willow-yo | 地图与渲染（board + ui/render + ui/input + assets） |
| 谢诗祺 | yefan123123 | 战斗系统（combat + dice + weapon + enemy AI） |

## 提交规范

所有提交请遵循 [docs/commit-convention.md](docs/commit-convention.md)。

简单说：提交信息用 `<类型>: <描述>` 格式，例如 `新增: 用户登录接口`、`修复: 爬虫解析空页面报错`。
