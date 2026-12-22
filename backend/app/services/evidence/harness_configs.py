"""The part of a shared configuration file that decides how tests run.

``package.json``, ``pyproject.toml`` or a ``Makefile`` hold the test setup
beside dependencies, lint and builds. ``test_setup`` reads, from the text of
one of them, only what the test command reads: the scripts or targets it runs
and what those call, and the runner's own sections. Two texts with the same
setup run the tests the same way, whatever else differs
(``test_harness`` compares the file before and after a delivery).

Pure functions over text the daemon read; nothing here runs or evaluates a
file. ``Segment`` is one simple command of a command line, in the folder it
runs in (``segments``).
"""

from __future__ import annotations

import configparser
import fnmatch
import json
import posixpath
import re
import shlex
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from itertools import islice
from typing import Any

# A file past these is not compared by its parts, so the cost is bounded.
MAX_TEXT, MAX_LINE, MAX_BLOCKS = 256 * 1024, 4000, 50
# The ``test`` script ``npm init`` writes: it says that there is no suite.
_NPM_PLACEHOLDER = "no test specified"
_RUNNER_PREFIXES = {
    "poetry": "run",
    "uv": "run",
    "pipenv": "run",
    "pdm": "run",
    "bundle": "exec",
    "npx": "",
    "bunx": "",
    "env": "",
    "time": "",
    "xvfb-run": "",
    "cross-env": "",
}
_ASSIGNMENT = re.compile(r"^[A-Za-z_]\w*=")
_NODE_RUNNERS = ("npm", "pnpm", "yarn", "bun")
_JS_CONFIG_KEYS = ("jest", "vitest", "mocha", "ava", "tap", "jasmine")
# Programs that run a script this module does not see: it may run any other.
_INDIRECT = (
    "make",
    "gmake",
    "just",
    "task",
    "tox",
    "nox",
    "invoke",
    "sh",
    "bash",
    "poe",
    "hatch",
)
_WORKSPACE_FLAGS = (
    "-w",
    "--workspace",
    "--workspaces",
    "-ws",
    "-r",
    "--recursive",
    "--filter",
)


@dataclass(frozen=True)
class Segment:
    folder: str
    args: tuple[str, ...]

    @property
    def program(self) -> str:
        return posixpath.basename(self.args[0]) if self.args else ""


def _join(folder: str, target: str) -> str:
    joined = posixpath.normpath(
        posixpath.join(folder or ".", target.replace("\\", "/"))
    )
    return "" if joined == "." else joined


def _unwrapped(args: list[str]) -> list[str]:
    """*args* without environment assignments and runner prefixes."""
    while args:
        if _ASSIGNMENT.match(args[0]):
            args = args[1:]
            continue
        wanted = _RUNNER_PREFIXES.get(posixpath.basename(args[0]))
        if wanted is None:
            return args
        rest = args[1:]
        while rest and rest[0].startswith("-"):
            rest = rest[1:]
        if wanted:
            if not rest or rest[0] != wanted:
                return args
            rest = rest[1:]
        args = rest
    return args


def segments(command: str, folder: str = "") -> list[Segment]:
    """The simple commands of *command*, run from *folder*; ``cd`` moves the
    ones after it."""
    found: list[Segment] = []
    for line in re.split(r"&&|\|\||[;|\n]", command or ""):
        try:
            args = shlex.split(line, comments=True)
        except ValueError:
            args = line.split()
        args = _unwrapped(args)
        if len(args) >= 2 and args[0] == "cd":
            folder = _join(folder, args[1])
        elif args:
            found.append(Segment(folder, tuple(args)))
    return found


def _option(args: tuple[str, ...], names: tuple[str, ...]) -> str | None:
    for index, arg in enumerate(args):
        if arg in names and index + 1 < len(args):
            return args[index + 1]
        name, _, value = arg.partition("=")
        if value and name in names:
            return value
    return None


