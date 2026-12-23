"""Framework detection and build plans.

Detection reads *facts* about a repository: which names exist in the app folder and at the
repository root, and the text of a few configuration files. It never runs repository code.
The worker gathers the facts inside the build sandbox; the API gathers the same facts from
GitHub to preview a project before its first build.

A *build plan* merges what was detected with what the project sets. On the "auto" framework
every value is detected and any value the project sets overrides it. On a named framework
the project's settings are used as they are, as in Phase 1.

Sites that need a server (Next.js without `output: 'export'`, SvelteKit without the static
adapter, Nuxt without `generate`, Astro or React Router in server mode) are reported as
unsupported rather than built as if they were static. Hosting them is out of scope.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from app.models.enums import Framework
from app.schemas.validators import safe_relative_path

SUPPORTED_NODE = ("22", "24", "26")
DEFAULT_NODE = "24"
MAX_CONFIG_BYTES = 256 * 1024

# Files whose text detection may read. Everything else is known only by name.
APP_CONFIG_FILES = (
    "package.json",
    ".nvmrc",
    ".node-version",
    ".yarnrc.yml",
    "angular.json",
    "next.config.js",
    "next.config.mjs",
    "next.config.cjs",
    "next.config.ts",
    "next.config.mts",
    "vite.config.js",
    "vite.config.mjs",
    "vite.config.cjs",
    "vite.config.ts",
    "vite.config.mts",
    "svelte.config.js",
    "svelte.config.mjs",
    "svelte.config.ts",
    "astro.config.mjs",
    "astro.config.js",
    "astro.config.ts",
    "astro.config.mts",
    "vue.config.js",
    "vue.config.cjs",
    "vue.config.mjs",
    "nuxt.config.ts",
    "nuxt.config.js",
    "react-router.config.ts",
    "react-router.config.js",
)
ROOT_CONFIG_FILES = (
    "package.json",
    ".nvmrc",
    ".node-version",
    ".yarnrc.yml",
    "pnpm-workspace.yaml",
)
LOCKFILES = {
    "pnpm-lock.yaml": "pnpm",
    "yarn.lock": "yarn",
    "package-lock.json": "npm",
    "npm-shrinkwrap.json": "npm",
    "bun.lock": "bun",
    "bun.lockb": "bun",
}

LABELS = {
    Framework.AUTO: "Detected automatically",
    Framework.NEXTJS_STATIC: "Next.js (static export)",
    Framework.VITE: "Vite",
    Framework.REACT: "Create React App",
    Framework.VUE: "Vue",
    Framework.SVELTE: "Svelte",
    Framework.ANGULAR: "Angular",
    Framework.ASTRO: "Astro",
    Framework.STATIC: "Plain HTML",
    Framework.OTHER: "Other",
}

Source = Literal["detected", "project", "none"]
UnsupportedKind = Literal["server", "empty", "invalid"]


@dataclass(frozen=True)
class RepoFacts:
    """What detection may know about a checkout. Names are entries directly in the folder."""

    app_files: frozenset[str]
    app_text: dict[str, str]
    root_files: frozenset[str]
    root_text: dict[str, str]
    root_directory: str = "."

    @classmethod
    def from_json(cls, data: dict[str, Any], root_directory: str) -> RepoFacts:
        def names(value: object) -> frozenset[str]:
            if not isinstance(value, list):
                return frozenset()
            return frozenset(str(item)[:255] for item in value[:2000] if isinstance(item, str))

        def texts(value: object, allowed: tuple[str, ...]) -> dict[str, str]:
            if not isinstance(value, dict):
                return {}
            return {
                name: text[:MAX_CONFIG_BYTES]
                for name, text in value.items()
                if name in allowed and isinstance(text, str)
            }

        return cls(
            app_files=names(data.get("app_files")),
            app_text=texts(data.get("app_text"), APP_CONFIG_FILES),
            root_files=names(data.get("root_files")),
            root_text=texts(data.get("root_text"), ROOT_CONFIG_FILES),
            root_directory=root_directory,
        )


@dataclass
class Detection:
    framework: Framework
    label: str
    package_manager: str | None = None
    install_command: str | None = None
    install_directory: str = "."
    build_command: str | None = None
    output_directory: str = "dist"
    node_version: str = DEFAULT_NODE
    node_version_source: str = "default"
    warnings: list[str] = field(default_factory=list)
    unsupported: str | None = None
    unsupported_kind: UnsupportedKind | None = None
    build_script: str = "build"


@dataclass
class ProjectSettings:
    framework: Framework
    install_command: str | None
    build_command: str | None
    output_directory: str | None
    node_version: str | None
    root_directory: str = "."


@dataclass
class BuildPlan:
    framework: Framework
    framework_label: str
    package_manager: str | None
    install_command: str | None
    install_directory: str
    build_command: str | None
    output_directory: str
    node_version: str
    root_directory: str
    sources: dict[str, Source]
    warnings: list[str]
    unsupported: str | None = None

    def to_json(self) -> dict[str, Any]:
        data = asdict(self)
        data["framework"] = self.framework.value
        return data


# Reading configuration text


def _string_setting(text: str | None, key: str) -> str | None:
    """The first literal string assigned to `key` in a config file, such as outDir: 'web'."""
    if not text:
        return None
    match = re.search(rf"\b{re.escape(key)}\s*:\s*(['\"`])([^'\"`\n]{{1,255}})\1", text)
    return match.group(2) if match else None


def _strip_json_comments(text: str) -> str:
    """angular.json may hold // and /* */ comments. Strings are left intact."""
    out, i, quoted = [], 0, False
    while i < len(text):
        char = text[i]
        if quoted:
            out.append(char)
            if char == "\\" and i + 1 < len(text):
                out.append(text[i + 1])
                i += 1
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
            out.append(char)
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = len(text) if end == -1 else end
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = len(text) if end == -1 else end + 2
            continue
        else:
            out.append(char)
        i += 1
    return "".join(out)


