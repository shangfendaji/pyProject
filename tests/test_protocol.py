"""协议编解码测试：指令对象编码为字节流后能无损还原。"""

import pytest

from game.net import protocol


def test_single_message_round_trip():
    message = {"type": "move", "seat": 0, "to": [3, 4]}

    encoded = protocol.encode_message(message)
    decoded = protocol.decode_stream(encoded)

    assert decoded == [message]


def test_multiple_messages_keep_order():
    messages = [
        {"type": "move", "seat": 1, "path": [[2, 3], [2, 4]]},
        {"type": "action", "action": "investigate", "at": [2, 4]},
        {"type": "event", "event_id": "chapter1-trap-01", "spawn_request": {"enemy": "杂兵", "count": 2}},
        {"type": "broadcast", "hp": 12, "log": ["战士 命中 杂兵#1", "杂兵#1 倒地"]},
    ]

    stream = b"".join(protocol.encode_message(m) for m in messages)

    assert protocol.decode_stream(stream) == messages


def test_empty_stream_yields_no_messages():
    assert protocol.decode_stream(b"") == []


def test_truncated_frame_raises():
    with pytest.raises(protocol.TruncatedFrameError):
        protocol.decode_stream(b'{"type":"move","to":[1,2]}')


def test_corrupted_json_frame_raises():
    with pytest.raises(protocol.ProtocolError):
        protocol.decode_stream(b'{"type":"move",}\n')


def test_invalid_utf8_frame_raises():
    with pytest.raises(protocol.ProtocolError):
        protocol.decode_stream(b'\xff\xfe\n')


def test_non_object_frame_raises():
    with pytest.raises(protocol.ProtocolError):
        protocol.decode_stream(b'["not","an","intent"]\n')


def test_encode_rejects_non_object():
    with pytest.raises(protocol.ProtocolError):
        protocol.encode_message(["move", 0, [3, 4]])
