"""Stack profiles: how to install, test, lint, start a project and build its docs, per stack.

A profile is the per-repository setup a run performs before checking the
work, taken from GitHub Copilot coding agent's ``copilot-setup-steps.yml``,
OpenAI Codex cloud's environment setup script and Devin's per-repository
playbooks (how to install, run and test). Here it is detected from the
project's files, as the daemon's snapshot shows them, and overridable: the
deployment's ``DELIVERY_*`` settings, then the company's own
(``Company.stack_profile``, ``GET``/``PUT /v1/companies/{id}/stack_profile``),
most specific last. An empty string in an override turns that step off.

A profile is configuration, never evidence: what ran, and how it ended, is
the daemon's report (``services/loop/delivery_checks.py``), judged by
``services/evidence/app_check.py``.
"""

from __future__ import annotations

import fnmatch
import json
import os
from typing import Any

from config import settings

from services.contracts import refusals
from services.contracts.programs import valid_or_empty

# The fields a profile carries, and the ones a company may override.
COMMAND_FIELDS = ("install", "test", "lint", "typecheck", "start", "e2e", "docs_build")
FIELDS = ("stack", *COMMAND_FIELDS, "port", "probe_path", "web")
# The keys of a stored profile beyond the root's own fields (``stack_roots``).
# ``programs``: the entry points a Manager declared (``contracts/programs``).
EXTENSION_KEYS = ("folders", "every_delivery", "programs", "autofix_commands")

# A package script that type-checks, by the names projects give it.
TYPECHECK_SCRIPTS = ("typecheck", "type-check", "check-types", "tsc")

# Detected in this order: the first stack whose marker files exist wins.
# ``manifests`` are the files whose change calls for an install (exact names
# or patterns); ``markers`` the ones that say the stack is there.
PROFILES: tuple[dict[str, Any], ...] = (
    {
        "stack": "node",
        "markers": ("package.json",),
        "manifests": (
            "package.json",
            "package-lock.json",
            "npm-shrinkwrap.json",
            "yarn.lock",
            "pnpm-lock.yaml",
        ),
        "install": "npm install --no-audit --no-fund",
        "test": "npm test --silent",
        "lint": "npm run lint --if-present",
        "start": "npm start",
        "e2e": None,
        "port": 3000,
    },
    {
        "stack": "python",
        "markers": (
            "pyproject.toml",
            "requirements.txt",
            "setup.py",
            "setup.cfg",
            "Pipfile",
        ),
        "manifests": (
            "pyproject.toml",
            "requirements*.txt",
            "setup.py",
            "setup.cfg",
            "Pipfile",
            "Pipfile.lock",
            "poetry.lock",
        ),
        "install": "python -m pip install -r requirements.txt",
        "test": "python -m pytest -q",
        "lint": "python -m ruff check .",
        "start": None,
        "e2e": None,
        "port": 8000,
    },
    {
        "stack": "go",
        "markers": ("go.mod",),
        "manifests": ("go.mod", "go.sum"),
        "install": "go mod download",
        "test": "go test ./...",
        "lint": "go vet ./...",
        "start": "go run .",
        "e2e": None,
        "port": 8080,
    },
    {
        "stack": "rust",
        "markers": ("Cargo.toml",),
        "manifests": ("Cargo.toml", "Cargo.lock"),
        "install": "cargo fetch",
        "test": "cargo test",
        "lint": "cargo clippy -- -D warnings",
        "start": "cargo run",
        "e2e": None,
        "port": 8080,
    },
    {
        "stack": "java-maven",
        "markers": ("pom.xml",),
        "manifests": ("pom.xml",),
        "install": "mvn -q dependency:resolve",
        "test": "mvn -q test",
        "lint": "mvn -q -DskipTests verify",
        "start": "mvn -q spring-boot:run",
        "e2e": None,
        "port": 8080,
    },
    {
        "stack": "java-gradle",
        "markers": ("build.gradle", "build.gradle.kts"),
        "manifests": (
            "build.gradle",
            "build.gradle.kts",
            "settings.gradle",
            "settings.gradle.kts",
            "gradle.properties",
            "gradle/libs.versions.toml",
        ),
        "install": "gradle testClasses",
        "test": "gradle test",
        "lint": "gradle check -x test",
        "start": "gradle run",
        "e2e": None,
        "port": 8080,
    },
    {
        "stack": "dotnet",
        "markers": ("*.csproj", "*.fsproj", "*.sln"),
        "manifests": (
            "*.csproj",
            "*.fsproj",
            "*.sln",
            "Directory.Packages.props",
            "packages.lock.json",
        ),
        "install": "dotnet restore",
        "test": "dotnet test",
        "lint": "dotnet format --verify-no-changes",
        "start": "dotnet run --urls http://0.0.0.0:$PORT",
        "e2e": None,
        "port": 5000,
    },
    {
        "stack": "php",
        "markers": ("composer.json",),
        "manifests": ("composer.json", "composer.lock"),
        "install": "composer install --no-interaction",
        "test": "vendor/bin/phpunit",
        "lint": "composer validate --strict",
        "start": "php -S 0.0.0.0:$PORT -t public",
        "e2e": None,
        "port": 8000,
    },
    {
        "stack": "ruby",
        "markers": ("Gemfile",),
        "manifests": ("Gemfile", "Gemfile.lock"),
        "install": "bundle install",
        "test": "bundle exec rake test",
        "lint": "bundle exec rubocop",
        "start": None,
        "e2e": None,
        "port": 9292,
    },
)

