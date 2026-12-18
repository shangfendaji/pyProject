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

三种方式（在 `pyProject/` 下执行；未 `pip install .` 时先设 `$env:PYTHONPATH="src"`）：

```powershell
# 1) 本地单机：不联网玩一局
python -m game.main --single

# 2) 开房：本机作为 Host，并自己加入房间（默认端口 8765）
python -m game.main --host

# 3) 加入：另一台机器或另一个终端
python -m game.main --join 192.168.1.5:8765
```

可选参数：`--players 1..4`（开局角色数，默认 2）、`--port <端口>`、`--chapter <章节 ID>`（默认 `chapter1`）。
`--single` / `--host` / `--join` 三者互斥。

## 操作说明

进入对局后按提示输入指令（回车执行）：

| 指令 | 说明 |
| --- | --- |
| `move <x> <y>` | 走到相邻格，消耗移动力（困难地形多耗 1） |
| `investigate` | 调查当前格调查点，触发事件（奖励 / 陷阱 / 检定 / 战斗） |
| `attack <序号>` | 战斗阶段攻击指定敌人（序号见战斗面板） |
| `end` | 结束当前玩家回合 |
| `help` | 再次打印指令表 |
| `quit` | 退出对局 |

联机模式下所有指令都发给 Host 结算，客户端只显示 Host 广播的结果。

## 测试

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

测试不需要图形环境与真实外网；网络用例只走 `127.0.0.1` 回环。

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
