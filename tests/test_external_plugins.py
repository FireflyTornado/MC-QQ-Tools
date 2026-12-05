import json
import os
import runpy
import subprocess
import sys
import tempfile
import unittest
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import nonebot
from nonebot.adapters.onebot.v11 import Adapter

BOT_DIR = Path(__file__).resolve().parents[1] / "bot"
sys.path.insert(0, str(BOT_DIR))

app_config = import_module("app_config")
component_config = import_module("component_config")


class ExternalPluginTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temporary)
        self.env_file = self.root / ".env"
        self.cwd = Path.cwd()
        self.messages = []
        handler = nonebot.logger.add(self.messages.append, format="{message}", level="INFO")
        self.addCleanup(nonebot.logger.remove, handler)
        self.enterContext(patch.object(app_config, "BOT_DIR", self.root))
        self.enterContext(patch.object(app_config, "ENV_FILE", self.env_file))
        self.enterContext(patch.object(component_config, "check_auth_database", side_effect=lambda value: value))
        self.startup = Mock()
        self.driver = self.startup.driver
        self.driver.config.log_level = "INFO"
        self.enterContext(patch.object(nonebot, "init", self.startup.init))
        self.enterContext(patch.object(nonebot, "get_driver", return_value=self.driver))
        self.enterContext(patch.object(nonebot, "load_plugin", self.startup.load_plugin))
        self.enterContext(patch.object(nonebot, "run", self.startup.run))
        self.loaded = self.enterContext(patch.object(nonebot, "get_plugin_by_module_name", return_value=None))
        self.outcomes = {}
        self.startup.load_plugin.side_effect = self.load_plugin

    def load_plugin(self, name):
        self.assertEqual(Path.cwd(), self.root)
        if name in self.outcomes:
            outcome = self.outcomes[name]
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return SimpleNamespace(module_name=name, module=self.startup.modules)

    def start(self, raw=None, *, auth=False, sudo=False, service_env=None):
        self.startup.reset_mock()
        self.messages.clear()
        lines = [
            "TARGET_GROUP_ID=12345",
            f"MC_AUTH_ENABLED={str(auth).lower()}",
            f"MC_SUDO_ENABLED={str(sudo).lower()}",
            "MC_NOTIFY_TOKEN=fixture-notify-token",
            "MC_SUDO_BOT_TOKEN=fixture-sudo-token",
            'MC_SUDO_QQ_IDS=["123"]',
        ]
        if raw is not None:
            lines.append(f"EXTERNAL_PLUGINS={raw}")
        self.env_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with patch.dict(os.environ, service_env or {}, clear=True):
            runpy.run_path(str(BOT_DIR / "bot.py"))
        self.assertEqual(Path.cwd(), self.cwd)
        self.startup.init.assert_called_once_with(
            _env_file=(self.env_file,), target_group_id=12345, onebot_v11_ws_urls=[], onebot_v11_access_token=None,
        )
        self.driver.register_adapter.assert_called_once_with(Adapter)
        self.startup.run.assert_not_called()
        self.assertEqual(
            [entry[0] for entry in self.startup.mock_calls[:2]], ["init", "driver.register_adapter"],
        )
        self.startup.modules.configure.assert_called_with(auth=auth, sudo=sudo)
        return [args[0] for args, _ in self.startup.load_plugin.call_args_list]

    def test_omitted_or_empty_keeps_builtin_startup_without_external_logs(self):
        for raw in (None, "[]"):
            with self.subTest(raw=raw):
                self.assertEqual(self.start(raw, auth=True, sudo=True), [
                    "plugins.qq_events", "plugins.qq_bindings", "plugins.qq_db",
                    "plugins.qq_sudo", "plugins.status_commands",
                ])
                self.assertFalse(self.messages)
                self.loaded.assert_not_called()

    def test_loads_a_single_plugin_after_builtins_in_every_component_mode(self):
        for auth, sudo in ((False, False), (True, False), (False, True), (True, True)):
            with self.subTest(auth=auth, sudo=sudo):
                expected = ["plugins.qq_events", "plugins.qq_bindings", "plugins.qq_db"] if auth else []
                if sudo:
                    expected.append("plugins.qq_sudo")
                self.assertEqual(self.start('["fixture_plugin"]', auth=auth, sudo=sudo),
                                 expected + ["plugins.status_commands", "fixture_plugin"])
                self.assertEqual(self.startup.mock_calls[-2:], [
                    call.modules.configure(auth=auth, sudo=sudo), call.load_plugin("fixture_plugin"),
                ])
                self.assertIn("加载成功 fixture_plugin", "".join(self.messages))

    def test_order_deduplication_and_process_environment_precedence(self):
        loaded = self.start('["ignored_plugin"]', service_env={
            "EXTERNAL_PLUGINS": '["some_package.first","second","some_package.first","third","second"]',
        })
        self.assertEqual(loaded, ["plugins.status_commands", "some_package.first", "second", "third"])
        self.assertIn("待加载 3 个插件", "".join(self.messages))
        self.assertIn("成功 3 个，失败 0 个", "".join(self.messages))

    def test_invalid_configs_skip_the_external_list_without_echoing_values(self):
        for raw in ("", '["private-fixture-value"', '"fixture_plugin"', "null", "{}", "[1]", '[""]',
                    '["../bad"]', '["C:/bad"]', '["https://example.invalid/plugin"]', '["package..bad"]',
                    '["bad --command"]', '["valid_plugin","package.import"]'):
            with self.subTest(raw=raw):
                self.assertEqual(self.start(raw), ["plugins.status_commands"])
                self.assertIn("本次跳过外部插件", "".join(self.messages))
                self.assertNotIn("private-fixture-value", "".join(self.messages))

    def test_builtin_and_entry_modules_are_reserved_even_when_components_are_disabled(self):
        loaded = self.start(json.dumps([
            "plugins.qq_events", "plugins.qq_sudo", "plugins.status_commands", "bot", "bot.bot", "valid_plugin",
        ]))
        self.assertEqual(loaded, ["plugins.status_commands", "valid_plugin"])
        self.assertIn("成功 1 个，失败 5 个", "".join(self.messages))

    def test_already_loaded_plugin_is_not_loaded_again(self):
        self.loaded.side_effect = lambda name: SimpleNamespace(module_name=name) if name == "dependency" else None
        self.assertEqual(self.start('["dependency","other"]'), ["plugins.status_commands", "other"])
        self.assertIn("dependency 已加载", "".join(self.messages))
        self.assertIn("成功 2 个，失败 0 个", "".join(self.messages))

    def test_loading_exceptions_and_none_do_not_block_later_plugins(self):
        self.outcomes.update(
            missing=ModuleNotFoundError("private-fixture-value"),
            duplicate=RuntimeError("private-fixture-value"),
            invalid_config=ValueError("private-fixture-value"),
            failed=None,
        )
        loaded = self.start('["missing","valid","duplicate","invalid_config","failed","last"]')
        self.assertEqual(loaded, [
            "plugins.status_commands", "missing", "valid", "duplicate", "invalid_config", "failed", "last",
        ])
        logs = "".join(self.messages)
        for name in self.outcomes:
            self.assertIn(f"加载失败 {name}", logs)
        self.assertIn("成功 2 个，失败 4 个", logs)
        self.assertNotIn("private-fixture-value", logs)