_NPM_E2E_SCRIPTS = ("test:e2e", "e2e")
# What says a project serves pages a browser renders (``web``): an HTML page
# where a site keeps one, or a dependency on a browser framework.
_PAGE_FOLDERS = ("", "public", "static", "src", "templates", "www")
WEB_PACKAGES = frozenset(
    {
        "react",
        "react-dom",
        "vue",
        "svelte",
        "@sveltejs/kit",
        "@angular/core",
        "next",
        "nuxt",
        "vite",
        "solid-js",
        "preact",
        "lit",
        "astro",
        "@remix-run/react",
    }
)
# The documentation build a detected docs configuration names (issue #766):
# the site goes to ``/tmp`` (a tmpfs in every sandbox), never into the project,
# and warnings do not fail it: a project's existing warnings are not the
# delivery's (broken links are the ``docs_links`` check's).
DOCS_OUT = "/tmp/fabrique-docs-site"
_DOCUSAURUS = (
    "docusaurus.config.js",
    "docusaurus.config.ts",
    "docusaurus.config.mjs",
    "docusaurus.config.cjs",
)
# The ``test`` script ``npm init`` writes: it fails on purpose, no suite.
NPM_DEFAULT_TEST = 'echo "Error: no test specified" && exit 1'


def _matches(relative: str, patterns: tuple[str, ...]) -> bool:
    """*relative* (a POSIX path) matches one of *patterns*: a pattern without
    a slash matches the file name at any depth, one with a slash the path."""
    name = relative.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatchcase(relative if "/" in p else name, p) for p in patterns)


def manifest_patterns() -> tuple[str, ...]:
    """Every stack's dependency manifests, for telling an install is due
    without knowing the stack yet."""
    seen: list[str] = []
    for profile in PROFILES:
        for pattern in profile["manifests"]:
            if pattern not in seen:
                seen.append(pattern)
    return tuple(seen)


def is_manifest(path: str) -> bool:
    """Whether *path* is a dependency manifest of some stack."""
    return bool(path) and _matches(path.replace("\\", "/"), manifest_patterns())


def installed_by(profile: dict[str, Any], path: str) -> bool:
    """Whether the profile's install command, run in the project's root,
    installs the manifest at *path*. A command the company or the deployment
    named is taken to install every manifest (a person chose it for that);
    a detected one only its own stack's manifests in the root folder:
    ``backend/requirements.txt`` is not what ``npm ci`` at the root installs."""
    if (profile.get("source") or {}).get("install") in ("company", "deployment"):
        return True
    relative = (path or "").replace("\\", "/")
    for pattern in profile.get("manifests") or ():
        if "/" in pattern:
            if fnmatch.fnmatchcase(relative, pattern):
                return True
        elif "/" not in relative and fnmatch.fnmatchcase(relative, pattern):
            return True
    return False


def _root_files(root: str) -> list[str]:
    try:
        return sorted(os.listdir(root))
    except OSError:
        return []


