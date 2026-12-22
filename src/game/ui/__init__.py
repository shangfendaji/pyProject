"""UI 层：地图渲染与键鼠输入。由刘雨杰负责实现（见 docs/specs/willow-yo/）。

- `game.ui.render`：画布无关的纯渲染入口、布局与可选的 pygame 适配器。
- `game.ui.input`：点击/按键 → 状态机意图的翻译。
- `game.ui.theme`：配色主题枚举（v1.4，切主题只改一处）。
"""

from game.ui import input, render, theme

__all__ = ["input", "render", "theme"]
