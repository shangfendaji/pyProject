"""测试共享工具（非测试用例，pytest 不会收集）。"""


class FixedRng:
    """按脚本顺序返回 randint；耗尽即报错，用来发现意外的额外掷骰。"""

    def __init__(self, *values):
        self.values = list(values)
        self.calls = 0

    def randint(self, a, b):
        self.calls += 1
        if not self.values:
            raise AssertionError("随机源被额外消耗")
        return self.values.pop(0)
