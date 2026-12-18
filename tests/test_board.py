"""地图模块测试：格子模型归入 board、章节地图加载与校验（ticket #28/#29）。"""

import json

import pytest

from game import board, config, session


def test_cell_is_the_same_type_in_board_and_session():
    assert board.Cell is session.Cell


def test_cell_defaults_and_old_construction():
    cell = board.Cell()
    assert cell.terrain == config.TERRAIN_PASSABLE
    assert cell.event_id is None
    assert cell.markers == ()
    assert board.Cell(event_id="E_001").event_id == "E_001"
    assert board.Cell(terrain=config.TERRAIN_BLOCKED).terrain == config.TERRAIN_BLOCKED


def test_load_chapter1_map():
    chapter_map = board.load_map("chapter1")

    assert chapter_map.chapter_id == "chapter1"
    assert (chapter_map.width, chapter_map.height) == (13, 11)
    assert chapter_map.cell_at(8, 6).event_id == "E_003"
    assert chapter_map.cell_at(12, 10).event_id == "E_BOSS"
    assert chapter_map.cell_at(0, 0).terrain == config.TERRAIN_PASSABLE
    assert any(
        cell.terrain == config.TERRAIN_BLOCKED
        for cell in chapter_map.cells.values()
    )
    assert any(
        cell.terrain == config.TERRAIN_DIFFICULT
        for cell in chapter_map.cells.values()
    )
    assert len(chapter_map.spawn_points) == 4
    assert all(
        board.MARKER_SPAWN in chapter_map.cell_at(*point).markers
        for point in chapter_map.spawn_points
    )
    assert chapter_map.exit_points
    assert all(
        board.MARKER_EXIT in chapter_map.cell_at(*point).markers
        for point in chapter_map.exit_points
    )
    assert chapter_map.cell_at(99, 99) is None


def write_map(tmp_path, data, events=None, name="chapter1"):
    maps_dir = tmp_path / "maps"
    events_dir = tmp_path / "events"
    maps_dir.mkdir(exist_ok=True)
    events_dir.mkdir(exist_ok=True)
    (maps_dir / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
    if events is not None:
        (events_dir / f"{name}.json").write_text(
            json.dumps(events), encoding="utf-8"
        )
    return maps_dir, events_dir


def test_load_map_from_custom_dirs_binds_event_positions(tmp_path):
    maps_dir, events_dir = write_map(
        tmp_path,
        {"name": "测试", "rows": ["...."], "spawns": [[0, 0]], "exits": [[3, 0]]},
        {"events": {"E1": {"position": [2, 0]}}},
    )

    chapter_map = board.load_map(
        "chapter1", maps_dir=maps_dir, events_dir=events_dir
    )

    assert chapter_map.name == "测试"
    assert (chapter_map.width, chapter_map.height) == (4, 1)
    assert chapter_map.cell_at(2, 0).event_id == "E1"
    assert chapter_map.cell_at(1, 0).event_id is None
    assert chapter_map.spawn_points == [(0, 0)]
    assert chapter_map.exit_points == [(3, 0)]


def test_load_map_without_events_file_is_allowed(tmp_path):
    maps_dir, events_dir = write_map(
        tmp_path,
        {"rows": [".."], "spawns": [[0, 0]], "exits": [[1, 0]]},
    )

    chapter_map = board.load_map(
        "chapter1", maps_dir=maps_dir, events_dir=events_dir
    )

    assert all(cell.event_id is None for cell in chapter_map.cells.values())


def test_missing_map_file_raises(tmp_path):
    with pytest.raises(board.BoardError):
        board.load_map("nope", maps_dir=tmp_path, events_dir=tmp_path)


def test_broken_json_raises(tmp_path):
    (tmp_path / "chapter1.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(board.BoardError):
        board.load_map("chapter1", maps_dir=tmp_path, events_dir=tmp_path)


@pytest.mark.parametrize(
    "rows",
    [
        [".", ".."],          # 行长不一致
        ["..x"],              # 未知字符
        [],                   # 没有地形行
    ],
)
def test_invalid_terrain_rows_raise(tmp_path, rows):
    maps_dir, events_dir = write_map(
        tmp_path, {"rows": rows, "spawns": [], "exits": []}
    )
    with pytest.raises(board.BoardError):
        board.load_map("chapter1", maps_dir=maps_dir, events_dir=events_dir)


@pytest.mark.parametrize(
    "spawns, exits",
    [
        ([[9, 0]], []),       # 出生点越界
        ([[0, 0]], [[9, 0]]), # 出口越界
        ([[0, 0], [0, 0]], []),  # 出生点重复
        ([[0, 0]], [[0, 0]]),    # 同一格既出生又出口
    ],
)
def test_invalid_markers_raise(tmp_path, spawns, exits):
    maps_dir, events_dir = write_map(
        tmp_path, {"rows": ["..#"], "spawns": spawns, "exits": exits}
    )
    with pytest.raises(board.BoardError):
        board.load_map("chapter1", maps_dir=maps_dir, events_dir=events_dir)


def test_spawn_on_blocked_terrain_raises(tmp_path):
    maps_dir, events_dir = write_map(
        tmp_path, {"rows": ["#."], "spawns": [[0, 0]], "exits": [[1, 0]]}
    )
    with pytest.raises(board.BoardError):
        board.load_map("chapter1", maps_dir=maps_dir, events_dir=events_dir)


def test_missing_spawns_or_exits_field_raises(tmp_path):
    maps_dir, events_dir = write_map(
        tmp_path, {"rows": [".."], "spawns": [[0, 0]]}
    )
    with pytest.raises(board.BoardError):
        board.load_map("chapter1", maps_dir=maps_dir, events_dir=events_dir)

    maps_dir, events_dir = write_map(
        tmp_path, {"rows": [".."], "exits": [[1, 0]]}
    )
    with pytest.raises(board.BoardError):
        board.load_map("chapter1", maps_dir=maps_dir, events_dir=events_dir)


def test_invalid_events_json_shape_raises(tmp_path):
    maps_dir, events_dir = write_map(
        tmp_path,
        {"rows": [".."], "spawns": [[0, 0]], "exits": [[1, 0]]},
        ["not", "an", "object"],
    )
    with pytest.raises(board.BoardError):
        board.load_map("chapter1", maps_dir=maps_dir, events_dir=events_dir)

    maps_dir, events_dir = write_map(
        tmp_path,
        {"rows": [".."], "spawns": [[0, 0]], "exits": [[1, 0]]},
        {"events": {"E1": {"title": "缺少位置"}}},
    )
    with pytest.raises(board.BoardError):
        board.load_map("chapter1", maps_dir=maps_dir, events_dir=events_dir)


def test_event_position_validation(tmp_path):
    maps_dir, events_dir = write_map(
        tmp_path,
        {"rows": ["...", "..."], "spawns": [], "exits": []},
        {"events": {"E1": {"position": [9, 0]}}},
    )
    with pytest.raises(board.BoardError):
        board.load_map("chapter1", maps_dir=maps_dir, events_dir=events_dir)

    maps_dir, events_dir = write_map(
        tmp_path,
        {"rows": ["...", "..."], "spawns": [], "exits": []},
        {"events": {"E1": {"position": [1, 0]}, "E2": {"position": [1, 0]}}},
    )
    with pytest.raises(board.BoardError):
        board.load_map("chapter1", maps_dir=maps_dir, events_dir=events_dir)