def package_script(segment: Segment) -> tuple[str, str, bool] | None:
    """``(folder, script, any workspace)`` a node package runner's command
    runs, or ``None`` when it runs no script of a ``package.json``."""
    if segment.program not in _NODE_RUNNERS:
        return None
    args = segment.args[1:]
    inside = _option(args, ("--prefix", "-C", "--dir", "--cwd"))
    folder = _join(segment.folder, inside) if inside else segment.folder
    words = [a for a in args if not a.startswith("-") and a != inside]
    everywhere = any(a.partition("=")[0] in _WORKSPACE_FLAGS for a in args)
    if not words:
        return None
    if words[0] in ("run", "run-script"):
        return (folder, words[1], everywhere) if len(words) > 1 else None
    if words[0] in ("test", "t", "tst") and segment.program != "bun":
        return folder, "test", everywhere
    if segment.program in ("pnpm", "yarn"):
        return folder, words[0], everywhere
    return None


def _script_calls(value: str, scripts: dict[str, Any]) -> list[str]:
    """The scripts of the same ``package.json`` the script text *value* runs."""
    called: list[str] = []
    for segment in segments(value):
        if found := package_script(segment):
            called.append(found[1])
        elif segment.program in ("npm-run-all", "npm-run-all2", "run-s", "run-p"):
            for word in segment.args[1:]:
                pattern = word.strip("{}").replace("**", "*")
                called += [n for n in scripts if fnmatch.fnmatchcase(n, pattern)]
        elif segment.program == "concurrently":
            for word in segment.args[1:]:
                called += [n for n in scripts if word in (f"npm:{n}", n)]
                called += _script_calls(word, scripts) if " " in word else []
    return called


def _closure(
    entries: Iterable[str],
    calls: Callable[[str], list[str]],
    value: Callable[[str], Any],
) -> dict[str, Any]:
    """The value of each entry and of everything it calls."""
    found: dict[str, Any] = {}
    pending = list(entries)
    while pending:
        name = pending.pop()
        if name in found or value(name) is None:
            continue
        found[name] = value(name)
        pending += calls(name)
    return found


def _json_scripts(
    text: str, entries: set[str], config_keys: tuple[str, ...]
) -> dict[str, Any]:
    data = json.loads(text) if text.strip() else {}
    if not isinstance(data, dict):
        raise TypeError("not an object")
    scripts = data.get("scripts")
    scripts = scripts if isinstance(scripts, dict) else {}

    def value(name: str) -> Any:
        written = scripts.get(name)
        if isinstance(written, list):  # Composer: several commands in a row.
            written = "\n".join(str(w) for w in written)
        if not isinstance(written, str) or not written.strip():
            return None
        return None if _NPM_PLACEHOLDER in written else written

    def around(name: str) -> list[str]:
        return [f"pre{name}", name, f"post{name}"]

    def calls(name: str) -> list[str]:
        return [
            n
            for called in _script_calls(value(name), scripts)
            + re.findall(r"^@(?:composer\s+)?([\w:.-]+)", value(name), re.MULTILINE)
            for n in around(called)
        ]

    ran = _closure([n for e in entries for n in around(e)], calls, value)
    setup = {f"scripts.{name}": text for name, text in ran.items()}
    return setup | {k: data[k] for k in config_keys if data.get(k) is not None}


def _package_json(text: str, entries: set[str]) -> dict[str, Any]:
    return _json_scripts(text, entries, _JS_CONFIG_KEYS)


def _composer_json(text: str, entries: set[str]) -> dict[str, Any]:
    return _json_scripts(text, entries, ()) if entries else {}


def _picked(data: Any, paths: Iterable[str]) -> dict[str, Any]:
    """The values at the dotted *paths* of a parsed TOML document."""
    found: dict[str, Any] = {}
    for path in paths:
        value = data
        for key in path.split("."):
            value = value.get(key) if isinstance(value, dict) else None
        if value is not None:
            found[path] = value
    return found


def _pyproject(text: str, entries: set[str]) -> dict[str, Any]:
    paths = ["tool.pytest", "tool.tox", "tool.poetry.plugins.pytest11"]
    paths += [
        f"tool.{name}"
        for name in ("poe", "taskipy", "hatch.envs")
        if name.split(".")[0] in entries
    ]
    paths += [f"tool.pdm.scripts.{name}" for name in entries if "." not in name]
    data = tomllib.loads(text)
    points = _picked(data, ["project.entry-points"]).get("project.entry-points")
    plugins = points.get("pytest11") if isinstance(points, dict) else None
    found = _picked(data, paths)
    return found | ({"project.entry-points.pytest11": plugins} if plugins else {})


