# MC-QQ-Tools

MC-QQ-Tools 为 Minecraft Java 服务器提供两套可独立启用的工具，按需共用 NapCat、Bot 和 FastAPI。

| 组件 | 用途 |
| --- | --- |
| **MCQQAuth** 插件 | 在 QQ 群绑定游戏 ID，通过 HTTPS 快照和 WSS 同步授权名单，管理游戏服准入与封禁联动。 |
| **MCQQSudo** 模组 | 从 QQ 群提交获准的 Minecraft 指令，在群内回显执行结果和后续输出。 |

## 功能状态

| 功能 | 状态 | 验证范围 |
| --- | --- | --- |
| QQ 绑定、查询、解绑的业务逻辑 | 已实现且已测试 | 回归测试覆盖 SQLite 写入、查询、撤销、大小写去重和授权版本更新。 |
| SQLite 初始化、迁移与授权 API | 已实现且已测试 | 回归测试使用临时数据库和合成配置，覆盖快照、Bearer 鉴权、WebSocket 消息及通知失败后的提交保留。 |
| 目标 QQ 群退群自动撤权与成员对账 | 已实现，本地模拟测试 | 主动退群和被移出群均会撤权，OneBot 连接后补查离线期间遗漏的事件。真实 NapCat 事件与成员列表待验证。 |
| Minecraft 插件观察、入服公告与白名单 | 已实现，本地模拟测试 | 覆盖 HTTPS/WSS 同步、重连、公告交互、登录拦截和在线踢出调度。真实 Mohist 面板服验收待进行。 |

## 系统架构与技术栈

**QQ 群 → NapCat → NoneBot2 → FastAPI → Minecraft**

NapCat、Bot 和 FastAPI 部署在同一台主机，Minecraft 服务端在另一台主机。MCQQAuth 使用 SQLite 保存授权数据，游戏端通过 HTTPS 获取完整名单，通过 WSS 接收刷新通知。MCQQSudo 使用独立 WSS 通道收发指令和回执。两个游戏端组件分别构建，目标服务端为 Mohist 1.20.1。详见 [架构说明](docs/architecture.md)。

## QQ 群使用方式

所有指令均在目标群使用。

| 中文 | English | 行为 |
| --- | --- | --- |
| `/绑定 Steve` | `/bind Steve` | 将当前 QQ 账号绑定到游戏 ID `Steve`。 |
| `/我的绑定` | `/binding` | 查看当前绑定。 |
| `/解绑` | `/unbind` | 解除当前绑定。 |
| `/认证测试` | `/ping` | 查看本机 API 的健康检查状态码和请求耗时。 |
| `/帮助` | `/help` | 查看双语指令及权限。 |
| `/授权对账` | `/reconcile` | 超级用户专用。核对群成员并撤销已离群的绑定。 |
| `/信息` | `/info` | 超级用户专用。查看 Bot、API、已启用组件的 WSS 连接和主机状态。 |
| `/db` | `/db` | 超级用户专用。查看手动管理绑定的用法。 |
| `/sudo list` | `/sudo list` | 指定 QQ 号专用。执行服务端已开放的单条命令并在群内回显。默认关闭。 |

`/db add 123456789 Steve` 为目标群成员添加绑定。`/db get 123456789` 或 `/db get Steve` 可按 QQ 号或游戏名查看绑定及其状态。查询结果优先显示群名片，群名片为空时显示 QQ 昵称，两者都取不到时照常显示 QQ 号。`/db rm Steve` 或 `/db rm 123456789` 仅删除有效绑定。封禁冻结时须先在游戏服解封，等待成员核实后再试。纯数字同时匹配两条绑定时，用 `qq:123456789` 或 `mc:123456789` 指定查询或删除目标。结果在目标群回显。

