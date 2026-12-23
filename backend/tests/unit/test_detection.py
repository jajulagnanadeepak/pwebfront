import json

import pytest

from app.models.enums import Framework
from app.services.detection import (
    ProjectSettings,
    RepoFacts,
    build_plan,
    choose_node_version,
    detect,
)


def facts(files: dict[str, str] | None = None, names=()) -> RepoFacts:
    """A repository whose app folder is its top folder."""
    files = files or {}
    every = frozenset(names) | frozenset(files)
    return RepoFacts(every, dict(files), every, dict(files), ".")


def package(deps=(), dev=(), scripts=None, **extra) -> str:
    return json.dumps(
        {
            "dependencies": {name: "*" for name in deps},
            "devDependencies": {name: "*" for name in dev},
            "scripts": {"build": "build-it"} if scripts is None else scripts,
            **extra,
        }
    )


AUTO = ProjectSettings(Framework.AUTO, None, None, None, None)


@pytest.mark.parametrize(
    ("deps", "extra_files", "framework", "label", "output"),
    [
        (["react", "react-dom", "vite"], {}, Framework.VITE, "Vite + React", "dist"),
        (["vue", "vite"], {}, Framework.VUE, "Vite + Vue", "dist"),
        (["svelte", "vite"], {}, Framework.SVELTE, "Vite + Svelte", "dist"),
        (
            ["vite"],
            {"vite.config.ts": "export default { build: { outDir: 'web' } }"},
            Framework.VITE,
            "Vite",
            "web",
        ),
        (["react", "react-scripts"], {}, Framework.REACT, "Create React App", "build"),
        (["vue", "@vue/cli-service"], {}, Framework.VUE, "Vue CLI", "dist"),
        (["astro"], {}, Framework.ASTRO, "Astro", "dist"),
        (["gatsby"], {}, Framework.OTHER, "Gatsby", "public"),
        (["svelte"], {}, Framework.SVELTE, "Svelte (Rollup)", "public"),
        (
            ["@sveltejs/kit", "@sveltejs/adapter-static"],
            {
                "svelte.config.js": "import adapter from '@sveltejs/adapter-static'\n"
                "export default { kit: { adapter: adapter({ pages: 'site' }) } }"
            },
            Framework.SVELTE,
            "SvelteKit (static adapter)",
            "site",
        ),
    ],
)
def test_frameworks(deps, extra_files, framework, label, output):
    found = detect(facts({"package.json": package(deps), **extra_files}))
    assert (found.framework, found.label, found.output_directory) == (framework, label, output)
    assert found.unsupported is None
    assert found.build_command == "npm run build"


def test_angular_output_comes_from_angular_json():
    workspace = {
        "projects": {
            "shop": {
                "projectType": "application",
                "architect": {"build": {"builder": "@angular/build:application", "options": {}}},
            }
        }
    }
    files = {"package.json": package(["@angular/core"]), "angular.json": json.dumps(workspace)}
    found = detect(facts(files))
    assert (found.framework, found.output_directory) == (Framework.ANGULAR, "dist/shop/browser")

    options = workspace["projects"]["shop"]["architect"]["build"]["options"]
    options["outputPath"] = {"base": "out/shop", "browser": ""}
    found = detect(
        facts({**files, "angular.json": "// comments are allowed\n" + json.dumps(workspace)})
    )
    assert found.output_directory == "out/shop"

    workspace["projects"]["shop"]["architect"]["build"]["builder"] = (
        "@angular-devkit/build-angular:browser"
    )
    options["outputPath"] = "dist/legacy"
    assert detect(facts({**files, "angular.json": json.dumps(workspace)})).output_directory == (
        "dist/legacy"
    )


def test_next_static_export_is_supported():
    config = "const nextConfig = { output: 'export' }\nexport default nextConfig\n"
    found = detect(facts({"package.json": package(["next", "react"]), "next.config.mjs": config}))
    assert (found.framework, found.output_directory) == (Framework.NEXTJS_STATIC, "out")
    assert found.unsupported is None


