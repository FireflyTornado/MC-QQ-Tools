import asyncio

import emoji
from nonebot import get_driver, logger, on_message
from nonebot.adapters.onebot.v11 import Bot, GroupMessageEvent
from nonebot.adapters.onebot.v11.exception import OneBotV11AdapterException
from nonebot.typing import T_State

GROUP_ID = int(get_driver().config.target_group_id)


def find_reaction(text: str) -> str | None:
    if "贴" not in text:
        return None
    matches = emoji.emoji_list(text)
    for index, item in enumerate(matches):
        start = item["match_start"]
        if not text[:start].rstrip().endswith("贴"):
            continue
        end = item["match_end"]
        # Keep consecutive emoji together so unsupported sequences fail as a unit.
        for following in matches[index + 1:]:
            if text[end:following["match_start"]].strip(" \t\r\n\u200d\ufe0f"):
                break
            end = following["match_end"]
        return text[start:end]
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

    text = "".join(s.data["text"] if s.is_text() else "\0" for s in message)
    arg = find_reaction(text)
    if arg is None:
        return False
    state["reaction_target"] = target
    state["reaction_arg"] = arg
    return True


react = on_message(rule=match_reaction, priority=20, block=False)


@react.handle()
async def handle_reaction(bot: Bot, event: GroupMessageEvent, state: T_State) -> None:
    arg = state["reaction_arg"].removesuffix("\ufe0f")
    if len(arg) == 1 and emoji.is_emoji(arg):
        try:
            async with asyncio.timeout(10):
                await bot.call_api(
                    "set_msg_emoji_like",
                    message_id=state["reaction_target"],
                    emoji_id=str(ord(arg)),
                    set=True,
                )
            return
        except (OneBotV11AdapterException, TimeoutError) as exc:
            logger.warning(f"贴表情失败 ({type(exc).__name__})")
    await bot.send(event, "无法回应本 emoji", reply_message=True)
