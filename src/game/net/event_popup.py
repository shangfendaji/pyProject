"""事件弹窗三态状态机（Host 侧，纯模型，不依赖 socket）。

两段式事件弹窗由 Host 持有状态并广播，客户端只渲染：
``event_prompt``（描述，触发者可确定）→ 触发者 ``event_confirm`` → Host 掷骰
→ ``event_result``（结果）→ 全体 ``event_ack`` → ``event_close``。

本模块只描述状态与消息形状，不做掷骰结算：确认后由服务器调用注入的结算回调
（谢诗祺的两段式结算接入后替换）产出结果字段，再写回本状态机广播。
消息字段与拒绝情形见 docs/specs/shangfendaji/UI设计稿与网络协议.md 3.4。
"""

from __future__ import annotations

EVENT_PROMPT = "event_prompt"
EVENT_CONFIRM = "event_confirm"
EVENT_RESULT = "event_result"
EVENT_ACK = "event_ack"
EVENT_CLOSE = "event_close"

STATE_PROMPT = "prompt"
STATE_RESULT = "result"


class PopupError(RuntimeError):
    """弹窗操作不合法：重复打开、非触发者确认、结果未产生等。"""


class EventPopup:
    """一次事件弹窗的生命周期：描述态 → 结果态 → 关闭。"""

    def __init__(self):
        self.state = None
        self.event_id = None
        self.title = ""
        self.description = ""
        self.branches = []
        self.trigger_seat = None
        self.result = None
        self.acked = set()
        self._required = set()

    @property
    def active(self):
        return self.state is not None

    def open(
        self,
        event_id,
        *,
        title="",
        description="",
        branches=None,
        trigger_seat=None,
    ):
        """进入描述态，返回广播用的 ``event_prompt``；已有弹窗未关闭时抛错。"""
        if self.active:
            raise PopupError(f"事件弹窗未关闭：{self.event_id}")
        if not isinstance(event_id, str) or not event_id:
            raise PopupError("事件弹窗缺少 event_id")
        self.state = STATE_PROMPT
        self.event_id = event_id
        self.title = title
        self.description = description
        self.branches = [dict(branch) for branch in branches or []]
        self.trigger_seat = trigger_seat
        self.result = None
        self.acked = set()
        self._required = set()
        return self.prompt_message()

    def prompt_message(self):
        return {
            "type": EVENT_PROMPT,
            "event_id": self.event_id,
            "title": self.title,
            "description": self.description,
            "branches": [dict(branch) for branch in self.branches],
            "trigger_seat": self.trigger_seat,
        }

    def confirm(self, seat, event_id=None):
        """校验触发者并返回广播用的 ``event_confirm``。

        不改状态：掷骰由服务器在确认后执行，结算失败时弹窗仍停在描述态可重试。
        """
        self._require_active()
        if event_id is not None and event_id != self.event_id:
            raise PopupError("事件不匹配")
        if self.state != STATE_PROMPT:
            raise PopupError("事件结果已产生，请点击确定关闭")
        if seat != self.trigger_seat:
            raise PopupError("只有触发者可以掷骰")
        return {
            "type": EVENT_CONFIRM,
            "event_id": self.event_id,
            "trigger_seat": self.trigger_seat,
        }

    def set_result(self, result, seats=()):
        """写入 Host 掷骰结果并进入结果态，返回广播用的 ``event_result``。

        ``seats`` 是结果产生时在场的座位，全部 ack 后才关闭弹窗。
        """
        if not self.active:
            raise PopupError("当前没有事件弹窗")
        if self.state != STATE_PROMPT:
            raise PopupError("事件结果已产生")
        if not isinstance(result, dict):
            raise PopupError("事件结果必须是对象")
        self.result = dict(result)
        self._required = set(seats)
        self.acked = set()
        self.state = STATE_RESULT
        return self.result_message()

    def result_message(self):
        return {
            "type": EVENT_RESULT,
            "event_id": self.event_id,
            "title": self.title,
            "trigger_seat": self.trigger_seat,
            "roll": self.result.get("roll"),
            "success": self.result.get("success"),
            "outcome": self.result.get("outcome"),
            "outcome_label": self.result.get("outcome_label"),
            "text": self.result.get("text", ""),
        }

    def ack(self, seat, event_id=None):
        """记录一名玩家的「确定」，返回是否全员确认（重复 ack 幂等）。"""
        self._require_active()
        if event_id is not None and event_id != self.event_id:
            raise PopupError("事件不匹配")
        if self.state != STATE_RESULT:
            raise PopupError("事件结果尚未产生")
        self.acked.add(seat)
        return self.all_acked

    @property
    def all_acked(self):
        return self._required.issubset(self.acked)

    def close_message(self):
        return {
            "type": EVENT_CLOSE,
            "event_id": self.event_id,
            "acked": sorted(self.acked),
        }

    def drop_seat(self, seat):
        """某 seat 掉线：描述态触发者离开则关闭；结果态不再要求该 seat 确认。

        返回需要广播的 ``event_close``；弹窗还要继续等其他人确认时返回 None。
        """
        if not self.active:
            return None
        if self.state == STATE_PROMPT:
            if seat != self.trigger_seat:
                return None
        else:
            self._required.discard(seat)
            if not self.all_acked:
                return None
        message = self.close_message()
        self.clear()
        return message

    def clear(self):
        self.state = None
        self.event_id = None
        self.title = ""
        self.description = ""
        self.branches = []
        self.trigger_seat = None
        self.result = None
        self.acked = set()
        self._required = set()

    def _require_active(self):
        if not self.active:
            raise PopupError("当前没有事件弹窗")