def _first(facts: RepoFacts, *names: str) -> str | None:
    for name in names:
        if name in facts.app_text:
            return facts.app_text[name]
    return None


def _package(text: str | None) -> tuple[dict[str, Any] | None, str | None]:
    if text is None:
        return None, None
    try:
        data = json.loads(text)
    except ValueError:
        return None, "package.json is not valid JSON."
    if not isinstance(data, dict):
        return None, "package.json must contain a JSON object."
    return data, None


def _deps(package: dict[str, Any]) -> set[str]:
    names: set[str] = set()
    for key in ("dependencies", "devDependencies"):
        value = package.get(key)
        if isinstance(value, dict):
            names.update(str(name) for name in value)
    return names


def _scripts(package: dict[str, Any]) -> dict[str, str]:
    value = package.get("scripts")
    if not isinstance(value, dict):
        return {}
    return {str(k): str(v) for k, v in value.items() if isinstance(v, str)}


# Node.js versions

_COMPARATOR = re.compile(r"^(>=|<=|>|<|=|\^|~)?v?(\d+|x|\*)(?:\.(\d+|x|\*))?(?:\.(\d+|x|\*))?")


def _version_tuple(groups: tuple[str | None, ...]) -> tuple[int, int, int] | None:
    parts = []
    for part in groups:
        if part is None or part in {"x", "*"}:
            parts.append(None)
        else:
            parts.append(int(part))
    if parts[0] is None:
        return None
    return (parts[0], parts[1] or 0, parts[2] or 0)