@pytest.mark.parametrize(
    "config",
    [None, "module.exports = { reactStrictMode: true }", "export default { output: 'standalone' }"],
)
def test_next_server_apps_are_reported_not_built(config):
    files = {"package.json": package(["next", "react"])}
    if config:
        files["next.config.js"] = config
    found = detect(facts(files))
    assert found.unsupported_kind == "server"
    assert "output: 'export'" in found.unsupported
    # Even a project set to "Next.js (static export)" by hand must not build it as static.
    manual = ProjectSettings(Framework.NEXTJS_STATIC, "npm ci", "npm run build", "out", "24")
    assert build_plan(found, manual).unsupported == found.unsupported


@pytest.mark.parametrize(
    ("deps", "files"),
    [
        (["@sveltejs/kit"], {"svelte.config.js": "import adapter from '@sveltejs/adapter-node'"}),
        (["nuxt"], {}),
        (["astro"], {"astro.config.mjs": "export default { output: 'server' }"}),
        (["@remix-run/react"], {}),
        (["@react-router/dev"], {"react-router.config.ts": "export default { ssr: true }"}),
    ],
)
def test_other_server_rendered_apps(deps, files):
    assert detect(facts({"package.json": package(deps), **files})).unsupported_kind == "server"


def test_spa_modes_of_server_frameworks():
    nuxt = detect(facts({"package.json": package(["nuxt"], scripts={"generate": "nuxt generate"})}))
    assert (nuxt.output_directory, nuxt.build_command) == (".output/public", "npm run generate")
    router = detect(
        facts(
            {
                "package.json": package(["@react-router/dev"]),
                "react-router.config.ts": "export default { ssr: false }",
            }
        )
    )
    assert (router.unsupported, router.output_directory) == (None, "build/client")


def test_static_sites():
    plain = detect(facts(names={"index.html", "style.css"}))
    assert (plain.framework, plain.output_directory, plain.install_command) == (
        Framework.STATIC,
        ".",
        None,
    )
    tools_only = detect(facts({"package.json": package(scripts={})}, names={"index.html"}))
    assert tools_only.framework == Framework.STATIC and tools_only.build_command is None


def test_nothing_to_deploy():
    found = detect(facts(names={"README.md", "main.py"}))
    assert found.unsupported_kind == "empty"
    assert "neither package.json nor index.html" in found.unsupported
    broken = detect(facts({"package.json": "{not json"}))
    assert broken.unsupported_kind == "invalid"
    # A manual setup may still build what detection could not identify...
    manual = ProjectSettings(Framework.OTHER, None, "make site", "site", "24")
    assert build_plan(found, manual).unsupported is None
    # ...but never an invalid package.json.
    assert build_plan(broken, manual).unsupported is not None


@pytest.mark.parametrize(
    ("lockfile", "extra", "install", "build"),
    [
        ("package-lock.json", {}, "npm ci", "npm run build"),
        (None, {}, "npm install", "npm run build"),
        ("pnpm-lock.yaml", {}, "pnpm install --frozen-lockfile", "pnpm run build"),
        ("yarn.lock", {}, "yarn install --frozen-lockfile", "yarn run build"),
        (
            "yarn.lock",
            {".yarnrc.yml": "nodeLinker: node-modules"},
            "yarn install --immutable",
            "yarn run build",
        ),
        ("bun.lock", {}, "npm install", "npm run build"),
    ],
)
def test_package_managers(lockfile, extra, install, build):
    names = {lockfile} if lockfile else set()
    found = detect(facts({"package.json": package(["vite"]), **extra}, names=names))
    assert (found.install_command, found.build_command) == (install, build)


def test_pinned_package_manager_uses_corepack():
    pinned = package(["vite"], packageManager="pnpm@8.15.0")
    found = detect(facts({"package.json": pinned}, names={"pnpm-lock.yaml"}))
    assert found.install_command == "corepack pnpm install --frozen-lockfile"
    assert found.build_command == "corepack pnpm run build"
    berry = package(["vite"], packageManager="yarn@4.5.0")
    assert detect(facts({"package.json": berry}, names={"yarn.lock"})).install_command == (
        "corepack yarn install --immutable"
    )


