"""Real builds of real sample apps, from queue to stored artifact."""

from __future__ import annotations

import hashlib
import io
import subprocess
import tarfile

import pytest

from tests.engine.conftest import leftovers

pytestmark = pytest.mark.docker

PIPELINE = ["cloning", "installing", "building", "packaging", "ready"]


def tail(lines: list[dict], count: int = 40) -> str:
    return "\n".join(f"[{line['step']}] {line['message']}" for line in lines[-count:])


def artifact_files(client, deployment_id: str) -> tuple[dict[str, bytes], dict]:
    """Download the artifact through the API, check its checksum, and read every file."""
    detail = client.get(f"/api/deployments/{deployment_id}").json()
    response = client.get(f"/api/deployments/{deployment_id}/artifact")
    assert response.status_code == 200, response.text
    digest = hashlib.sha256(response.content).hexdigest()
    (artifact,) = detail["artifacts"]
    assert digest == artifact["sha256"] == response.headers["x-checksum-sha256"]
    assert len(response.content) == artifact["size_bytes"]
    files = {}
    with tarfile.open(fileobj=io.BytesIO(response.content), mode="r:gz") as bundle:
        for member in bundle:
            assert not member.issym() and not member.islnk(), member.name
            assert not member.name.startswith(("/", "..")), member.name
            if member.isfile():
                files[member.name] = bundle.extractfile(member).read()
    assert len(files) == artifact["file_count"]
    return files, detail


def test_vite_react_app(client, docker, repository, queue, build, logs):
    deployment = queue("Vite-React")
    status, seen = build(deployment, repository("vite-react"))
    assert status == "ready", tail(logs(deployment))
    assert seen[-len(PIPELINE) :] == PIPELINE

    files, detail = artifact_files(client, deployment)
    plan = detail["build_plan"]
    assert plan["framework"] == "vite" and plan["framework_label"] == "Vite + React"
    assert (plan["package_manager"], plan["install_command"]) == ("npm", "npm ci")
    assert (plan["build_command"], plan["output_directory"]) == ("npm run build", "dist")
    assert plan["sources"]["build_command"] == "detected"
    assert b'<div id="root">' in files["index.html"]
    assert any(name.startswith("assets/") and name.endswith(".js") for name in files)
    assert detail["commit_sha"] and detail["commit_message"] == "Sample vite-react"
    assert detail["duration_seconds"] > 0 and detail["error_message"] is None

    lines = logs(deployment)
    steps = {line["step"] for line in lines}
    assert {"setup", "clone", "detect", "install", "build", "package"} <= steps
    text = "\n".join(line["message"] for line in lines)
    assert "$ npm ci" in text and "$ npm run build" in text and "built in" in text
    assert "Removed the build's containers and workspace." in text
    assert leftovers(docker, deployment) == []


def test_vue_app(client, docker, repository, queue, build, logs):
    deployment = queue("Vue-App")
    status, seen = build(deployment, repository("vue-app"))
    assert status == "ready", tail(logs(deployment))
    assert seen[-len(PIPELINE) :] == PIPELINE
    files, detail = artifact_files(client, deployment)
    assert detail["build_plan"]["framework"] == "vue"
    assert detail["build_plan"]["framework_label"] == "Vite + Vue"
    assert b'<div id="app">' in files["index.html"]
    assert leftovers(docker, deployment) == []


def test_angular_app(client, docker, repository, queue, build, logs):
    deployment = queue("Angular-App")
    status, _ = build(deployment, repository("angular-app"))
    assert status == "ready", tail(logs(deployment))
    files, detail = artifact_files(client, deployment)
    plan = detail["build_plan"]
    assert plan["framework"] == "angular"
    # Read from angular.json: the application builder writes the browser files here.
    assert plan["output_directory"] == "dist/angular-app/browser"
    assert b"<app-root>" in files["index.html"]
    assert any(name.startswith("main") and name.endswith(".js") for name in files)
    assert leftovers(docker, deployment) == []