def _cargo(text: str, _entries: set[str]) -> dict[str, Any]:
    data = tomllib.loads(text)
    found = _picked(
        data,
        (
            "test",
            "lib.test",
            "lib.doctest",
            "lib.harness",
            "package.autotests",
            "profile.test",
            "workspace.default-members",
            "workspace.exclude",
        ),
    )
    off = [
        b.get("name")
        for b in data.get("bin") or []
        if isinstance(b, dict) and b.get("test") is False
    ]
    return found | ({"bin.test": off} if off else {})


def _ini(text: str, _entries: set[str]) -> dict[str, Any]:
    parser = configparser.RawConfigParser(strict=False, allow_no_value=True)
    parser.read_string(text)
    return {
        name: dict(parser.items(name))
        for name in parser.sections()
        if name in ("pytest", "tool:pytest", "tox", "aliases")
        or name.startswith("testenv")
    }


_RULE = re.compile(
    r"^(?P<names>[^\s:#=(][^:=#(]*)(?:\([^)]*\) ?)?:{1,2}(?!=)\s*(?P<deps>[^#]*)"
)
_VARIABLE = re.compile(
    r"^(?:export\s+|override\s+)*(?P<name>[\w.-]+)\s*(?:[:?+!]{0,3}=)\s*(?P<value>.*)$"
)
_REFERENCE = re.compile(r"\$[({]([\w.-]+)[)}]|\{\{\s*([\w-]+)\s*\}\}")
_WHOLE_FILE = re.compile(
    r"^(?:-?include|sinclude|import|mod|set|\.DEFAULT\w*|\.SHELLFLAGS|\.ONESHELL)\b"
)


def _targets(text: str, entries: set[str]) -> dict[str, Any]:
    """The targets of a Makefile or justfile in *entries* (its first when one
    is empty: ``make`` alone), what they depend on and call, and the
    variables they use."""
    if not entries:
        return {}
    rules: dict[str, list[str]] = {}
    depends: dict[str, list[str]] = {}
    variables: dict[str, str] = {}
    setup: dict[str, Any] = {}
    current: list[str] = []
    first = ""
    for line in text.replace("\\\n", " ").splitlines():
        if line[:1] in (" ", "\t"):
            for name in current:
                rules[name].append(line.strip())
        elif match := _VARIABLE.match(line):
            variables[match["name"]] = variables.get(match["name"], "") + match["value"]
        elif _WHOLE_FILE.match(line):
            setup[line.split()[0]] = setup.get(line.split()[0], "") + line
        elif match := _RULE.match(line):
            names = match["names"].lstrip("@").split()
            # A just recipe's parameters follow its one name.
            current = names if "=" not in match["names"] else names[:1]
            for name in current:
                first = first or ("" if name.startswith(".") else name)
                rules.setdefault(name, []).append(match["deps"].strip())
                depends.setdefault(name, []).extend(match["deps"].split())
        elif line.strip() and not line.startswith("#"):
            current = []

    def calls(name: str) -> list[str]:
        body = "\n".join(rules[name])
        inner = [
            word
            for segment in segments(
                re.sub(
                    r"^[@+-]+", "", body.replace("$(MAKE)", "make"), flags=re.MULTILINE
                )
            )
            if segment.program in ("make", "gmake", "just")
            for word in segment.args[1:]
        ]
        used = [a or b for a, b in _REFERENCE.findall(body)]
        return depends.get(name, []) + inner + used

    def value(name: str) -> Any:
        if name in rules:
            return "\n".join(rules[name])
        return variables.get(name)

    def reach(name: str) -> list[str]:
        if name in rules:
            return calls(name)
        return [a or b for a, b in _REFERENCE.findall(variables.get(name, ""))]

    return setup | _closure([e or first for e in entries], reach, value)