`/sudo` 由 Mohist 1.20.1 服务端模组 `MCQQSudo` 执行并采集输出。一次只受理一条指令，等待执行回执最多 30 秒。管理员按命令前缀编辑默认留空的 `sudo-allowlist.txt`。群内所有成员都能看到回显。启用方法见 [QQ群管理指令](docs/deployment.md#qq群管理指令)。

机器人回复、欢迎语、退群及移出通知、状态图标题和标签都可以在 `bot/messages.yml` 中自定义。入群、主动退群和被移出群的通知独立设置，默认关闭，授权与撤权照常执行。状态图左列显示 Bot 账号、采集时间和系统资源，右列显示服务链路。启用授权时还会显示有效绑定数和封禁记录数。采集时间使用 Bot 服务器的当地时间。默认文案与可用占位符见 [配置模板](bot/messages.example.yml)，创建配置和重启步骤见 [部署说明](docs/deployment.md#机器人文案与群通知)。

请绑定服务端实际收到的登录名。游戏名须由英文字母、数字或下划线组成，最多 16 位，支持 1 位和 2 位的短名。显示保留原有大小写，名称占用检查使用小写。

## 快速开始

在仓库根目录创建 Python 3.12 环境并运行回归测试。测试自带合成配置和临时数据库。

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

全新开发目录可初始化数据库并单独启动本机 API。下面的群号和 Token 仅为演示数据。

```sh
python bot/migrate.py
TARGET_GROUP_ID=1 MC_API_TOKEN=demo-api-token MC_NOTIFY_TOKEN=demo-notify-token \
  python -m uvicorn --app-dir bot mc_api:app --host 127.0.0.1 --port 18765
```

另开一个终端运行 `curl --fail http://127.0.0.1:18765/internal/health` 检查进程。需要接入 NapCat、配置 Bot 或编译插件时，按 [部署与构建说明](docs/deployment.md) 操作。

## 外部 NoneBot2 插件

仓库维护的插件统一放在 `plugins/<模块名>/`，例如 [Emoji React](plugins/nonebot_plugin_emoji_react/README.md)。将模块名加入 `EXTERNAL_PLUGINS` 后，使用现有的 `deploy/update.sh --check` 查看安装计划，审核目标提交后再用 `--apply` 安装或升级。未启用的插件不会自动安装，已安装的更高版本会保留。详见[仓库插件部署说明](docs/deployment.md#仓库管理的插件)。

可信的第三方插件可以独立安装到 Bot 的虚拟环境。安装后，在 `bot/.env` 的 `EXTERNAL_PLUGINS` 中填入 Python 模块名的 JSON 数组并重启 Bot。例如填写 `EXTERNAL_PLUGINS=["your_plugin"]`，将 `your_plugin` 替换为已安装插件的模块名。列表按各模块首次出现的顺序加载。省略该项或设置为 `[]` 时关闭外部插件加载。

外部插件与 Bot 共享进程权限，依赖也与 FastAPI 共用虚拟环境。仅安装可信来源的插件。安装、独立升级、禁用、卸载和故障排查见 [外部插件部署说明](docs/deployment.md#外部-nonebot2-插件)。

## Minecraft 授权插件 0.8.0

- `OBSERVE` 同步授权名单并记录入服判断。只有成功入服且确认未授权的玩家才会收到可关闭的 QQ 绑定公告。授权服务故障和撤权均允许玩家继续游玩。
- `ENFORCE` 对新登录执行白名单检查，在服务未就绪时拒绝准入，并按已确认的新名单移出失去授权的在线玩家。

管理员可用 `/mcqqauth mode` 查询模式，用 `/mcqqauth mode observe` 或 `/mcqqauth mode enforce` 在线切换。现有 HTTPS/WSS 连接和授权名单继续使用，保存后的模式会在重启时恢复。开启强制模式时，已在线的未授权或状态未知玩家获得当前连接的豁免。需要立即检查在线玩家时，可在授权就绪后执行 `/mcqqauth mode enforce --kick-online`。

新安装默认启用机器人名称豁免。旧配置缺少此项时关闭。升级时将以下内容加入插件 `config.yml` 顶层并重启，用 `/mcqqauth mode` 查看生效范围。

```yaml
fake-players:
  enabled: true
  prefix: "[AI]_"
  min-id: 1
  max-id: 128
  digits: 3
```

**仅凭名称放行，请先确认外部玩家无法冒用这些名称。** 前缀区分大小写，后接固定位数的 ASCII 数字，包含两端编号。以上配置匹配 `[AI]_001` 至 `[AI]_128`。匹配者在授权服务离线时也跳过 QQ 准入检查，不参与在线复查、`--kick-online` 统计或观察提醒。原版封禁和其他插件限制仍然有效。

设置 `enabled: false` 可关闭。启用时需提供非空前缀、正整数编号范围和足以容纳最大编号的位数（最多 10 位）。参数无效时插件会警告并关闭豁免。

新安装默认使用 `OBSERVE`。旧配置缺少 `mode` 时继续使用 `ENFORCE`。从 0.3.2 升级可沿用现有配置，继续支持服务端 Ping/Pong 和 1–16 位游戏名。公告、Token 等设置在启动时读取。操作与回滚步骤见 [Minecraft 插件部署说明](docs/deployment.md#minecraft-插件构建)。

## 安全边界

- 当前模型将 QQ 账号与离线服玩家名关联。玩家名可以被冒用，QQ 群绑定无法证明 Minecraft 账号归属。生产服务器应保留独立的游戏登录身份认证。
- Token、QQ 登录会话、运行配置和数据库应保存在受保护的运行目录，排除在 Git 跟踪之外。
- 内部通知接口 `POST /internal/mc/notify` 仅允许本机或受信私网访问。异地主机使用的快照和 WebSocket 应经 HTTPS/WSS 代理并使用 API Token。

## 文档

- [部署与构建](docs/deployment.md)
- [系统架构与授权同步](docs/architecture.md)
- [HTTP 与 WebSocket API](docs/api.md)

## 许可证

项目的开源许可证尚未确定。
