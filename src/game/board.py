"""地图与格子模型。

格子携带地形（可通行/阻挡/困难）、调查点（事件 ID）与出生/出口标记；
地图从 data/maps/<章节>.json 加载，调查点位置来自 data/events/<章节>.json
里各事件的 ``position``。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from game import config

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
DATA_MAPS_DIR = DATA_DIR / "maps"
DATA_EVENTS_DIR = DATA_DIR / "events"

MARKER_SPAWN = "spawn"
MARKER_EXIT = "exit"

# 字符行里的地形字符（'.' 空白可按需扩展）
TERRAIN_CHARS = {
    ".": config.TERRAIN_PASSABLE,
    "#": config.TERRAIN_BLOCKED,
    "~": config.TERRAIN_DIFFICULT,
}


class BoardError(ValueError):
    """地图数据不合法或无法加载。"""


@dataclass(frozen=True)
class Cell:
    """地图格子：地形 + 绑定的调查点事件 ID + 标记。"""

    terrain: str = config.TERRAIN_PASSABLE
    event_id: str | None = None
    markers: tuple[str, ...] = ()


@dataclass
class ChapterMap:
    """一章的完整地图：格子、出生点、出口与尺寸。"""

    chapter_id: str
    name: str
    cells: dict[tuple[int, int], Cell] = field(default_factory=dict)
    spawn_points: list[tuple[int, int]] = field(default_factory=list)
    exit_points: list[tuple[int, int]] = field(default_factory=list)
    width: int = 0
    height: int = 0

    def cell_at(self, x: int, y: int) -> Cell | None:
        return self.cells.get((x, y))


def _read_json(path: Path, what: str):
    if not path.exists():
        raise BoardError(f"{what}文件不存在：{path}")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise BoardError(f"{what}文件无法解析：{path}（{exc}）") from exc


def _parse_rows(rows) -> tuple[list[str], int, int]:
    if not isinstance(rows, list) or not rows:
        raise BoardError("地图缺少地形行（rows）")
    if not all(isinstance(row, str) and row for row in rows):
        raise BoardError("地形行必须是非空字符串")
    width = len(rows[0])
    for index, row in enumerate(rows):
        if len(row) != width:
            raise BoardError(f"第 {index} 行长度为 {len(row)}，应为 {width}")
        for char in row:
            if char not in TERRAIN_CHARS:
                raise BoardError(f"第 {index} 行含未知地形字符：{char}")
    return rows, width, len(rows)


def _parse_points(raw, width, height, label):
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise BoardError(f"{label}必须是坐标列表")
    points = []
    for item in raw:
        if (
            not isinstance(item, (list, tuple))
            or len(item) != 2
            or not all(isinstance(v, int) and not isinstance(v, bool) for v in item)
        ):
            raise BoardError(f"{label}坐标不合法：{item}")
        x, y = item
        if not (0 <= x < width and 0 <= y < height):
            raise BoardError(f"{label}越界：{(x, y)}")
        points.append((x, y))
    return points


def load_map(chapter_id, *, maps_dir=None, events_dir=None) -> ChapterMap:
    """加载并校验一章地图；调查点位置绑定自事件数据的 position。"""
    maps_dir = Path(maps_dir) if maps_dir is not None else DATA_MAPS_DIR
    events_dir = Path(events_dir) if events_dir is not None else DATA_EVENTS_DIR

    data = _read_json(maps_dir / f"{chapter_id}.json", "地图")
    if not isinstance(data, dict):
        raise BoardError("地图数据必须是 JSON 对象")
    rows, width, height = _parse_rows(data.get("rows"))

    cells = {
        (x, y): Cell(TERRAIN_CHARS[char])
        for y, row in enumerate(rows)
        for x, char in enumerate(row)
    }

    spawns = _parse_points(data.get("spawns"), width, height, "出生点")
    if len(set(spawns)) != len(spawns):
        raise BoardError("出生点重复")
    for point in spawns:
        if cells[point].terrain == config.TERRAIN_BLOCKED:
            raise BoardError(f"出生点不能位于阻挡地形：{point}")

    exits = _parse_points(data.get("exits"), width, height, "出口")
    for point in exits:
        if cells[point].terrain == config.TERRAIN_BLOCKED:
            raise BoardError(f"出口不能位于阻挡地形：{point}")
    if set(spawns) & set(exits):
        raise BoardError("同一格不能既是出生点又是出口")

    marker_map: dict[tuple[int, int], list[str]] = {}
    for point in spawns:
        marker_map.setdefault(point, []).append(MARKER_SPAWN)
    for point in exits:
        marker_map.setdefault(point, []).append(MARKER_EXIT)

    events_path = events_dir / f"{chapter_id}.json"
    event_ids: dict[tuple[int, int], str] = {}
    if events_path.exists():
        events_data = _read_json(events_path, "事件")
        events = events_data.get("events", {}) if isinstance(events_data, dict) else {}
        if not isinstance(events, dict):
            raise BoardError("事件数据格式不正确")
        for event_id, definition in events.items():
            if not isinstance(definition, dict) or "position" not in definition:
                continue
            position = definition["position"]
            if (
                not isinstance(position, (list, tuple))
                or len(position) != 2
                or not all(
                    isinstance(v, int) and not isinstance(v, bool) for v in position
                )
            ):
                raise BoardError(f"事件 {event_id} 的 position 不合法：{position}")
            point = (position[0], position[1])
            if not (0 <= point[0] < width and 0 <= point[1] < height):
                raise BoardError(f"事件 {event_id} 的位置越界：{point}")
            if cells[point].terrain == config.TERRAIN_BLOCKED:
                raise BoardError(f"事件 {event_id} 不能位于阻挡地形：{point}")
            if point in event_ids:
                raise BoardError(
                    f"事件 {event_ids[point]} 与 {event_id} 位于同一格：{point}"
                )
            event_ids[point] = event_id

    for point, cell in list(cells.items()):
        markers = tuple(marker_map.get(point, ()))
        event_id = event_ids.get(point, cell.event_id)
        if markers or event_id != cell.event_id:
            cells[point] = Cell(
                terrain=cell.terrain, event_id=event_id, markers=markers
            )

    return ChapterMap(
        chapter_id=chapter_id,
        name=data.get("name", chapter_id),
        cells=cells,
        spawn_points=spawns,
        exit_points=exits,
        width=width,
        height=height,
    )