def test_monorepo_installs_where_the_lockfile_is():
    root_package = json.dumps({"private": True, "workspaces": ["apps/*"]})
    monorepo = RepoFacts(
        app_files=frozenset({"package.json"}),
        app_text={"package.json": package(["vite"])},
        root_files=frozenset({"package.json", "package-lock.json", "apps/"}),
        root_text={"package.json": root_package},
        root_directory="apps/web",
    )
    found = detect(monorepo)
    assert (found.install_command, found.install_directory) == ("npm ci", ".")
    plan = build_plan(found, ProjectSettings(Framework.AUTO, None, None, None, None, "apps/web"))
    assert plan.install_directory == "." and plan.root_directory == "apps/web"
    # An install command set by hand runs in the app folder, where the person expects it.
    manual = ProjectSettings(Framework.AUTO, "npm install", None, None, None, "apps/web")
    assert build_plan(found, manual).install_directory == "apps/web"


@pytest.mark.parametrize(
    ("spec", "version", "warns"),
    [
        (None, "24", False),
        ("24", "24", False),
        ("v22.11.0", "22", False),
        ("^26.1", "26", False),
        (">=18", "24", False),
        (">=25", "26", False),
        (">=18 <23", "22", False),
        ("20 || 22", "22", False),
        ("18.x - 22.x", "22", False),
        ("lts/*", "24", False),
        ("node", "26", False),
        ("20", "22", True),
        ("16.20.2", "22", True),
        ("30", "26", True),
        ("banana", "24", True),
    ],
)
def test_node_versions(spec, version, warns):
    chosen, warning = choose_node_version(spec)
    assert chosen == version and bool(warning) == warns


def test_node_version_sources():
    found = detect(facts({"package.json": package(["vite"]), ".nvmrc": "22\n"}))
    assert (found.node_version, found.node_version_source) == ("22", ".nvmrc")
    engines = package(["vite"], engines={"node": ">=26"})
    found = detect(facts({"package.json": engines, ".nvmrc": "22"}))
    assert (found.node_version, found.node_version_source) == ("26", "package.json engines.node")


def test_auto_plan_takes_overrides_one_by_one():
    found = detect(facts({"package.json": package(["vite", "vue"])}, names={"package-lock.json"}))
    settings = ProjectSettings(Framework.AUTO, None, "npm run build:prod", None, "26")
    plan = build_plan(found, settings)
    assert (plan.install_command, plan.build_command) == ("npm ci", "npm run build:prod")
    assert (plan.output_directory, plan.node_version) == ("dist", "26")
    assert plan.sources == {
        "install_command": "detected",
        "build_command": "project",
        "output_directory": "detected",
        "node_version": "project",
    }
    assert plan.to_json()["framework"] == "vue"


def test_named_framework_uses_project_settings_exactly():
    found = detect(facts({"package.json": package(["vite", "react"])}))
    settings = ProjectSettings(Framework.ASTRO, None, "npm run build", "dist", "24")
    plan = build_plan(found, settings)
    assert plan.install_command is None  # "none" on a named framework means no install step
    assert plan.framework == Framework.ASTRO
    assert any("looks like Vite + React" in warning for warning in plan.warnings)


@pytest.mark.parametrize("out_dir", ["../../etc", "/etc", "a/../../b"])
def test_output_folder_from_a_config_file_must_stay_inside(out_dir):
    config = f"export default {{ build: {{ outDir: '{out_dir}' }} }}"
    found = detect(facts({"package.json": package(["vite"]), "vite.config.js": config}))
    plan = build_plan(found, AUTO)
    assert plan.unsupported == f"The output folder {out_dir!r} is not inside the app folder."


def test_from_json_ignores_unexpected_shapes():
    data = {
        "app_files": ["package.json", 7, "x" * 1000],
        "app_text": {"package.json": "{}", "evil.sh": "rm -rf /", "next.config.js": 5},
        "root_files": "not a list",
        "root_text": ["nope"],
    }
    parsed = RepoFacts.from_json(data, ".")
    assert parsed.app_text == {"package.json": "{}"}
    assert parsed.root_files == frozenset() and parsed.root_text == {}
    assert all(len(name) <= 255 for name in parsed.app_files)
