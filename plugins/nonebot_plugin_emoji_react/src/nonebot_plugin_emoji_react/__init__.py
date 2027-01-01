import asyncio
import re

import emoji
from nonebot import get_driver, logger, on_message
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent, Message
from nonebot.adapters.onebot.v11.exception import OneBotV11AdapterException
from nonebot.typing import T_State

GROUP_ID = int(get_driver().config.target_group_id)


# Also try symbols in newer pictographic blocks missing from the installed emoji data.
PICTOGRAPH = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27BF]")
COMMAND = re.compile(r"贴\s*")


def find_reaction(message: Message) -> str | None:
    """None means no command; an empty ID means an invalid reaction request."""
    parts = []
    faces = {}
    offset = 0
    for segment in message:
        if segment.type == "face":
            faces[offset] = str(segment.data.get("id", ""))
        # Keep non-text segments separate, even when text contains literal CQ codes.
        part = segment.data["text"] if segment.is_text() else "\0"
        parts.append(part)
        offset += len(part)
    text = "".join(parts)
    if "贴" not in text:
        return None
    spans = {item["match_start"]: item["match_end"] for item in emoji.emoji_list(text)}

    def symbol_end(pos: int) -> int | None:
        if pos in faces:
            return pos + 1
        if pos in spans:
            return spans[pos]
        if PICTOGRAPH.match(text, pos):
            return pos + 1
        return None

    for command in COMMAND.finditer(text):
        start = command.end()
        end = symbol_end(start)
        if end is None:
            continue
        if start in faces:
            value = faces[start]
            reaction_id = value if value.isascii() and value.isdigit() else ""
        else:
            # Preserve unlisted ZWJ sequences, modifiers and tag flags as one candidate.
            while end < len(text):
                ch = text[end]
                if ch in "\ufe0e\ufe0f" or "🏻" <= ch <= "🏿" or "\U000e0020" <= ch <= "\U000e007f":
                    end += 1
                elif ch == "\u200d" and end + 1 not in faces and (joined := symbol_end(end + 1)):
                    end = joined
                else:
                    break
            value = text[start:end]
            base = value.rstrip("\ufe0f\ufe0e")
            reaction_id = str(ord(base)) if len(base) == 1 else value
        while end < len(text) and text[end].isspace():
            end += 1
        return "" if symbol_end(end) is not None else reaction_id
    return None


async def match_reaction(event: GroupMessageEvent, state: T_State) -> bool:
    if event.group_id != GROUP_ID or event.user_id == event.self_id:
        return False

    # OneBot may remove the reply and mentions from event.message before matching.
    message = event.original_message
    if not any(str(at.data.get("qq")) == str(event.self_id) for at in message["at"]):
        return False
    replies = message["reply"]
    if len(replies) != 1:
        return False
    try:
        target = int(replies[0].data["id"])
    except (KeyError, TypeError, ValueError):
        return False

    reaction_id = find_reaction(message)
    if reaction_id is None:
        return False
    state["reaction_target"] = target
    state["reaction_id"] = reaction_id
    return True


react = on_message(rule=match_reaction, priority=20, block=False)


@react.handle()
async def handle_reaction(bot: Bot, event: GroupMessageEvent, state: T_State) -> None:
    reaction_id = state["reaction_id"]
    if reaction_id:
        try:
            async with asyncio.timeout(10):
                result = await bot.call_api(
                    "set_msg_emoji_like",
                    message_id=state["reaction_target"],
                    emoji_id=reaction_id,
                    set=True,
                )
            # OneBot normally returns None on success and raises for failed actions.
            if result is not False and not (isinstance(result, dict) and (
                result.get("success") is False or result.get("status") == "failed"
                or result.get("retcode", 0) not in (0, "0")
            )):
                return
        except (OneBotV11AdapterException, TimeoutError) as exc:
            logger.warning(f"贴表情失败 ({type(exc).__name__})")
    await bot.send(event, "无法回应本 emoji", reply_message=True)