def _satisfies(major: int, alternative: str) -> bool:
    candidate = (major, 0, 0)
    alternative = re.sub(r"(>=|<=|>|<|=|\^|~)\s+", r"\1", alternative.strip())
    if " - " in alternative:
        low, _, high = alternative.partition(" - ")
        alternative = f">={low.strip()} <={high.strip()}"
    for token in alternative.split():
        match = _COMPARATOR.match(token)
        if not match:
            return False
        op = match.group(1) or "="
        version = _version_tuple(match.groups()[1:])
        if version is None:
            continue
        if op in {"=", "^", "~"}:
            ok = major == version[0]
        elif op == ">=":
            ok = candidate >= version or major > version[0]
        elif op == ">":
            ok = major > version[0]
        elif op == "<=":
            ok = major <= version[0]
        else:  # <
            ok = candidate < version
        if not ok:
            return False
    return True


def choose_node_version(spec: str | None) -> tuple[str, str | None]:
    """Pick a supported Node.js major for a version request. Returns (major, warning)."""
    if spec is None:
        return DEFAULT_NODE, None
    text = spec.strip().lower().removeprefix("v")
    if text in {"", "*", "x"} or text.startswith("lts"):
        return DEFAULT_NODE, None
    if text in {"node", "latest", "current"}:
        return SUPPORTED_NODE[-1], None
    alternatives = [part for part in text.split("||") if part.strip()]
    preference = [DEFAULT_NODE, *reversed([v for v in SUPPORTED_NODE if v != DEFAULT_NODE])]
    for version in preference:
        if any(_satisfies(int(version), alt) for alt in alternatives):
            return version, None
    numbers = [int(n) for n in re.findall(r"\d+", text)]
    if not numbers:
        return DEFAULT_NODE, f"Could not read the Node.js version {spec!r}. Using {DEFAULT_NODE}."
    wanted = numbers[0]
    nearest = min(SUPPORTED_NODE, key=lambda v: (abs(int(v) - wanted), -int(v)))
    return nearest, (
        f"Node.js {spec.strip()} is not available. Using Node.js {nearest}, the closest "
        f"supported version ({', '.join(SUPPORTED_NODE)})."
    )


def _node_request(facts: RepoFacts, package: dict[str, Any] | None) -> tuple[str | None, str]:
    engines = package.get("engines") if package else None
    if isinstance(engines, dict) and isinstance(engines.get("node"), str):
        return engines["node"], "package.json engines.node"
    for name in (".nvmrc", ".node-version"):
        for texts in (facts.app_text, facts.root_text):
            if name in texts and texts[name].strip():
                return texts[name].strip().splitlines()[0][:40], name
    return None, "default"


# Package managers


@dataclass
class _PackageManager:
    name: str
    berry: bool = False
    pinned: bool = False  # packageManager in package.json: run that exact version via corepack
    lockfile: str | None = None
    at_root: bool = False

    @property
    def runner(self) -> str:
        return f"corepack {self.name}" if self.pinned else self.name

    def install(self) -> str:
        if self.name == "pnpm":
            return f"{self.runner} install" + (" --frozen-lockfile" if self.lockfile else "")
        if self.name == "yarn":
            if self.berry:
                return f"{self.runner} install" + (" --immutable" if self.lockfile else "")
            return f"{self.runner} install" + (" --frozen-lockfile" if self.lockfile else "")
        return "npm ci" if self.lockfile else "npm install"

    def run(self, script: str) -> str:
        return f"{self.runner} run {script}"


def _package_manager(
    facts: RepoFacts, app_package: dict[str, Any] | None, warnings: list[str]
) -> _PackageManager:
    root_package, _ = _package(facts.root_text.get("package.json"))
    declared = None
    for package in (app_package, root_package):
        value = package.get("packageManager") if package else None
        if isinstance(value, str) and "@" in value:
            declared = value
            break

    lockfile, at_root = None, False
    for name in LOCKFILES:
        if name in facts.app_files:
            lockfile = name
            break
    if lockfile is None and facts.root_directory != ".":
        for name in LOCKFILES:
            if name in facts.root_files:
                lockfile, at_root = name, True
                break

    if declared:
        name, _, version = declared.partition("@")
        if name in {"npm", "pnpm", "yarn"}:
            major = re.match(r"\d+", version)
            berry = name == "yarn" and bool(major) and int(major.group()) >= 2
            matching = lockfile if lockfile and LOCKFILES[lockfile] == name else None
            return _PackageManager(name, berry, name != "npm", matching, at_root and bool(matching))
        warnings.append(f"packageManager {name} is not supported. Using npm.")

    if lockfile:
        name = LOCKFILES[lockfile]
        if name == "bun":
            warnings.append("Bun is not available in the build image. Using npm install.")
            return _PackageManager("npm")
        berry = name == "yarn" and ".yarnrc.yml" in (facts.app_files | facts.root_files)
        return _PackageManager(name, berry, False, lockfile, at_root)
    return _PackageManager("npm")