def _read(root: str, name: str) -> str:
    try:
        with open(os.path.join(root, name), encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def _package_scripts(root: str) -> dict[str, Any]:
    try:
        scripts = json.loads(_read(root, "package.json") or "{}").get("scripts")
    except (ValueError, AttributeError):
        return {}
    return scripts if isinstance(scripts, dict) else {}


def serves_pages(root: str, names: list[str]) -> bool:
    """Whether the project in *root* serves pages a browser renders: an
    ``.html`` file in the root or in ``public/``, ``static/``, ``src/``,
    ``templates/`` or ``www/``, or a browser framework among the
    ``package.json`` dependencies (``WEB_PACKAGES``). A project that does
    without either (a greenfield folder) says so in its stack profile
    (``web``)."""
    for folder in _PAGE_FOLDERS:
        listing = names if not folder else _root_files(os.path.join(root, folder))
        if any(name.lower().endswith((".html", ".htm")) for name in listing):
            return True
    if "package.json" not in names:
        return False
    try:
        manifest = json.loads(_read(root, "package.json") or "{}")
    except ValueError:
        return False
    if not isinstance(manifest, dict):
        return False
    for key in ("dependencies", "devDependencies"):
        deps = manifest.get(key)
        if isinstance(deps, dict) and WEB_PACKAGES & set(deps):
            return True
    return False


def _refine(profile: dict[str, Any], root: str, names: list[str]) -> dict[str, Any]:
    """What the project's own files say beyond the stack's defaults.
    ``declared`` lists the static checks the project itself sets up (its lint
    script, a ``tsconfig.json``, ruff or mypy configured), as opposed to the
    stack's default commands: only those run as a delivery's static checks
    (``loop/delivery_static``), so a sandbox without the stack's default
    linter does not leave every delivery unverifiable."""
    stack = profile["stack"]
    declared: list[str] = []
    profile["declared"] = declared
    if stack == "node":
        scripts = _package_scripts(root)
        test = str(scripts.get("test") or "").strip()
        if not test or test == NPM_DEFAULT_TEST:
            profile["test"] = None
        if not str(scripts.get("start") or "").strip():
            profile["start"] = None
        profile["typecheck"] = _node_typecheck(scripts, names)
        if profile["typecheck"]:
            declared.append("typecheck")
        if not str(scripts.get("lint") or "").strip():
            profile["lint"] = None
        else:  # What `npm run lint` runs, with the pre/post scripts npm
            # runs around it: the lint after an edit never writes.
            declared.append("lint")
            profile["lint_script"] = "\n".join(
                str(scripts[name]).strip()
                for name in ("prelint", "lint", "postlint")
                if str(scripts.get(name) or "").strip()
            )
        for script in _NPM_E2E_SCRIPTS:
            if str(scripts.get(script) or "").strip():
                profile["e2e"] = f"npm run {script} --silent"
                break
        if "pnpm-lock.yaml" in names:
            profile["install"] = "pnpm install --frozen-lockfile"
        elif "yarn.lock" in names:
            profile["install"] = "yarn install --frozen-lockfile"
        elif "package-lock.json" in names:
            profile["install"] = "npm ci --no-audit --no-fund"
    elif stack == "python":
        pyproject = _read(root, "pyproject.toml") if "pyproject.toml" in names else ""
        # Poetry and Pipenv install into an environment of their own: the
        # commands that need the dependencies run inside it.
        runner = ""
        if "requirements.txt" in names:
            profile["install"] = "python -m pip install -r requirements.txt"
        elif "[tool.poetry]" in pyproject:
            profile["install"] = "poetry install"
            runner = "poetry run "
        elif "[project]" in pyproject or "setup.py" in names:
            profile["install"] = "python -m pip install -e ."
        elif "Pipfile" in names:
            profile["install"] = "pipenv install --dev"
            runner = "pipenv run "
        profile["test"] = (
            f"{runner}python -m pytest -q"
            if _has_pytest_suite(root, names, pyproject)
            else None
        )
        profile["lint"] = f"{runner}python -m ruff check ."
        if "[tool.ruff" in pyproject or {"ruff.toml", ".ruff.toml"} & set(names):
            declared.append("lint")
        if _uses_mypy(root, names, pyproject):
            profile["typecheck"] = f"{runner}python -m mypy ."
            declared.append("typecheck")
        if "manage.py" in names:
            profile["start"] = (
                f"{runner}python manage.py runserver 0.0.0.0:$PORT --noreload"
            )
        else:
            for entry in ("app.py", "main.py", "server.py"):
                if entry in names:
                    profile["start"] = f"{runner}python {entry}"
                    break
    elif stack == "ruby":
        if os.path.isdir(os.path.join(root, "spec")):
            profile["test"] = "bundle exec rspec"
        elif "Rakefile" not in names:
            profile["test"] = None
        if os.path.isfile(os.path.join(root, "bin", "rails")):
            profile["start"] = "bin/rails server -b 0.0.0.0 -p $PORT"
            profile["port"] = 3000
        elif "config.ru" in names:
            profile["start"] = "bundle exec rackup -o 0.0.0.0 -p $PORT"
    elif stack == "php" and not (
        {"phpunit.xml", "phpunit.xml.dist"} & set(names)
        or os.path.isdir(os.path.join(root, "tests"))
    ):
        profile["test"] = None
    if stack == "php" and "public" not in names:
        profile["start"] = "php -S 0.0.0.0:$PORT"
    return profile


def _node_typecheck(scripts: dict[str, Any], names: list[str]) -> str | None:
    """The project's own type-check script, else ``tsc`` when it has a
    ``tsconfig.json`` (issue #782: Vitest and most bundlers strip types
    without checking them, so a delivery passed its tests with a TS error)."""
    for name in TYPECHECK_SCRIPTS:
        if str(scripts.get(name) or "").strip():
            return f"npm run {name} --silent"
    return "npx --no-install tsc --noEmit" if "tsconfig.json" in names else None


def _uses_mypy(root: str, names: list[str], pyproject: str) -> bool:
    """mypy configured in the project: ``mypy.ini``, ``[tool.mypy]`` or a
    ``[mypy]`` section of ``setup.cfg``."""
    if "mypy.ini" in names or ".mypy.ini" in names or "[tool.mypy" in pyproject:
        return True
    return "setup.cfg" in names and "[mypy" in _read(root, "setup.cfg")


def _has_pytest_suite(root: str, names: list[str], pyproject: str) -> bool:
    """pytest configuration, or a ``tests/`` folder with ``test_*.py`` files:
    without either, ``pytest`` finds nothing and exits 5."""
    if "pytest.ini" in names or "[tool.pytest" in pyproject:
        return True
    if "setup.cfg" in names and "[tool:pytest" in _read(root, "setup.cfg"):
        return True
    return any(
        name.startswith("test_") and name.endswith(".py")
        for _dir, _subdirs, files in os.walk(os.path.join(root, "tests"))
        for name in files
    )


def detect(root: str) -> dict[str, Any] | None:
    """The profile of the project in *root* (a folder, often the mirror of
    the daemon's snapshot), or ``None`` when no stack is recognised."""
    names = _root_files(root)
    for template in PROFILES:
        if any(_matches(name, template["markers"]) for name in names):
            profile = {k: v for k, v in template.items() if k != "markers"}
            profile["manifests"] = list(template["manifests"])
            profile["probe_path"] = "/"
            profile["web"] = serves_pages(root, names)
            profile.setdefault("typecheck", None)
            return _refine(profile, root, names)
    return None


def docs_build(root: str) -> str | None:
    """The build command of the documentation configured in *root*: MkDocs
    (``mkdocs.yml``), Sphinx (``docs/conf.py``, ``doc/conf.py`` or their
    ``source/``) or Docusaurus (``docusaurus.config.*`` at the root, in
    ``website/`` or in ``docs/``); ``None`` when none is."""
    names = set(_root_files(root))
    if names & {"mkdocs.yml", "mkdocs.yaml"}:
        config = "mkdocs.yml" if "mkdocs.yml" in names else "mkdocs.yaml"
        return f"python -m mkdocs build -f {config} --site-dir {DOCS_OUT}"
    for source in ("docs", "doc", "docs/source", "doc/source"):
        if os.path.isfile(os.path.join(root, source, "conf.py")):
            return f"python -m sphinx -b html -q {source} {DOCS_OUT}"
    for folder in ("", "website", "docs"):
        if any(os.path.isfile(os.path.join(root, folder, n)) for n in _DOCUSAURUS):
            build = f"npx --no-install docusaurus build --out-dir {DOCS_OUT}"
            return f"cd {folder} && {build}" if folder else build
    return None


def _deployment_overrides() -> dict[str, Any]:
    """The deployment's ``DELIVERY_*`` settings, where set."""
    out: dict[str, Any] = {}
    for field, value in (
        ("install", settings.DELIVERY_INSTALL_COMMAND),
        ("test", settings.DELIVERY_TEST_COMMAND),
        ("lint", settings.DELIVERY_LINT_COMMAND),
        ("start", settings.DELIVERY_START_COMMAND),
        ("e2e", settings.DELIVERY_E2E_COMMAND),
    ):
        if str(value or "").strip():
            out[field] = str(value).strip()
    if settings.DELIVERY_APP_PORT:
        out["port"] = int(settings.DELIVERY_APP_PORT)
    if str(settings.DELIVERY_APP_PROBE_PATH or "").strip() not in ("", "/"):
        out["probe_path"] = settings.DELIVERY_APP_PROBE_PATH.strip()
    return out


def validate_overrides(raw: Any) -> dict[str, Any]:
    """A company's overrides, checked. Raises ``ValueError`` with the reason.

    Commands are strings (empty turns the step off), ``port`` an integer
    between 1 and 65535, ``probe_path`` a path starting with ``/``, ``web``
    a boolean (the project serves pages a browser renders); unknown
    keys are refused rather than ignored. Raises ``TypeError`` for a value
    that is not an object."""
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise TypeError(refusals.say("stack_not_object"))
    out: dict[str, Any] = {}
    for key, value in raw.items():
        if key not in FIELDS:
            raise ValueError(refusals.say("stack_field_unknown", key=key))
        if value is None:
            continue
        if key == "web":
            if not isinstance(value, bool):
                raise ValueError(refusals.say("field_flag", field="web"))
            out[key] = value
            continue
        if key == "port":
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(refusals.say("field_integer", field="port"))
            if not 1 <= value <= 65535:
                raise ValueError(
                    refusals.say(
                        "field_range", field="port", minimum="1", maximum="65535"
                    )
                )
            out[key] = value
            continue
        if not isinstance(value, str) or len(value) > 500 or "\n" in value:
            raise ValueError(refusals.say("field_command", field=key))
        value = value.strip()
        if key == "probe_path" and not value.startswith("/"):
            raise ValueError(refusals.say("stack_probe_path"))
        if key == "stack" and value and value not in stack_names():
            raise ValueError(refusals.say("stack_unknown", stack=value))
        out[key] = value
    return out


def stack_names() -> list[str]:
    return [p["stack"] for p in PROFILES]


def template_for(stack: str) -> dict[str, Any] | None:
    for template in PROFILES:
        if template["stack"] == stack:
            profile = {k: v for k, v in template.items() if k != "markers"}
            profile["manifests"] = list(template["manifests"])
            profile["probe_path"] = "/"
            return profile
    return None


def resolve(detected: dict[str, Any] | None, company_overrides: Any) -> dict[str, Any]:
    """The profile to use: detected, then the deployment's settings, then the
    company's; an empty command means the step is off. ``source`` names where
    each field came from, so the evidence can say whose command ran."""
    programs = valid_or_empty(
        company_overrides.get("programs")
        if isinstance(company_overrides, dict)
        else None
    )
    if isinstance(company_overrides, dict):  # The root's fields only.
        company_overrides = {
            k: v for k, v in company_overrides.items() if k not in EXTENSION_KEYS
        }
    try:
        own = validate_overrides(company_overrides)
    except (TypeError, ValueError):
        own = {}  # Refused when written; an old row never stops a run.
    profile: dict[str, Any] = dict(detected or {})
    if own.get("stack") and own["stack"] != profile.get("stack"):
        profile = template_for(own["stack"]) or profile
    source = {field: "detected" for field in FIELDS if profile.get(field)}
    for origin, overrides in (
        ("deployment", _deployment_overrides()),
        ("company", own),
    ):
        for field, value in overrides.items():
            profile[field] = value if value != "" else None
            source[field] = origin
    profile["web"] = bool(profile.get("web"))
    profile.setdefault("stack", None)
    profile.setdefault("manifests", list(manifest_patterns()))
    profile.setdefault("probe_path", "/")
    for field in COMMAND_FIELDS:
        profile.setdefault(field, None)
    profile.setdefault("port", None)
    profile["programs"] = programs  # Declared by a person only, never detected.
    profile["source"] = {k: v for k, v in source.items() if profile.get(k)}
    return profile
