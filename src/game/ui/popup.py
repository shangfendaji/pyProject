"""事件弹窗的纯视图模型（v1.4，spec 3.2 / 3.4）。

两段式弹窗在界面上只有两种形态：描述态（列出四行结果表，只有触发者能点
「确定（掷骰）」）与结果态（骰点大字 + 判定结论，所有人可点「确定」）。
本模块只把状态机与广播里的字段整理成渲染层要的形状，不做掷骰结算、不依赖
pygame / socket：绘制在 `game.ui.render`，点击在 `game.ui.input`，状态推进由
控制器负责（单机走 `GameSession`，联机走 Host 广播）。
"""

from __future__ import annotations

POPUP_PROMPT = "prompt"
POPUP_RESULT = "result"

# 描述态结果表固定四行（纯文本、无 emoji）：大成功 / 成功 / 失败 / 大失败。
CRITICAL_SUCCESS_TEXT = "必然成功，效果翻倍"
CRITICAL_FAILURE_TEXT = "必然失败，惩罚翻倍"
BRANCH_LABELS = (
    ("critical_success", "大成功"),
    ("success", "成功"),
    ("failure", "失败"),
    ("critical_failure", "大失败"),
)


def branches_from_definition(definition):
    """事件定义 → 描述态四行结果表。

    成功 / 失败取 ``on_success`` / ``on_failure`` 的原文；大成功 / 大失败用
    spec 里的固定文案（效果翻倍、惩罚翻倍），无对应分支时为空串。
    """
    definition = definition or {}
    texts = {
        "critical_success": CRITICAL_SUCCESS_TEXT,
        "success": (definition.get("on_success") or {}).get("message", ""),
        "failure": (definition.get("on_failure") or {}).get("message", ""),
        "critical_failure": CRITICAL_FAILURE_TEXT,
    }
    return [
        {"key": key, "label": label, "text": texts[key]}
        for key, label in BRANCH_LABELS
    ]


def prompt_popup(pending_check, definition=None):
    """描述态弹窗：标题 / 描述 / 四行结果表 / 可掷骰的触发者。"""
    return {
        "state": POPUP_PROMPT,
        "event_id": pending_check.get("event_id"),
        "title": pending_check.get("title", ""),
        "description": pending_check.get("description", ""),
        "trigger_seat": pending_check.get("trigger_seat"),
        "branches": branches_from_definition(definition),
    }


def result_popup(result):
    """结果态弹窗：骰点 / 结论 / 结果文字（字段与 ``event_result`` 一致）。"""
    return {
        "state": POPUP_RESULT,
        "event_id": result.get("event_id"),
        "title": result.get("title", ""),
        "trigger_seat": result.get("trigger_seat"),
        "roll": result.get("roll"),
        "success": result.get("success"),
        "outcome": result.get("outcome"),
        "outcome_label": result.get("outcome_label", ""),
        "text": result.get("text", ""),
    }


def roll_text(popup):
    """骰点大字：``d20 = 15 + 感知 2 = 17``；无判定的纯叙事事件返回空串。"""
    roll = popup.get("roll")
    if not roll:
        return ""
    die = roll.get("die", "d20")
    value = roll.get("value")
    modifier = roll.get("modifier") or 0
    total = roll.get("total", value)
    if not modifier:
        return f"{die} = {value}"
    attribute = roll.get("attribute")
    if attribute:
        return f"{die} = {value} + {attribute} {modifier} = {total}"
    return f"{die} = {value} {modifier:+d} = {total}"


def can_confirm(popup, your_seat=None):
    """描述态「确定（掷骰）」是否可点：只有触发者能掷；单机（无座位）本机即触发者。"""
    if not popup or popup.get("state") != POPUP_PROMPT:
        return False
    return your_seat is None or your_seat == popup.get("trigger_seat")


def can_ack(popup):
    """结果态「确定」所有人可点。"""
    return bool(popup) and popup.get("state") == POPUP_RESULT