def test_static_site(client, docker, repository, queue, build, logs):
    deployment = queue("Static-Site")
    status, seen = build(deployment, repository("static-site"))
    assert status == "ready", tail(logs(deployment))
    # Nothing to install or build, so those statuses are skipped.
    assert seen[-3:] == ["cloning", "packaging", "ready"]
    files, detail = artifact_files(client, deployment)
    assert detail["build_plan"]["framework"] == "static"
    assert detail["build_plan"]["install_command"] is None
    # The checkout's .git folder is never published.
    assert set(files) == {"index.html", "about.html", "assets/style.css", "assets/app.js"}


def test_a_git_bundle_builds_like_a_clone(client, repository, queue, make_worker, logs):
    """scripts/deploy-local sends `git bundle create - HEAD` on standard input; the worker
    checks it out in a build container. Only committed work is built."""
    import uuid

    from app.worker.sources import LocalRepositorySource

    path = repository("static-site")
    (path / "draft.html").write_text("<p>not committed</p>")
    bundle = subprocess.run(
        ["git", "-C", str(path), "bundle", "create", "-", "HEAD"], capture_output=True, check=True
    ).stdout
    deployment = queue("Bundled")
    outcome = make_worker().run_once(
        uuid.UUID(deployment), LocalRepositorySource(path, bundle=bundle)
    )
    assert outcome is not None and str(outcome[1]) == "ready", tail(logs(deployment))
    files, detail = artifact_files(client, deployment)
    assert "index.html" in files and "draft.html" not in files
    assert detail["commit_sha"] and detail["commit_message"]


def test_manual_override_wins(client, repository, queue, build, logs):
    deployment = queue(
        "Override",
        framework="other",
        install_command="npm ci",
        build_command="npm run build -- --outDir site",
        output_directory="site",
        node_version="22",
    )
    status, _ = build(deployment, repository("vite-react"))
    assert status == "ready", tail(logs(deployment))
    files, detail = artifact_files(client, deployment)
    plan = detail["build_plan"]
    assert (plan["output_directory"], plan["node_version"]) == ("site", "22")
    assert plan["sources"]["build_command"] == "project"
    assert "index.html" in files
    assert any(line["message"] == "Node.js: 22 (project setting)" for line in logs(deployment))


def test_invalid_repository_fails_at_detection(client, docker, repository, queue, build, logs):
    deployment = queue("Invalid")
    status, _ = build(deployment, repository("invalid-repo"))
    assert status == "failed"
    detail = client.get(f"/api/deployments/{deployment}").json()
    assert "neither package.json nor index.html" in detail["error_message"]
    assert detail["artifacts"] == []
    assert any(
        line["step"] == "detect" and line["message"].startswith("Error:")
        for line in logs(deployment)
    )
    assert client.get(f"/api/deployments/{deployment}/artifact").status_code == 404
    assert leftovers(docker, deployment) == []


def test_failed_build_reports_the_compiler_error(client, docker, repository, queue, build, logs):
    broken = "import { StrictMode } from 'react'\nconst = ;\n"
    deployment = queue("Broken")
    status, seen = build(deployment, repository("vite-react", {"src/main.jsx": broken}))
    assert status == "failed"
    assert seen[-2:] == ["building", "failed"]
    detail = client.get(f"/api/deployments/{deployment}").json()
    assert detail["error_message"] == "The build command failed with exit code 1."
    errors = [
        line for line in logs(deployment) if line["step"] == "build" and line["stream"] == "stderr"
    ]
    assert any("main.jsx" in line["message"] for line in errors), errors
    assert detail["artifacts"] == [] and leftovers(docker, deployment) == []


def _project(build_script: str, **extra: str) -> dict[str, str]:
    files = {
        "package.json": f'{{"name": "probe", "private": true, "scripts": {{"build": '
        f'"{build_script}"}}}}\n'
    }
    return files | extra


