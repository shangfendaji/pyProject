"""从 poetry.lock 生成 requirements*.txt（离线替代 `poetry export`）。

poetry 2.5.3 不再内置 export 命令，离线环境也装不上 poetry-plugin-export，
这里直接读 lock 里已锁定的版本，输出与 `poetry export --with dev` 等价的清单：

- requirements.txt：运行依赖（pygame）。
- requirements-dev.txt：`-r requirements.txt` + 测试依赖（pytest 及其传递依赖）。

可重复执行：改 pyproject.toml 后先 `poetry lock`，再运行本脚本。
Python 3.10 需要 `tomli`（`pip install tomli`；`requirements-dev.txt` 已按 3.10 锁定）。
"""

from __future__ import annotations

from pathlib import Path

try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10：标准库没有 tomllib，回退到 tomli
    try:
        import tomli as tomllib
    except ModuleNotFoundError:
        raise SystemExit(
            "Python 3.10 需要 tomli 才能生成依赖清单：pip install tomli"
            '（或安装 requirements-dev.txt，其中已锁 tomli==2.5.0 ; python_version == "3.10"）'
        )

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "poetry.lock"
RUNTIME_OUT = ROOT / "requirements.txt"
DEV_OUT = ROOT / "requirements-dev.txt"

HEADER = "# 由 scripts/export_requirements.py 从 poetry.lock 生成，请勿手改。\n"


def _strip_extra(markers):
    """去掉 `extra == "dev"` 条件，保留平台 / 版本 marker（同 poetry export）。"""
    if not markers:
        return None
    kept = [
        part.strip()
        for part in markers.split(" and ")
        if not part.strip().startswith("extra ==")
    ]
    return " and ".join(kept) or None


def _line(package):
    marker = _strip_extra(package.get("markers"))
    requirement = f"{package['name']}=={package['version']}"
    return f"{requirement} ; {marker}" if marker else requirement


def main():
    lock = tomllib.loads(LOCK.read_text(encoding="utf-8"))
    runtime = []
    dev = []
    for package in lock.get("package", []):
        if package.get("markers"):
            dev.append(_line(package))
        else:
            runtime.append(_line(package))

    RUNTIME_OUT.write_text(HEADER + "\n".join(runtime) + "\n", encoding="utf-8")
    DEV_OUT.write_text(
        HEADER + "-r requirements.txt\n\n" + "\n".join(dev) + "\n", encoding="utf-8"
    )
    print(f"写出 {RUNTIME_OUT.name}：{len(runtime)} 个包")
    print(f"写出 {DEV_OUT.name}：{len(dev)} 个包")


if __name__ == "__main__":
    main()
