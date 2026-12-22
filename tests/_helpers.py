"""测试共享工具（非测试用例，pytest 不会收集）。"""


class ScriptedRng:
    """按给定序列返回 randint，并记录每次请求的范围。

    用于需要核对「掷了什么骰」的测试；只关心「多掷一次就报错」时用 `FixedRng`。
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


class FixedRng:
    """按脚本顺序返回 randint；耗尽即报错，用来发现意外的额外掷骰。

    与 `ScriptedRng` 的区别：只记掷骰次数（`calls` 为整数），不记录请求范围。
    """

    def __init__(self, *values):
        self.values = list(values)
        self.calls = 0

    def randint(self, a, b):
        self.calls += 1
        if not self.values:
            raise AssertionError("随机源被额外消耗")
        return self.values.pop(0)
