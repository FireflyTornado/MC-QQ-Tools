# QQ 群消息贴表情

在宿主配置的目标群里，选择一条消息并点击「回复」，通过 QQ 的 @ 菜单选中机器人，再输入 `贴 🎉` 或在「给他贴」后从 QQ 面板选择一个原生表情。所有群成员都可以使用。成功时机器人只给被引用的消息贴表情。接口报错或超时时，机器人引用指令回复「无法回应本 emoji」。

从 0.1.1 起，消息里任意位置出现「贴 + 一个 emoji」即可，例如「给他贴🎉」「麻烦给他贴 🎉 谢谢」。中间可以有空白，不能插入其他文字。多处匹配时只处理第一处。

## 安装

生产环境推荐使用[仓库升级工具](../../docs/deployment.md#仓库管理的插件)。先按下文配置 `EXTERNAL_PLUGINS`，再运行 `--check` 核对计划并用 `--apply` 安装。已安装 0.2.0 的服务器可直接沿用。

### 手工安装

在已部署的 MC-QQ-Tools 仓库根目录，使用运行 Bot 的 Python 虚拟环境。以下命令沿用项目的 Linux 部署路径。

```sh
cd /opt/mc-qq-auth
sudo bot/.venv/bin/python -m pip install -r requirements.txt ./plugins/nonebot_plugin_emoji_react
sudo bot/.venv/bin/python -m pip check
```

如果只上传了预构建的 wheel，将安装命令最后的目录替换为 wheel 文件路径。pip 会安装额外的 emoji 依赖。Windows 下激活 Bot 的虚拟环境后可执行 `python -m pip install -r requirements.txt ./plugins/nonebot_plugin_emoji_react`。

在 `bot/.env` 的 `EXTERNAL_PLUGINS` 数组中加入模块名，保留其他插件。只启用本插件时可写成

```dotenv
EXTERNAL_PLUGINS=["nonebot_plugin_emoji_react"]
```

如果服务环境也设置了同名变量，请同步更新优先级更高的服务环境。重启 Bot 并检查加载日志。

```sh
sudo systemctl restart mc-qq-bot.service
sudo journalctl -u mc-qq-bot.service -b -n 100 --no-pager
```

确认日志中有 `[EXTERNAL_PLUGINS] 加载成功 nonebot_plugin_emoji_react`，并且 OneBot 已连接 NapCat。停用时从数组移除该模块名并重启。

## 支持范围

- 只读取原始消息中的引用和真实 @ 段。单纯回复、手打机器人昵称、普通聊天、其他群的消息都会忽略。
- 从 0.2.0 起，QQ 原生 `face` 消息段直接使用其 ID。手打的表情名称、图片和自定义贴纸没有可用的 face ID，不触发。
- 单码点 emoji（可带样式选择符）使用十进制码点。即使本机 emoji 库未收录，也会尝试部分新图形符号区间内的字符。
- 肤色、国旗、家庭等组合表情会作为完整字符串传给 `set_msg_emoji_like` 的 `emoji_id`，这是兼容性尝试，无法保证 NapCat 支持。插件不会自行截取首字符。一次紧跟多个独立表情（如 `贴 👍🔥`）仍会提示失败。
- 以 OneBot 接口返回为准。若 NapCat 报成功但 QQ 未显示，插件无法识别。连接中断时失败提示也可能无法发出。

## 开发验证

在已安装宿主依赖和插件的测试环境中，从仓库根目录执行

```sh
python -m unittest discover -s plugins/nonebot_plugin_emoji_react/tests -v
python -m pip wheel --no-deps ./plugins/nonebot_plugin_emoji_react -w ./plugins/nonebot_plugin_emoji_react/dist
```