_SKIPS = re.compile(
    r"<(maven\.test\.\w+(?:\.\w+)?|skip(?:Tests|ITs|UnitTests)|testFailureIgnore|surefire\.[\w.]+|testSourceDirectory)>([^<]*)<"
)


def _pom(text: str, _entries: set[str]) -> dict[str, Any]:
    plugins = [
        re.sub(r"\s+", " ", p)
        for p in (part.partition("</plugin>")[0] for part in text.split("<plugin>")[1:])
        if re.search(r"surefire|failsafe", p)
    ]
    return ({"surefire": plugins} if plugins else {}) | dict(_SKIPS.findall(text))


def _blocks(text: str, header: re.Pattern[str]) -> list[str]:
    """Each brace block whose opening line matches *header*, spaces folded."""
    found = []
    for match in islice(header.finditer(text), MAX_BLOCKS):
        depth, end = 0, len(text)
        for index in range(match.end() - 1, len(text)):
            depth += {"{": 1, "}": -1}.get(text[index], 0)
            if depth == 0:
                end = index + 1
                break
        found.append(re.sub(r"\s+", " ", text[match.start() : end]))
    return found


_GRADLE_TEST = re.compile(
    r"^[^\n{]*(?:\btest\b|[\"']\w*[tT]est\w*[\"']|\bTest\b)[^\n{]*\{", re.MULTILINE
)
_GRADLE_LINE = re.compile(
    r"^.*(?:\bignoreFailures\b|\btest\.(?!Implementation|RuntimeOnly)\w+|\btests?\.enabled\b).*$",
    re.MULTILINE,
)


def _gradle(text: str, _entries: set[str]) -> dict[str, Any]:
    blocks = [
        b
        for b in _blocks(text, _GRADLE_TEST)
        if not b.lstrip().startswith(("//", "sourceSets"))
    ]
    lines = [m.strip() for m in _GRADLE_LINE.findall(text)]
    return {k: v for k, v in (("test", blocks), ("test lines", lines)) if v}


_VITE_TEST = re.compile(r"\btest\s*:\s*\{")


def _vite(text: str, _entries: set[str]) -> dict[str, Any]:
    blocks = _blocks(text, _VITE_TEST)
    return {"test": blocks} if blocks else {}


_MSBUILD = re.compile(
    r"<((?:IsTestProject|VSTest\w+|RunSettingsFilePath|TestingPlatform\w+))>([^<]*)<"
)


def _msbuild(text: str, _entries: set[str]) -> dict[str, Any]:
    return dict(_MSBUILD.findall(text))


# Each shared file, how its setup is read, and what says that a changed line
# may belong to it when the whole text is not there (an older daemon).
_READERS: tuple[tuple[str, Callable[[str, set[str]], dict[str, Any]], str], ...] = (
    ("package.json", _package_json, r"\"(?:pre|post)?test[\w:.-]*\"\s*:|\"(?:jest|vitest|mocha|ava|tap)\"\s*:"),
    ("composer.json", _composer_json, r"\"(?:pre-|post-)?test[\w:.-]*\"\s*:"),
    ("pyproject.toml", _pyproject, r"pytest|testpaths|addopts|python_files|tox|conftest|collect"),
    ("setup.cfg", _ini, r"pytest|testpaths|addopts|python_files|conftest|collect"),
    ("tox.ini", _ini, r"."),
    ("Cargo.toml", _cargo, r"\btest\b|autotests|harness|default-members|exclude"),
    ("pom.xml", _pom, r"surefire|failsafe|skipTests|maven\.test|testFailureIgnore"),
    ("build.gradle", _gradle, r"\btest\b|ignoreFailures|useJUnit"),
    ("build.gradle.kts", _gradle, r"\btest\b|ignoreFailures|useJUnit"),
    ("vite.config.*", _vite, r"\btest\b|setupFiles|include|exclude|globals"),
    ("*.csproj", _msbuild, r"IsTestProject|VSTest|RunSettings|TestingPlatform"),
    ("*.fsproj", _msbuild, r"IsTestProject|VSTest|RunSettings|TestingPlatform"),
    ("Directory.Build.*", _msbuild, r"IsTestProject|VSTest|RunSettings|TestingPlatform"),
    ("[Mm]akefile", _targets, r"."),
    ("GNUmakefile", _targets, r"."),
    ("[Jj]ustfile", _targets, r"."),
    (".justfile", _targets, r"."),
)  # fmt: skip


