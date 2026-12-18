"""pyProject 游戏包：合作制 PvE 回合制桌面游戏。

包结构（src 布局，见 pyproject.toml 的 packages 配置）：

    game.main       入口与 pygame 主循环
    game.session    对局状态机（回合轮转与阶段编排）
    game.config     常量与数值配置
    game.dice       NdX 骰子（d6/d20）
    game.board      地图与格子模型
    game.character  玩家角色与职业
    game.weapon     武器
    game.enemy      敌人与 AI
    game.combat     命中/伤害/暴击结算
    game.event      调查点事件（数据驱动）
    game.save       章节级 JSON 存档
    game.net        权威服务器 + 客户端 + 消息协议
    game.ui         pygame 渲染与输入
"""

__version__ = "0.1.0"
