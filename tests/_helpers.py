"""测试共享工具（非测试用例，pytest 不会收集）。"""


class ScriptedRng:
    """按给定序列返回 randint，并记录每次请求的范围。

    `values` 耗尽后再掷骰会直接报错，用来发现意外的额外掷骰。
    """

    def __init__(self, values=()):
        self.values = list(values)
        self.calls = []

    def randint(self, a, b):
        self.calls.append((a, b))
        if not self.values:
            raise AssertionError(f"随机序列已耗尽，仍然请求 randint({a}, {b})")
        value = self.values.pop(0)
        assert a <= value <= b
        return value


class FixedRng(ScriptedRng):
    """同 `ScriptedRng`，只是签名支持直接列值：`FixedRng(1, 2)`。"""

    def __init__(self, *values):
        super().__init__(values)