# Frameworks


def _unsupported(detection: Detection, kind: UnsupportedKind, reason: str) -> Detection:
    detection.unsupported = reason
    detection.unsupported_kind = kind
    return detection


def _angular_output(facts: RepoFacts, warnings: list[str]) -> str:
    text = facts.app_text.get("angular.json")
    if not text:
        return "dist"
    try:
        workspace = json.loads(_strip_json_comments(text))
        projects = workspace.get("projects") or {}
        name = workspace.get("defaultProject")
        if name not in projects:
            name = next(
                (n for n, p in projects.items() if p.get("projectType") == "application"),
                next(iter(projects), None),
            )
        build = projects[name]["architect"]["build"]
        builder = str(build.get("builder", ""))
        options = build.get("options") or {}
    except (ValueError, KeyError, TypeError, AttributeError, StopIteration):
        warnings.append("Could not read angular.json. Using dist; set the output folder if needed.")
        return "dist"

    output = options.get("outputPath", f"dist/{name}")
    if options.get("ssr") or options.get("server") or options.get("outputMode") == "server":
        warnings.append(
            "angular.json configures server rendering. Only the browser files are deployed."
        )
    if builder.endswith(":application"):
        if isinstance(output, dict):
            base = str(output.get("base", f"dist/{name}"))
            browser = output.get("browser", "browser")
            return f"{base}/{browser}".rstrip("/") if browser else base
        return f"{output}/browser"
    return str(output) if isinstance(output, str) else "dist"


def _next(detection: Detection, facts: RepoFacts, scripts: dict[str, str]) -> Detection:
    config = _first(
        facts,
        "next.config.js",
        "next.config.mjs",
        "next.config.cjs",
        "next.config.ts",
        "next.config.mts",
    )
    exports = bool(config and re.search(r"\boutput\s*:\s*['\"`]export['\"`]", config))
    if exports or "next export" in scripts.get("build", ""):
        detection.framework, detection.label = (
            Framework.NEXTJS_STATIC,
            LABELS[Framework.NEXTJS_STATIC],
        )
        detection.output_directory = "out"
        if _string_setting(config, "distDir"):
            detection.warnings.append(
                "next.config sets distDir. If the export is not in out/, set the output folder."
            )
        return detection
    detection.framework, detection.label = Framework.NEXTJS_STATIC, "Next.js (server)"
    return _unsupported(
        detection,
        "server",
        "This Next.js app renders pages on a server: next.config has no output: 'export'. "
        "Only static sites can be deployed for now. Add output: 'export' to next.config to "
        "deploy it as a static export.",
    )


