"""UI 层：地图渲染与键鼠输入。由刘雨杰负责实现（见 docs/specs/willow-yo/）。

- `game.ui.render`：画布无关的纯渲染入口、布局与可选的 pygame 适配器。
- `game.ui.input`：点击/按键 → 状态机意图的翻译。
"""

from game.ui import input, render

__all__ = ["input", "render"]
