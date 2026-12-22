"""测试全局夹具。

`game.ui.theme` 的主题选择是模块级状态（`use_theme` 改它）；任何测试一旦
切到别的主题，必须在这里统一还原，避免「串色」和测试顺序依赖。
"""

import pytest

from game.ui import theme as theme_module


@pytest.fixture(autouse=True)
def restore_theme():
    """每个测试前后都把主题还原为 default（渲染测试不带自己的一份）。"""
    theme_module.use_theme("default")
    yield
    theme_module.use_theme("default")
