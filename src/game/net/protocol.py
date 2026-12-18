"""消息协议：请求/广播指令的编码与解码。

帧格式：一行一条指令（UTF-8 JSON + 换行符），可直接抓包阅读，
编解码是纯函数，不依赖 socket，便于单元测试。
"""

import json

ENCODING = "utf-8"
FRAME_SEPARATOR = "\n"
_FRAME_SEPARATOR_BYTES = FRAME_SEPARATOR.encode(ENCODING)


class ProtocolError(ValueError):
    """协议层错误：帧编码非法、损坏或截断。"""


class TruncatedFrameError(ProtocolError):
    """字节流末尾有不完整的帧（缺少换行符）。"""


def encode_message(message):
    """把一条指令编码成一帧字节流（UTF-8 JSON + 换行）。"""
    if not isinstance(message, dict):
        raise ProtocolError(f"指令必须是对象，收到 {type(message).__name__}")
    payload = json.dumps(message, ensure_ascii=False, separators=(",", ":"))
    return (payload + FRAME_SEPARATOR).encode(ENCODING)


def decode_stream(stream):
    """把字节流拆成指令列表，一帧一条指令。

    末尾残留半帧（没有换行符）视为截断，抛 TruncatedFrameError；
    帧损坏（非法 UTF-8、非法 JSON、非对象、空帧）抛 ProtocolError。
    """
    frames = stream.split(_FRAME_SEPARATOR_BYTES)
    tail = frames.pop()  # 最后一个换行之后的残留
    if tail:
        raise TruncatedFrameError(f"末尾帧不完整，缺少换行符：{len(tail)} 字节")

    messages = []
    for frame_no, frame in enumerate(frames, start=1):
        if not frame:
            raise ProtocolError(f"第 {frame_no} 帧为空")
        try:
            text = frame.decode(ENCODING)
        except UnicodeDecodeError as exc:
            raise ProtocolError(f"第 {frame_no} 帧不是合法 UTF-8") from exc
        try:
            message = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ProtocolError(f"第 {frame_no} 帧不是合法 JSON：{exc.msg}") from exc
        if not isinstance(message, dict):
            raise ProtocolError(f"第 {frame_no} 帧不是指令对象")
        messages.append(message)
    return messages