def _reader(path: str) -> tuple[Callable[[str, set[str]], dict[str, Any]], str] | None:
    name = posixpath.basename(path)
    return next(
        ((read, line) for p, read, line in _READERS if fnmatch.fnmatchcase(name, p)),
        None,
    )


def is_shared(path: str) -> bool:
    """Whether *path* may hold test setup beside other things."""
    return _reader(path) is not None


def entries_for(path: str, commands: list[Segment]) -> set[str]:
    """What *commands*, the test commands that ran, enter *path* by: the
    scripts of a ``package.json``, the targets of a Makefile (``""`` for its
    first), the task runners of a ``pyproject.toml``. A ``package.json`` no
    command ran in, or only one that may run anything, is read by its ``test``
    script."""
    folder, name = posixpath.split(path)
    here = [s for s in commands if s.folder == folder]
    if name == "package.json":
        ran = [f for s in commands if (f := package_script(s))]
        named = {
            script for where, script, everywhere in ran if everywhere or where == folder
        }
        unseen = not here or any(
            s.program in _INDIRECT or "/" in s.args[0] for s in here
        )
        return named or ({"test"} if unseen else set())
    if name == "composer.json":
        words = [s.args[1:] for s in here if s.program == "composer"]
        return {
            w[1] if w[0] in ("run", "run-script") and len(w) > 1 else w[0]
            for w in words
            if w
        }
    if name == "pyproject.toml":
        return {{"task": "taskipy"}.get(s.program, s.program) for s in here} | {
            p for s in here for p in s.args[:1]
        }
    if "ustfile" in name or "akefile" in name:
        programs = ("just",) if "ustfile" in name else ("make", "gmake")
        found: set[str] = set()
        for segment in commands:
            if segment.program not in programs:
                continue
            inside = _option(segment.args, ("-C", "--directory"))
            if (_join(segment.folder, inside) if inside else segment.folder) != folder:
                continue
            targets = {
                a
                for a in segment.args[1:]
                if not a.startswith("-") and "=" not in a and a != inside
            }
            found |= targets or {""}
        return found
    return set()


def test_setup(path: str, text: str, entries: set[str]) -> dict[str, Any] | None:
    """What of *text*, the file at *path*, decides how the tests run, by
    name; ``None`` when the text cannot be read as such a file."""
    reader = _reader(path)
    if reader is None:
        return {}
    if len(text) > MAX_TEXT or any(len(x) > MAX_LINE for x in text.splitlines()):
        return None
    try:
        return reader[0](text, entries)
    except (ValueError, TypeError, AttributeError, configparser.Error, RecursionError):
        return None


def line_may_matter(path: str, line: str, entries: set[str]) -> bool:
    """Whether a changed *line* alone may change the test setup: asked only
    when the file before the delivery is not known, so it errs towards yes."""
    reader = _reader(path)
    if reader is None or not line.strip():
        return False
    if reader[0] is _targets and not entries:
        return False
    named = any(
        re.match(rf"\s*\"(?:pre|post)?{re.escape(e)}\"\s*:", line) for e in entries
    )
    return named or bool(re.search(reader[1], line))


def called_commands(path: str, setup: dict[str, Any]) -> list[Segment]:
    """The commands the scripts or targets of *setup* run, from *path*'s folder."""
    folder = posixpath.dirname(path)
    found: list[Segment] = []
    for value in setup.values():
        if isinstance(value, str):
            body = re.sub(
                r"^[@+-]+", "", value.replace("$(MAKE)", "make"), flags=re.MULTILINE
            )
            found += segments(body, folder)
    return found


__all__ = [
    "Segment",
    "called_commands",
    "entries_for",
    "is_shared",
    "line_may_matter",
    "package_script",
    "segments",
    "test_setup",
]