def test_missing_build_output(client, repository, queue, build, logs):
    deployment = queue("No-Output")
    repo = repository("no-output", _project("echo built nothing"))
    status, _ = build(deployment, repo)
    assert status == "failed"
    error = client.get(f"/api/deployments/{deployment}").json()["error_message"]
    assert error == "The output folder dist does not exist after the build."


def test_output_without_index_html(client, repository, queue, build):
    deployment = queue("No-Index")
    repo = repository("no-index", _project("mkdir -p dist && echo hi > dist/page.html"))
    status, _ = build(deployment, repo)
    assert status == "failed"
    error = client.get(f"/api/deployments/{deployment}").json()["error_message"]
    assert error.startswith("The output folder has no index.html")


def test_output_folder_symlink_to_root_is_refused(client, docker, repository, queue, build):
    deployment = queue("Escape-Output")
    status, _ = build(deployment, repository("escape", _project("ln -s / dist")))
    assert status == "failed"
    error = client.get(f"/api/deployments/{deployment}").json()["error_message"]
    assert error == "The output folder is a symbolic link. It must be a real folder."
    assert leftovers(docker, deployment) == []


def test_links_inside_the_output_are_never_published(client, repository, queue, build, logs):
    script = (
        "mkdir -p dist && echo '<h1>ok</h1>' > dist/index.html && "
        "ln -s /etc/passwd dist/passwd && ln -s ../package.json dist/package.json && "
        "ln -s / dist/root && ln dist/index.html dist/hardlink.html"
    )
    deployment = queue("Links")
    status, _ = build(deployment, repository("links", _project(script)))
    assert status == "ready", tail(logs(deployment))
    files, _ = artifact_files(client, deployment)
    # Both hard-linked names arrive as regular files; every symbolic link is dropped.
    assert set(files) == {"index.html", "hardlink.html"}
    assert files["index.html"] == files["hardlink.html"] == b"<h1>ok</h1>\n"
    assert all(b"root:" not in content for content in files.values())
    messages = [line["message"] for line in logs(deployment)]
    skipped = [message for message in messages if message.startswith("Skipped")]
    assert {"Skipped passwd (link, not published)", "Skipped root (link, not published)"} <= set(
        skipped
    )


def test_app_folder_symlink_out_of_the_repository_is_refused(client, repository, queue, build):
    target = {"url": "https://github.com/s/e", "root_directory": "app"}
    deployment = queue("Escape-Root", repository=target)
    repo = repository("escape-root", {"README.md": "x"})
    git = ["git", "-C", str(repo), "-c", "user.name=S", "-c", "user.email=s@example.com"]
    # A symbolic link committed through git's index, so it works on any host OS.
    blob = (
        subprocess.run(
            [*git, "hash-object", "-w", "--stdin"], input=b"/etc", capture_output=True, check=True
        )
        .stdout.decode()
        .strip()
    )
    subprocess.run([*git, "update-index", "--add", "--cacheinfo", f"120000,{blob},app"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "link"], check=True)
    status, _ = build(deployment, repo)
    assert status == "failed"
    error = client.get(f"/api/deployments/{deployment}").json()["error_message"]
    assert error == "The app folder app is not a folder in the repository."


def test_output_folder_from_config_cannot_leave_the_app(client, repository, queue, build):
    files = {
        "package.json": '{"scripts": {"build": "vite build"}, "devDependencies": {"vite": "*"}}',
        "vite.config.js": "export default { build: { outDir: '../../../../etc' } }\n",
    }
    deployment = queue("Escape-Config")
    status, seen = build(deployment, repository("escape-config", files))
    assert status == "failed"
    assert "installing" not in seen  # stopped right after detection, before any install
    error = client.get(f"/api/deployments/{deployment}").json()["error_message"]
    assert error == "The output folder '../../../../etc' is not inside the app folder."


