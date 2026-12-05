import json
import keyword
from contextlib import chdir

import nonebot
from nonebot.adapters.onebot.v11 import Adapter

from app_config import (
    BOT_DIR,
    ENV_FILE,
    ConfigError,
    load_config,
    onebot_ws_urls,
    require_token,
    target_group_id,
)
from component_config import check_auth_database, read_components


def _read_external_plugins(raw: str | None) -> list[str]:
    if raw is None:
        return []
    try:
        plugins = json.loads(raw)
    except (ValueError, RecursionError):
        plugins = None
    if not isinstance(plugins, list):
        raise ConfigError("必须是 Python 模块名字符串的 JSON 数组")
    for index, name in enumerate(plugins, start=1):
        if not isinstance(name, str) or not all(
            part.isidentifier() and not keyword.iskeyword(part) for part in name.split(".")
        ):
            raise ConfigError(f"第 {index} 项必须是有效的 Python 模块名")
    return list(dict.fromkeys(plugins))


def _load_external_plugins(raw: str | None) -> None:
    logger = nonebot.logger
    try:
        plugins = _read_external_plugins(raw)
    except ConfigError as exc:
        logger.warning(f"[EXTERNAL_PLUGINS] {exc}，本次跳过外部插件")
        return
    if not plugins:
        return

    logger.info(f"[EXTERNAL_PLUGINS] 待加载 {len(plugins)} 个插件")
    succeeded = 0
    # NoneBot logs raw import exceptions, which may contain plugin config values.
    logger.disable("nonebot.plugin.manager")
    try:
        for name in plugins:
            if name.split(".", 1)[0] in ("bot", "plugins"):
                logger.error(f"[EXTERNAL_PLUGINS] 加载失败 {name}（宿主保留的模块）")
                continue
            loaded = nonebot.get_plugin_by_module_name(name)
            if loaded is not None and loaded.module_name == name:
                logger.info(f"[EXTERNAL_PLUGINS] {name} 已加载，跳过重复加载")
                succeeded += 1
                continue
            try:
                plugin = nonebot.load_plugin(name)
            except (ImportError, OSError, RuntimeError, ValueError) as exc:
                logger.error(f"[EXTERNAL_PLUGINS] 加载失败 {name}（{type(exc).__name__}）")
                continue
            if plugin is None:
                logger.error(f"[EXTERNAL_PLUGINS] 加载失败 {name}（NoneBot 未能导入，请检查安装、依赖和插件配置）")
                continue
            logger.info(f"[EXTERNAL_PLUGINS] 加载成功 {name}")
            succeeded += 1
    finally:
        logger.enable("nonebot.plugin.manager")
    logger.info(f"[EXTERNAL_PLUGINS] 完成，成功 {succeeded} 个，失败 {len(plugins) - succeeded} 个")


def init_bot() -> None:
    config = load_config()
    group_id = target_group_id(config)
    ws_urls = onebot_ws_urls(config)
    components = check_auth_database(read_components(config, for_api=False))
    access_token = None
    if config.get("ONEBOT_ACCESS_TOKEN"):
        access_token = require_token(config, "ONEBOT_ACCESS_TOKEN")

    # NoneBot resolves plugin module names and its own Env relative to cwd.
    with chdir(BOT_DIR):
        # NoneBot can log the full config at DEBUG/TRACE during initialization.
        nonebot.logger.disable("nonebot")
        try:
            nonebot.init(
                _env_file=(ENV_FILE,),
                target_group_id=group_id,
                onebot_v11_ws_urls=ws_urls,
                onebot_v11_access_token=access_token,
            )
            driver = nonebot.get_driver()
            if isinstance(driver.config.log_level, str):
                nonebot.logger.level(driver.config.log_level)
            driver.register_adapter(Adapter)
        except (AttributeError, ImportError, KeyError, RuntimeError, ValueError):
            raise ConfigError("NoneBot 初始化失败，请检查 DRIVER、LOG_LEVEL 和 OneBot 配置") from None
        finally:
            nonebot.logger.enable("nonebot")

        auth_enabled = False
        sudo_enabled = False
        if components.auth is not None:
            auth_plugins = [nonebot.load_plugin(f"plugins.{name}") for name in ("qq_events", "qq_bindings", "qq_db")]
            auth_enabled = all(plugin is not None for plugin in auth_plugins)
        if components.sudo is not None and components.sudo_output is not None:
            plugin = nonebot.load_plugin("plugins.qq_sudo")
            if plugin is not None:
                plugin.module.configure(components.sudo, components.sudo_output)
                sudo_enabled = True
        status = nonebot.load_plugin("plugins.status_commands")
        if status is not None:
            status.module.configure(auth=auth_enabled, sudo=sudo_enabled)
        print(f"MC-QQ-Tools components: auth={int(auth_enabled)} sudo={int(sudo_enabled)}", flush=True)
        _load_external_plugins(config.get("EXTERNAL_PLUGINS"))


init_bot()

if __name__ == "__main__":
    nonebot.run()