def _identify(detection: Detection, facts: RepoFacts, package: dict[str, Any]) -> Detection:
    deps = _deps(package)
    scripts = _scripts(package)

    def found(framework: Framework, label: str, output: str) -> Detection:
        detection.framework, detection.label, detection.output_directory = (
            framework,
            label,
            output,
        )
        return detection

    if "next" in deps:
        return _next(detection, facts, scripts)

    if "nuxt" in deps:
        if "nuxt generate" in scripts.get("build", "") or "nuxt generate" in scripts.get(
            "generate", ""
        ):
            found(Framework.OTHER, "Nuxt (generate)", ".output/public")
            if "nuxt generate" not in scripts.get("build", ""):
                detection.build_script = "generate"
            return detection
        found(Framework.OTHER, "Nuxt (server)", ".output/public")
        return _unsupported(
            detection,
            "server",
            "This Nuxt app renders on a server. Use nuxt generate to deploy it as a static site.",
        )

    if "@remix-run/react" in deps:
        found(Framework.OTHER, "Remix", "build")
        return _unsupported(detection, "server", "Remix apps need a server, so they cannot deploy.")

    if "@react-router/dev" in deps:
        config = _first(facts, "react-router.config.ts", "react-router.config.js")
        if config and re.search(r"\bssr\s*:\s*false\b", config):
            return found(Framework.OTHER, "React Router (single page)", "build/client")
        found(Framework.OTHER, "React Router (server)", "build/client")
        return _unsupported(
            detection,
            "server",
            "This React Router app renders on a server. Set ssr: false in "
            "react-router.config to deploy it as a single-page app.",
        )

    if "@sveltejs/kit" in deps:
        config = _first(facts, "svelte.config.js", "svelte.config.mjs", "svelte.config.ts")
        if "@sveltejs/adapter-static" in deps and config and "adapter-static" in config:
            pages = _string_setting(config, "pages") or "build"
            return found(Framework.SVELTE, "SvelteKit (static adapter)", pages)
        found(Framework.SVELTE, "SvelteKit (server)", "build")
        return _unsupported(
            detection,
            "server",
            "This SvelteKit app needs a server. Use @sveltejs/adapter-static to deploy it as a "
            "static site.",
        )

    if "@angular/core" in deps and "angular.json" in facts.app_files:
        return found(Framework.ANGULAR, "Angular", _angular_output(facts, detection.warnings))

    if "astro" in deps:
        config = _first(facts, "astro.config.mjs", "astro.config.js", "astro.config.ts")
        if config and re.search(r"\boutput\s*:\s*['\"`]server['\"`]", config):
            found(Framework.ASTRO, "Astro (server)", "dist")
            return _unsupported(
                detection, "server", "This Astro site uses output: 'server', which needs a server."
            )
        return found(Framework.ASTRO, "Astro", _string_setting(config, "outDir") or "dist")

    if "gatsby" in deps:
        return found(Framework.OTHER, "Gatsby", "public")

    if "react-scripts" in deps:
        return found(Framework.REACT, "Create React App", "build")

    vite_config = _first(
        facts,
        "vite.config.ts",
        "vite.config.js",
        "vite.config.mjs",
        "vite.config.mts",
        "vite.config.cjs",
    )
    if "vite" in deps or vite_config:
        output = _string_setting(vite_config, "outDir") or "dist"
        if "vue" in deps:
            return found(Framework.VUE, "Vite + Vue", output)
        if "svelte" in deps:
            return found(Framework.SVELTE, "Vite + Svelte", output)
        if "react" in deps:
            return found(Framework.VITE, "Vite + React", output)
        if "preact" in deps:
            return found(Framework.VITE, "Vite + Preact", output)
        if "lit" in deps:
            return found(Framework.VITE, "Vite + Lit", output)
        return found(Framework.VITE, "Vite", output)

    if "@vue/cli-service" in deps:
        config = _first(facts, "vue.config.js", "vue.config.cjs", "vue.config.mjs")
        return found(Framework.VUE, "Vue CLI", _string_setting(config, "outputDir") or "dist")

    if "vue" in deps:
        return found(Framework.VUE, "Vue", "dist")

    if "svelte" in deps:
        return found(Framework.SVELTE, "Svelte (Rollup)", "public")

    if "build" in scripts:
        detection.warnings.append(
            "Could not identify the framework. Using the build script and the dist folder; "
            "set the output folder if it differs."
        )
        return found(Framework.OTHER, "Other", "dist")

    if "index.html" in facts.app_files:
        detection.warnings.append(
            "package.json has no build script, so the files are deployed as they are."
        )
        return found(Framework.STATIC, LABELS[Framework.STATIC], ".")

    found(Framework.OTHER, "Unknown", "dist")
    return _unsupported(
        detection,
        "empty",
        "package.json has no build script and there is no index.html, so there is nothing to "
        "build or deploy.",
    )