def test_build_timeout(client, docker, repository, queue, build):
    deployment = queue("Slow")
    status, _ = build(
        deployment, repository("slow", _project("sleep 600")), build_timeout_seconds=15
    )
    assert status == "failed"
    detail = client.get(f"/api/deployments/{deployment}").json()
    assert detail["error_message"] == "The build took longer than 15s and was stopped."
    assert detail["duration_seconds"] < 60
    assert leftovers(docker, deployment) == []


def test_disk_limit(client, docker, repository, queue, build):
    deployment = queue("Disk")
    script = "dd if=/dev/zero of=big bs=1M count=200"
    status, _ = build(deployment, repository("disk", _project(script)), build_disk_mb=64)
    assert status == "failed"
    error = client.get(f"/api/deployments/{deployment}").json()["error_message"]
    assert error == "The build command ran out of disk space (limit 64 MB)."
    assert leftovers(docker, deployment) == []


PROBE = r"""#!/bin/sh
mkdir -p dist
{
  echo "uid=$(id -u)"
  echo "capeff=$(awk '/CapEff/ {print $2}' /proc/self/status)"
  if touch /usr/probe 2>/dev/null; then echo rootfs=writable; else echo rootfs=read-only; fi
  if [ -S /var/run/docker.sock ]; then echo socket=present; else echo socket=absent; fi
  if node -e "fetch('https://registry.npmjs.org').then(()=>process.exit(0),()=>process.exit(1))"
  then echo network=open; else echo network=blocked; fi
  echo "platform_secrets=$(env | grep -c -E '^PWEB_(DB|JWT|ENCRYPTION)' || true)"
  echo "token_length=${#API_TOKEN}"
  echo "pids=$(cat /sys/fs/cgroup/pids.max)"
  echo "memory=$(cat /sys/fs/cgroup/memory.max)"
  echo "cpu=$(cat /sys/fs/cgroup/cpu.max)"
  echo "workspace_mb=$(df -m /workspace | awk 'NR==2 {print $2}')"
  echo "environment=$PWEB_ENVIRONMENT"
} > dist/report.txt
echo '<h1>probe</h1>' > dist/index.html
echo "the token is $API_TOKEN"
echo "cloning https://deploy:hunter2-password@git.example.com/x.git"
"""


def test_sandbox_isolation_and_log_redaction(client, repository, queue, build, logs):
    deployment = queue("Probe")
    slug = client.get(f"/api/deployments/{deployment}").json()["project"]["slug"]
    token = "tok_5f2b9c1e8d7a6b5c4d3e"
    added = client.post(
        f"/api/projects/{slug}/variables",
        json={"key": "API_TOKEN", "value": token, "environment": "production"},
    )
    assert added.status_code == 201
    status, _ = build(
        deployment, repository("probe", _project("sh probe.sh", **{"probe.sh": PROBE}))
    )
    assert status == "ready", tail(logs(deployment))

    files, _ = artifact_files(client, deployment)
    report = dict(line.split("=", 1) for line in files["report.txt"].decode().splitlines())
    assert report["uid"] == "1000"
    assert report["capeff"] == "0000000000000000"
    assert report["rootfs"] == "read-only"
    assert report["socket"] == "absent"
    assert report["network"] == "blocked"  # the build step runs without a network
    assert report["platform_secrets"] == "0"
    assert report["token_length"] == str(len(token))  # the variable did reach the build
    assert report["pids"] == "1024"
    assert report["memory"] == str((2048 + 2048 + 256) * 2**20)
    assert report["cpu"] == "200000 100000"
    assert report["workspace_mb"] == "2048"
    assert report["environment"] == "production"

    text = "\n".join(line["message"] for line in logs(deployment))
    assert token not in text and "hunter2-password" not in text
    assert "the token is [redacted]" in text
    assert "https://[redacted]@git.example.com/x.git" in text
    download = client.get(f"/api/deployments/{deployment}/logs.txt").text
    assert token not in download
