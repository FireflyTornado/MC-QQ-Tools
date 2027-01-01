import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from deploy import plugin_update as updater

MODULE = "nonebot_plugin_demo"


def demo(version, source="tree"):
    return updater.Plugin("nonebot-plugin-demo", updater.Version(version), source)


class PluginTests(unittest.TestCase):
    def run_plan(self, old, target, enabled, local):
        result, messages = io.StringIO(), io.StringIO()
        with (patch.object(updater, "discover", side_effect=[old, target]),
              patch.object(updater, "installed", return_value=local),
              redirect_stdout(result), redirect_stderr(messages)):
            updater.plan("previous", "target", enabled)
        return result.getvalue().splitlines(), messages.getvalue()

    def test_only_upgrade_enabled_older_packages(self):
        new = {MODULE: demo("0.10.0")}
        for version, action in [(None, "install"), ("0.9", "upgrade"),
                                ("0.10", "current"), ("0.11", "no downgrade")]:
            with self.subTest(version=version):
                local = updater.Version(version) if version else None
                modules, messages = self.run_plan({}, new, [MODULE, "other"], local)
                self.assertEqual(modules, [MODULE] if action in ("install", "upgrade") else [])
                self.assertIn(action, messages)
                self.assertIn("other: external; retain", messages)
        modules, messages = self.run_plan({}, new, [], None)
        self.assertFalse(modules)
        self.assertIn("disabled", messages)
        modules, messages = self.run_plan(new, {}, [MODULE], None)
        self.assertFalse(modules)
        self.assertIn("removed", messages)

    def test_unchanged_version_warns_on_code_changes(self):
        modules, messages = self.run_plan({MODULE: demo("1", "old")}, {MODULE: demo("1")},
                                          [MODULE], updater.Version("1"))
        self.assertFalse(modules)
        self.assertIn("without version bump", messages)

    def test_manifest_validation_without_imports(self):
        root = "plugins/" + MODULE
        tree = (f"100644 blob a\t{root}/pyproject.toml\0"
                f"100644 blob b\t{root}/src/{MODULE}/__init__.py\0").encode()
        manifest = b'[project]\nname="nonebot-plugin-demo"\nversion="1"\n'
        with patch.object(updater, "git", side_effect=[tree, manifest, b"tree\n"]):
            self.assertEqual(updater.discover("target"), {MODULE: demo("1")})
        for bad in [manifest.replace(b"demo", b"other"), manifest.replace(b'"1"', b'"invalid"'),
                    manifest + b'dependencies=["thing @ https://example.invalid/bad.whl"]']:
            with patch.object(updater, "git", side_effect=[tree, bad]), self.assertRaises(ValueError):
                updater.discover("target")
        with patch.object(updater, "git", return_value=tree.replace(b"100644", b"120000")):
            with self.assertRaises(ValueError):
                updater.discover("target")

    def test_prepare_resolves_then_checks_offline(self):
        calls = []
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            (tmp / "requirements.txt").write_text("host==1\n")
            (tmp / "wheels").mkdir()
            archive = io.BytesIO()
            with updater.tarfile.open(fileobj=archive, mode="w"):
                pass

            def fake_pip(*args):
                calls.append(args)
                if args[0] == "wheel":
                    (tmp / "built" / f"{MODULE}-1-py3-none-any.whl").touch()
                if "--report" in args:
                    report = {"install": [
                        {"metadata": {"name": MODULE, "version": "1"}, "is_direct": True},
                        {"metadata": {"name": "extra", "version": "2"}, "is_direct": False},
                    ]}
                    (tmp / "report.json").write_text(json.dumps(report))

            with (patch.object(updater, "git", return_value=archive.getvalue()),
                  patch.object(updater, "discover", return_value={MODULE: demo("1")}),
                  patch.object(updater, "installed", return_value=None),
                  patch.object(updater.metadata, "distributions", return_value=[]),
                  patch.object(updater, "pip", side_effect=fake_pip)):
                updater.prepare("target", tmp, [MODULE])
            self.assertEqual([a[0] for a in calls], ["wheel", "install", "download", "install"])
            self.assertIn("extra==2", calls[2])
            self.assertIn("--no-index", calls[-1])
            self.assertTrue(all("--dry-run" in args for args in calls if args[0] == "install"))
