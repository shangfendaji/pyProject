"""入口与 pygame 主循环。

负责初始化 pygame、加载地图、驱动探索/战斗两阶段的游戏状态机，
并作为 `pyproject` 命令（pyproject.toml 的 [project.scripts]）的入口。
"""


def main() -> None:
    """游戏入口。"""
    raise NotImplementedError("主循环尚未实现，见 docs/specs/shangfendaji/ 对应 spec。")


if __name__ == "__main__":
    main()