def detect(facts: RepoFacts) -> Detection:
    detection = Detection(Framework.OTHER, "Unknown")
    package, problem = _package(facts.app_text.get("package.json"))
    if problem:
        return _unsupported(detection, "invalid", problem)

    node_spec, node_source = _node_request(facts, package)
    detection.node_version, warning = choose_node_version(node_spec)
    detection.node_version_source = node_source
    if warning:
        detection.warnings.append(warning)

    if package is None:
        if "index.html" in facts.app_files:
            detection.framework, detection.label = Framework.STATIC, LABELS[Framework.STATIC]
            detection.output_directory = "."
            return detection
        where = "the repository" if facts.root_directory == "." else facts.root_directory
        return _unsupported(
            detection,
            "empty",
            f"Found neither package.json nor index.html in {where}. This does not look like a "
            "frontend app. Check the app folder setting.",
        )

    _identify(detection, facts, package)
    if detection.framework == Framework.STATIC:
        return detection

    manager = _package_manager(facts, package, detection.warnings)
    detection.package_manager = manager.name
    detection.install_command = manager.install()
    detection.install_directory = "." if manager.at_root else facts.root_directory
    if detection.build_script in _scripts(package):
        detection.build_command = manager.run(detection.build_script)
    return detection


def build_plan(detection: Detection, settings: ProjectSettings) -> BuildPlan:
    """Merge detection with the project's settings. The result is what the worker runs."""
    warnings = list(detection.warnings)
    sources: dict[str, Source] = {}

    def pick(name: str, project_value: str | None, detected: str | None) -> str | None:
        if settings.framework != Framework.AUTO:
            sources[name] = "project" if project_value is not None else "none"
            return project_value
        if project_value is not None:
            sources[name] = "project"
            return project_value
        sources[name] = "detected" if detected is not None else "none"
        return detected

    install = pick("install_command", settings.install_command, detection.install_command)
    build = pick("build_command", settings.build_command, detection.build_command)

    output = settings.output_directory
    sources["output_directory"] = "project" if output is not None else "detected"
    if output is None:
        output = detection.output_directory
    node = settings.node_version
    sources["node_version"] = "project" if node is not None else "detected"
    if node is None:
        node = detection.node_version

    # Install where the lockfile is only when the install command is the detected one.
    install_directory = (
        detection.install_directory
        if sources["install_command"] == "detected"
        else settings.root_directory
    )

    if settings.framework == Framework.AUTO:
        framework, label = detection.framework, detection.label
    else:
        framework, label = settings.framework, LABELS[settings.framework]
        if detection.framework != Framework.OTHER and detection.framework != framework:
            warnings.append(
                f"The project is set to {LABELS[framework]}, but the repository looks like "
                f"{detection.label}. The project's settings are used."
            )

    unsupported = None
    if detection.unsupported_kind in {"server", "invalid"} or (
        detection.unsupported_kind == "empty" and settings.framework == Framework.AUTO
    ):
        unsupported = detection.unsupported

    safe_output = safe_relative_path(output)
    if safe_output is None:
        unsupported = unsupported or f"The output folder {output!r} is not inside the app folder."
        safe_output = "."
    return BuildPlan(
        framework=framework,
        framework_label=label,
        package_manager=detection.package_manager if install or build else None,
        install_command=install,
        install_directory=install_directory,
        build_command=build,
        output_directory=safe_output,
        node_version=node if node in SUPPORTED_NODE else DEFAULT_NODE,
        root_directory=settings.root_directory,
        sources=sources,
        warnings=warnings,
        unsupported=unsupported,
    )
