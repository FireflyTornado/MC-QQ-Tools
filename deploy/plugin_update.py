"""Plan from Git objects only. Build reviewed packages only during --apply."""

import io
import json
import re
import subprocess
import sys
import tarfile
import tomllib
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path

try:
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name, parse_wheel_filename
    from packaging.version import Version
except ImportError:
    # A minimal production venv may have only pip's bundled copy.
    from pip._vendor.packaging.requirements import Requirement
    from pip._vendor.packaging.utils import canonicalize_name, parse_wheel_filename
    from pip._vendor.packaging.version import Version

MODULE = re.compile(r"nonebot_plugin_[a-z0-9_]+")
INDEX = "https://pypi.org/simple"


def git(*args):
    return subprocess.check_output(["git", "-c", "core.hooksPath=/dev/null", "-c",
                                    "core.fsmonitor=false", *args])


@dataclass(frozen=True)
class Plugin:
    name: str
    version: Version
    source: str


def discover(commit):
    plugins = {}
    entries = git("ls-tree", "-r", "-z", commit, "--", "plugins").split(b"\0")
    files = {}
    for entry in filter(None, entries):
        props, path = entry.decode().split("\t", 1)
        mode, kind, sha = props.split()
        if kind != "blob" or mode not in {"100644", "100755"}:
            raise ValueError("non-regular plugin file")
        files[path] = sha
    for path, sha in files.items():
        if not re.fullmatch(r"plugins/[^/]+/pyproject\.toml", path):
            continue
        _, module, _ = path.split("/")
        data = tomllib.loads(git("cat-file", "blob", sha).decode())
        project = data["project"]
        name = canonicalize_name(project["name"])
        root = f"plugins/{module}/"
        if (not MODULE.fullmatch(module) or name != canonicalize_name(module)
                or not re.fullmatch(r"[a-zA-Z0-9_.-]+", project["name"])
                or f"{root}src/{module}/__init__.py" not in files
                or any(p.name == name for p in plugins.values())):
            raise ValueError("invalid or duplicate package")
        for dependency in project.get("dependencies", []):
            if Requirement(dependency).url:
                raise ValueError("direct dependencies are not supported")
        version = Version(project["version"])
        source = git("rev-parse", f"{commit}:{root}src").decode().strip()
        plugins[module] = Plugin(name, version, source)
    return plugins


def installed(name):
    try:
        return Version(metadata.version(name))
    except metadata.PackageNotFoundError:
        return None


def plan(previous, target, enabled):
    old, new = discover(previous), discover(target)
    for module in sorted(set(enabled) | old.keys() | new.keys()):
        package = new.get(module)
        if package is None:
            action = "WARNING removed from repository; retain installation" if module in old else "external; retain"
            print(f"Plugin {module}: {action}", file=sys.stderr)
            continue
        local = installed(package.name)
        prior = old.get(module)
        if prior and prior.version == package.version and prior.source != package.source:
            print(f"WARNING {module}: src changed without version bump; no same-version reinstall", file=sys.stderr)
        if module not in enabled:
            action = "disabled; retain"
        elif local is not None and local > package.version:
            action = "WARNING newer installed; no downgrade"
        elif local == package.version:
            action = "current"
        else:
            action = "install" if local is None else "upgrade"
            print(module)
        print(f"Plugin {module}: installed={local or 'missing'} target={package.version} {action}", file=sys.stderr)


def prepare(commit, scratch, modules):
    packages = discover(commit)
    wheels = scratch / "wheels"
    host = set()
    for line in (scratch / "requirements.txt").read_text().splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            host.add(canonicalize_name(Requirement(line).name))
    managed = {package.name for package in packages.values()}
    updating = {packages[module].name for module in modules}
    if updating & host:
        raise ValueError("host package name collision")
    # Hold all other installed packages at their current versions. Do not replace
    # third-party plugins or silently upgrade their shared dependencies.
    with (scratch / "constraints.txt").open("w", encoding="utf-8") as output:
        for dist in metadata.distributions():
            name = canonicalize_name(dist.metadata["Name"])
            if name not in updating | host:
                print(f"{name}=={Version(dist.version)}", file=output)

    builds = scratch / "built"
    builds.mkdir()
    for module in modules:
        package = packages[module]
        archive = git("archive", "--format=tar", commit, "--", f"plugins/{module}")
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            tar.extractall(scratch, filter="data")
        pip("wheel", "--index-url", INDEX, "--no-deps", "--wheel-dir", str(builds),
            str(scratch / "plugins" / module))
        wheel, = [w for w in builds.glob("*.whl") if parse_wheel_filename(w.name)[0] == package.name]
        name, version, _, _ = parse_wheel_filename(wheel.name)
        if (name, version) != (package.name, package.version):
            raise ValueError("built wheel does not match plan")
    if len(list(builds.glob("*.whl"))) != len(modules):
        raise ValueError("unexpected wheel")
    # Resolve with the production interpreter, then fetch only missing wheels.
    args = ["--only-binary=:all:", "-r", str(scratch / "requirements.txt"),
            "-c", str(scratch / "constraints.txt"), *map(str, builds.glob("*.whl"))]
    report = scratch / "report.json"
    pip("install", "--dry-run", "--index-url", INDEX, "--find-links", str(wheels),
        "--report", str(report), *args)
    missing = []
    planned = set()
    for item in json.loads(report.read_text(encoding="utf-8"))["install"]:
        name = canonicalize_name(item["metadata"]["name"])
        if name in updating:
            planned.add(name)
            if not item["is_direct"]:
                raise ValueError("expected a locally built plugin")
            continue
        if name in host:
            if item["is_direct"]:
                raise ValueError("unexpected direct host dependency")
            continue
        if item["is_direct"] or installed(name) is not None or name in managed:
            raise ValueError("unexpected package change")
        missing.append(f"{name}=={Version(item['metadata']['version'])}")
    if planned != updating:
        raise ValueError("plugin installation plan changed")
    if missing:
        pip("download", "--only-binary=:all:", "--no-deps", "--index-url", INDEX,
            "--dest", str(wheels), *missing)
    pip("install", "--dry-run", "--no-index", "--find-links", str(wheels), *args)


def pip(*args):
    subprocess.run([sys.executable, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check",
                    "--no-cache-dir", *args], check=True, stdout=subprocess.DEVNULL)


def main():
    if sys.argv[1] == "plan":
        plan(sys.argv[2], sys.argv[3], json.load(sys.stdin))
    elif sys.argv[1] == "prepare":
        prepare(sys.argv[2], Path(sys.argv[3]), sys.argv[4:])
    else:
        raise SystemExit(2)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, LookupError, TypeError, subprocess.SubprocessError, tarfile.TarError):
        sys.exit("Plugin planning or preparation failed. Check package metadata and dependency constraints.")
