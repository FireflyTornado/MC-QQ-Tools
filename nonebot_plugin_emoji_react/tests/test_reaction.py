import unittest
from unittest.mock import AsyncMock, patch

import nonebot
from nonebot.adapters.onebot.v11 import Adapter, Bot, GroupMessageEvent, Message, MessageSegment
from nonebot.adapters.onebot.v11.exception import ActionFailed


class ReactionTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        nonebot.init(driver="~websockets", target_group_id=123, _env_file=None)
        driver = nonebot.get_driver()
        driver.register_adapter(Adapter)
        cls.bot = Bot(driver._adapters[Adapter.get_name()], "888")
        plugin = nonebot.load_plugin("nonebot_plugin_emoji_react")
        assert plugin
        cls.plugin = plugin.module

    async def dispatch(self, text, *, group=123, mention=888, reply=True, error=None, result=None):
        msg = Message()
        if reply:
            msg += MessageSegment.reply(-42)
        if mention:
            msg += MessageSegment.at(mention)
        msg += MessageSegment.text(text) if isinstance(text, str) else text
        event = GroupMessageEvent(
            time=1, self_id=888, user_id=456, post_type="message", message_type="group",
            sub_type="normal", group_id=group, message_id=99, message=msg,
            raw_message=str(msg), font=0, sender={"user_id": 456},
        )
        event.message = Message(text)
        with patch.object(self.bot, "call_api", AsyncMock(side_effect=error, return_value=result)) as api, \
                patch.object(self.bot, "send", AsyncMock()) as send:
            state = {}
            if await self.plugin.react.rule(self.bot, event, state):
                await self.plugin.handle_reaction(self.bot, event, state)
            return api, send, event

    async def test_target_and_id(self):
        for text, code in [(" 贴 🎉 ", "127881"), ("贴㊗️", "12951"), ("贴 ❤️", "10084")]:
            api, send, _ = await self.dispatch(text)
            api.assert_awaited_once_with("set_msg_emoji_like", message_id=-42, emoji_id=code, set=True)
            send.assert_not_awaited()

    async def test_embedded(self):
        for text in ["给他贴🎉", "麻烦给他贴 🎉 谢谢", "贴纸不错，给他贴🎉吧！", "👍贴🎉，再贴🔥"]:
            api, send, _ = await self.dispatch(text)
            api.assert_awaited_once_with("set_msg_emoji_like", message_id=-42, emoji_id="127881", set=True)
            send.assert_not_awaited()

    async def test_ignore(self):
        for options in [dict(group=321), dict(mention=None), dict(mention=777), dict(reply=False)]:
            api, send, _ = await self.dispatch("贴 👍", **options)
            api.assert_not_awaited()
            send.assert_not_awaited()
        for text in ["贴", "贴纸很好看 👍", "你好", "贴 123", "给他贴个 👍"]:
            api, send, _ = await self.dispatch(text)
            api.assert_not_awaited()
            send.assert_not_awaited()

    async def test_faces(self):
        for code in (0, 76, 999):
            msg = MessageSegment.text("给他贴 ") + MessageSegment.face(code) + "谢谢"
            api, send, _ = await self.dispatch(msg)
            api.assert_awaited_once_with("set_msg_emoji_like", message_id=-42, emoji_id=str(code), set=True)
            send.assert_not_awaited()
        api, send, event = await self.dispatch(msg, error=ActionFailed(retcode=1))
        api.assert_awaited_once()
        send.assert_awaited_once_with(event, "无法回应本 emoji", reply_message=True)

    async def test_sequences(self):
        for value in ["👨‍👩‍👧‍👦", "👍🏽", "🇨🇳", "1️⃣", "👩‍💻"]:
            api, send, event = await self.dispatch(f"给他贴{value}谢谢", result=False)
            api.assert_awaited_once_with("set_msg_emoji_like", message_id=-42, emoji_id=value, set=True)
            send.assert_awaited_once_with(event, "无法回应本 emoji", reply_message=True)

    async def test_unknown_symbol(self):
        with patch.object(self.plugin.emoji, "emoji_list", return_value=[]):
            api, send, _ = await self.dispatch("贴🎉")
            api.assert_awaited_once_with("set_msg_emoji_like", message_id=-42, emoji_id="127881", set=True)
            send.assert_not_awaited()

    async def test_unsupported(self):
        for text in ["贴 👍🔥", MessageSegment.text("贴 🎉") + MessageSegment.face(76)]:
            api, send, event = await self.dispatch(text)
            api.assert_not_awaited()
            send.assert_awaited_once_with(event, "无法回应本 emoji", reply_message=True)

    async def test_failure(self):
        for result in [{"retcode": 1}, {"status": "failed"}, {"success": False}]:
            api, send, event = await self.dispatch("贴 👍", result=result)
            api.assert_awaited_once()
            send.assert_awaited_once_with(event, "无法回应本 emoji", reply_message=True)
        for error in [ActionFailed(retcode=1), TimeoutError()]:
            api, send, event = await self.dispatch("贴 👍", error=error)
            api.assert_awaited_once()
            send.assert_awaited_once_with(event, "无法回应本 emoji", reply_message=True)