class NoneBotExternalPluginIntegrationTests(unittest.TestCase):
    def test_real_loader_reads_dotenv_and_isolates_import_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            runtime = root / "runtime"
            runtime.mkdir()
            (runtime / ".env").write_text(
                'TARGET_GROUP_ID=12345\nDRIVER=~websockets\nMC_AUTH_ENABLED=false\nMC_SUDO_ENABLED=false\n'
                'FIXTURE_SETTING=read-from-dotenv\n'
                'EXTERNAL_PLUGINS=["fixture_missing","fixture_import_error","fixture_invalid_config",'
                '"fixture_requiring","fixture_dependency"]\n',
                encoding="utf-8",
            )
            (root / "fixture_import_error.py").write_text("import fixture_missing_dependency\n", encoding="utf-8")
            (root / "fixture_invalid_config.py").write_text(
                'raise ValueError("private-fixture-value")\n', encoding="utf-8",
            )
            (root / "fixture_requiring.py").write_text(
                'from nonebot import require\nrequire("fixture_dependency")\n', encoding="utf-8",
            )
            (root / "fixture_dependency.py").write_text(
                "from pathlib import Path\n"
                "from nonebot import get_plugin_config\n"
                "from pydantic import BaseModel\n"
                "class Config(BaseModel):\n    fixture_setting: str\n"
                'with Path("fixture-output").open("a", encoding="utf-8") as output:\n'
                "    output.write(get_plugin_config(Config).fixture_setting)\n",
                encoding="utf-8",
            )
            entry = """
import os
import runpy
import sys
from pathlib import Path
from unittest.mock import patch

bot_dir, runtime = map(Path, sys.argv[1:])
sys.path[:0] = [str(bot_dir), str(runtime.parent)]
import app_config
app_config.BOT_DIR = runtime
app_config.ENV_FILE = runtime / ".env"
with patch.dict(os.environ, {}, clear=True):
    runpy.run_path(str(bot_dir / "bot.py"))
"""
            result = subprocess.run(
                [sys.executable, "-X", "utf8", "-c", entry, str(BOT_DIR), str(runtime)],
                cwd=root, check=False, capture_output=True, encoding="utf-8", timeout=30,
            )
            logs = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, logs)
            for name in ("fixture_missing", "fixture_import_error", "fixture_invalid_config"):
                self.assertIn(f"加载失败 {name}（", logs)
            self.assertIn("加载成功 fixture_requiring", logs)
            self.assertIn("fixture_dependency 已加载", logs)
            self.assertIn("成功 2 个，失败 3 个", logs)
            self.assertNotIn("private-fixture-value", logs)
            self.assertEqual((runtime / "fixture-output").read_text(encoding="utf-8"), "read-from-dotenv")


if __name__ == "__main__":
    unittest.main()
