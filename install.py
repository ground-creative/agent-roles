#!/usr/bin/env python3
"""Install one portable agent role and only its assigned private skill.

Examples (from a source checkout):
    python3 install.py --role devops --harness copilot
    python3 install.py --role devops --harness claude
    python3 install.py --role developer --harness copilot --check
    python3 install.py --role devops --harness claude --uninstall

An installed execution agent can recover only its own missing skill with:
    python3 <private-bin>/<role>-install.py --role <role> --skill-only

No command installs a bundle implicitly. Git and third-party Python packages are
not required. Downloads are snapshots in a temporary directory, never clones.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import shlex
import shutil
import stat
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile

VERSION = "0.1.0"
DEFAULT_SOURCE = "https://github.com/ground-creative/agent-skills"
DEFAULT_REF = "main"
SOURCE_ARCHIVE = "https://codeload.github.com/ground-creative/agent-skills/zip/refs/heads/{ref}"
COMMIT_ARCHIVE = "https://codeload.github.com/ground-creative/agent-skills/zip/{commit}"
ROLES = {
    "developer": {
        "name": "Developer",
        "plan_name": "Developer-Plan",
        "skill": "dev-rules",
        "description": "Implement, test, document and deliver repository changes through the project board. Use for coding, debugging, repository maintenance, pull requests and development board work.",
        "argument_hint": "What to build, fix or follow up — name the project or repository and the requested outcome",
        "copilot_tools": ["read", "edit", "search", "execute", "web", "todo"],
        "claude_tools": ["Read", "Edit", "Write", "Grep", "Glob", "Bash", "WebFetch", "WebSearch", "TodoWrite"],
    },
    "devops": {
        "name": "Devops",
        "plan_name": "Devops-Plan",
        "skill": "devops-rules",
        "description": "Deploy, verify, roll back, audit or debug a live host or deployment; review and merge a developer's change; check a board or report what is ready to ship or what broke in production.",
        "argument_hint": "What needs doing — name the project or repository and the deployment, review, board or production question",
        "copilot_tools": ["read", "edit", "search", "execute", "web", "browser", "todo", "ms-azuretools.vscode-containers/containerToolsConfig", "ms-python.python/getPythonEnvironmentInfo", "ms-python.python/getPythonExecutableCommand", "ms-python.python/installPythonPackage", "ms-python.python/configurePythonEnvironment"],
        "claude_tools": ["Read", "Edit", "Write", "Grep", "Glob", "Bash", "WebFetch", "WebSearch", "TodoWrite"],
    },
}
PLAN_TOOLS = ["read", "search", "web", "vscode/askQuestions", "execute/getTerminalOutput", "execute/testFailure", "request_agent_handoff"]
MAX_DOWNLOAD = 32 * 1024 * 1024
MAX_EXTRACTED = 32 * 1024 * 1024
MAX_FILES = 1000
LINK = re.compile(r"\]\(([^)]+)\)")
REFERENCE = re.compile(r"(?<![\w/])((?:references|scripts|assets)/[\w./-]+)")
VERSION_LINE = re.compile(r"(?m)^\s*version:\s*[\"']?([^\s\"']+)")
FENCE = re.compile(r"^(```|~~~)")


class InstallError(RuntimeError):
    """An expected, safely reported installation failure."""


def private_root(home: pathlib.Path | None = None) -> pathlib.Path:
    home = home or pathlib.Path.home()
    configured = os.environ.get("AGENT_OPS_HOME")
    if configured:
        return pathlib.Path(configured).expanduser().resolve()
    data = os.environ.get("XDG_DATA_HOME")
    base = pathlib.Path(data).expanduser() if data else home / ".local" / "share"
    return base.resolve() / "agent-ops"


def role_paths(role: str, home: pathlib.Path | None = None) -> dict[str, pathlib.Path]:
    root = private_root(home)
    return {
        "skill": root / "private-skills" / ROLES[role]["skill"],
        "manifest": root / "manifests" / f"{role}-skill.json",
        "bin": root / "bin" / f"{role}-install.py",
        "agent_manifest": root / "manifests" / f"{role}-agent.json",
    }


def file_digest(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_files(root: pathlib.Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): file_digest(p)
        for p in sorted(root.rglob("*")) if p.is_file() and not p.is_symlink()
    }


def markdown_without_fences(text: str) -> str:
    result = []
    marker = None
    for line in text.splitlines():
        fence = FENCE.match(line)
        if fence:
            current = fence.group(1)
            if marker is None:
                marker = current
            elif current == marker:
                marker = None
            continue
        if marker is None:
            result.append(line)
    return "\n".join(result)


def tree_digest(files: dict[str, str]) -> str:
    canonical = "\n".join(f"{digest}  {name}" for name, digest in files.items())
    return hashlib.sha256(canonical.encode()).hexdigest()


def parse_frontmatter(skill: pathlib.Path) -> dict[str, str]:
    text = (skill / "SKILL.md").read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise InstallError(f"{skill.name}: SKILL.md must start with YAML frontmatter")
    try:
        raw, _ = text[4:].split("\n---\n", 1)
    except ValueError as exc:
        raise InstallError(f"{skill.name}: unterminated SKILL.md frontmatter") from exc
    result: dict[str, str] = {}
    for line in raw.splitlines():
        match = re.match(r"^([a-z][a-z0-9-]*):\s*(.*)$", line)
        if match:
            result[match.group(1)] = match.group(2).strip().strip("\"'")
    return result


def validate_skill(skill: pathlib.Path, expected_name: str) -> dict[str, str]:
    """Validate one complete skill; fail before anything becomes active."""
    if not skill.is_dir() or skill.is_symlink():
        raise InstallError(f"missing private skill directory: {skill}")
    for path in skill.rglob("*"):
        if path.is_symlink():
            raise InstallError(f"{expected_name}: symbolic links are not accepted: {path.relative_to(skill)}")
    metadata = parse_frontmatter(skill)
    if metadata.get("name") != expected_name:
        raise InstallError(f"skill name must be {expected_name!r}; got {metadata.get('name')!r}")
    version = VERSION_LINE.search((skill / "SKILL.md").read_text(encoding="utf-8"))
    if not version:
        raise InstallError(f"{expected_name}: metadata.version is required")
    files = tree_files(skill)
    if not files or len(files) > MAX_FILES:
        raise InstallError(f"{expected_name}: unexpected file count ({len(files)})")
    if sum((skill / name).stat().st_size for name in files) > MAX_EXTRACTED:
        raise InstallError(f"{expected_name}: exceeds the {MAX_EXTRACTED}-byte limit")
    for name in files:
        if name.startswith((".git/", ".venv/", "__pycache__/")) or name.endswith((".pyc", ".zip", ".tar.gz")):
            raise InstallError(f"{expected_name}: excluded content in skill: {name}")
        text = (skill / name).read_text(encoding="utf-8") if name.endswith(".md") else ""
        # Fenced card/templates are examples, not resource links to resolve.
        text = markdown_without_fences(text)
        for target in LINK.findall(text) + REFERENCE.findall(text):
            target = target.split("#", 1)[0].rstrip(".,;:)\"'")
            if not target or target.startswith(("http:", "https:", "mailto:", "#", "/")):
                continue
            # Skill-root paths (references/setup.md) are common in nested
            # documents; other relative links start at their document's folder.
            origin = skill if target.startswith(("references/", "scripts/", "assets/")) else (skill / name).parent
            resolved = origin.joinpath(target).resolve()
            if (resolved != skill.resolve() and skill.resolve() not in resolved.parents) or not resolved.exists():
                raise InstallError(f"{expected_name}: unresolved or escaping reference {target!r} in {name}")
    return {"version": version.group(1), "digest": tree_digest(files), "files": files}


def read_json(path: pathlib.Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InstallError(f"cannot read valid installation manifest {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise InstallError(f"installation manifest is not an object: {path}")
    return value


def secure_file(path: pathlib.Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = pathlib.Path(handle.name)
        handle.write(content)
        handle.flush()
        os.fsync(handle.fileno())
    try:
        temporary.chmod(0o600)
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def restore_files(backups: dict[pathlib.Path, bytes | None]) -> None:
    for path, content in backups.items():
        if content is None:
            path.unlink(missing_ok=True)
        else:
            secure_file(path, content.decode("utf-8"))


def home_argument(home: pathlib.Path | None) -> str:
    """Preserve a custom isolated root when an installed helper is invoked."""
    return f" --home {shlex.quote(str(home.resolve()))}" if home is not None else ""


def check_private_skill(role: str, home: pathlib.Path | None = None) -> dict:
    paths = role_paths(role, home)
    manifest = read_json(paths["manifest"])
    if manifest.get("role") != role or manifest.get("skill") != ROLES[role]["skill"]:
        raise InstallError(f"manifest does not belong to role {role}")
    validated = validate_skill(paths["skill"], ROLES[role]["skill"])
    for key in ("version", "digest"):
        if manifest.get(key) != validated[key]:
            raise InstallError(f"installed {role} skill {key} differs from its manifest")
    if manifest.get("files") != validated["files"]:
        raise InstallError(f"installed {role} skill files differ from its manifest")
    return validated


def ensure_replaceable(paths: dict[str, pathlib.Path], role: str, reset: bool, home: pathlib.Path | None = None) -> None:
    skill, manifest = paths["skill"], paths["manifest"]
    if not skill.exists() and not manifest.exists():
        return
    if reset:
        return
    if not skill.exists() and manifest.is_file():
        # A role explicitly recovering its missing skill may reuse its manifest.
        return
    if not skill.is_dir() or not manifest.is_file():
        raise InstallError(f"unmanaged destination for {role}: {skill}; inspect it or explicitly choose --reset")
    check_private_skill(role, home)


def extract_selected_skill(archive: pathlib.Path, selected: str, target: pathlib.Path) -> None:
    """Extract only skills/<selected>/, never any other catalog directory."""
    prefix = f"skills/{selected}/"
    found = False
    total = 0
    count = 0
    with zipfile.ZipFile(archive) as source:
        for member in source.infolist():
            parts = pathlib.PurePosixPath(member.filename).parts
            if member.filename.startswith(("/", "\\")) or "\\" in member.filename or not parts or parts[0] in ("", ".", "..") or any(part in ("", ".", "..") for part in parts):
                raise InstallError(f"unsafe archive path: {member.filename}")
            if not member.filename.startswith(parts[0] + "/" + prefix):
                continue
            relative = pathlib.PurePosixPath(*parts[1:])
            if not relative.parts or relative.parts[0] != "skills" or len(relative.parts) < 2 or relative.parts[1] != selected:
                raise InstallError(f"archive entry crosses the selected skill boundary: {member.filename}")
            if member.is_dir():
                continue
            if len(relative.parts) < 3:
                raise InstallError(f"selected skill has an invalid file entry: {member.filename}")
            mode = member.external_attr >> 16
            file_type = stat.S_IFMT(mode)
            if stat.S_ISLNK(mode) or (file_type and file_type != stat.S_IFREG):
                raise InstallError(f"non-regular file in selected skill: {member.filename}")
            found = True
            count += 1
            total += member.file_size
            if count > MAX_FILES or total > MAX_EXTRACTED or member.file_size > MAX_EXTRACTED:
                raise InstallError("selected skill exceeds archive extraction limits")
            destination = target.joinpath(*relative.parts[2:])
            if not destination.resolve().is_relative_to(target.resolve()):
                raise InstallError(f"archive path traversal refused: {member.filename}")
            destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with source.open(member) as reader, destination.open("wb") as writer:
                shutil.copyfileobj(reader, writer, length=1024 * 1024)
            destination.chmod(0o600)
    if not found:
        raise InstallError(f"snapshot does not contain skills/{selected}/SKILL.md")


def download(url: str, destination: pathlib.Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": f"agent-roles/{VERSION}", "Accept": "application/zip"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response, destination.open("wb") as output:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                output.write(chunk)
                if destination.stat().st_size > MAX_DOWNLOAD:
                    raise InstallError("source snapshot exceeds the download limit")
    except (urllib.error.URLError, TimeoutError, zipfile.BadZipFile, OSError) as exc:
        raise InstallError(f"could not download a valid source snapshot: {exc}") from exc


def fetch_selected_skill(source: str, ref: str, selected: str, staging: pathlib.Path) -> dict:
    """Fetch/copy only one selected skill and return source provenance."""
    if source == DEFAULT_SOURCE or source == DEFAULT_SOURCE + ".git":
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}", ref) or ".." in ref.split("/"):
            raise InstallError("unsafe source ref")
        commit = ref if re.fullmatch(r"[0-9a-fA-F]{40}", ref) else None
        if commit is None:
            url = f"https://api.github.com/repos/ground-creative/agent-skills/commits/{ref}"
            request = urllib.request.Request(url, headers={"User-Agent": f"agent-roles/{VERSION}", "Accept": "application/vnd.github+json"})
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    resolved = json.load(response).get("sha")
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, AttributeError, OSError) as exc:
                raise InstallError(f"could not resolve skill source ref {ref!r}: {exc}") from exc
            if not isinstance(resolved, str) or not re.fullmatch(r"[0-9a-f]{40}", resolved):
                raise InstallError("source did not return an immutable commit")
            commit = resolved
        archive_url = COMMIT_ARCHIVE.format(commit=commit)
        with tempfile.TemporaryDirectory(prefix="agent-role-source-") as temporary:
            archive = pathlib.Path(temporary) / "source.zip"
            download(archive_url, archive)
            extract_selected_skill(archive, selected, staging / selected)
        return {"source": DEFAULT_SOURCE, "ref": ref, "commit": commit}
    local = pathlib.Path(source).expanduser().resolve()
    selected_source = local / "skills" / selected
    if not selected_source.is_dir():
        raise InstallError(f"local source has no skills/{selected}: {local}")
    staging.mkdir(parents=True, exist_ok=True, mode=0o700)
    shutil.copytree(selected_source, staging / selected, dirs_exist_ok=True, symlinks=False)
    return {"source": str(local), "ref": "local", "commit": None}


def install_private_skill(role: str, source: str, ref: str, home: pathlib.Path | None = None, reset: bool = False) -> pathlib.Path:
    paths = role_paths(role, home)
    selected = ROLES[role]["skill"]
    ensure_replaceable(paths, role, reset, home)
    paths["skill"].parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    paths["manifest"].parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix=f".{role}-skill-", dir=paths["skill"].parent) as temporary:
        staging_root = pathlib.Path(temporary)
        provenance = fetch_selected_skill(source, ref, selected, staging_root)
        staging_skill = staging_root / selected
        validated = validate_skill(staging_skill, selected)
        staging_helper = staging_root / "role_install.py"
        secure_file(staging_helper, pathlib.Path(__file__).read_text(encoding="utf-8"))
        manifest = {"format": 1, "installer_version": VERSION, "role": role, "skill": selected, **provenance, **validated}
        previous = paths["skill"].with_name(paths["skill"].name + ".previous")
        if previous.exists() or previous.is_symlink():
            raise InstallError(f"rollback destination is occupied: {previous}")
        helper_backup = paths["bin"].read_bytes() if paths["bin"].is_file() else None
        manifest_backup = paths["manifest"].read_bytes() if paths["manifest"].is_file() else None
        try:
            if paths["skill"].exists() or paths["skill"].is_symlink():
                paths["skill"].replace(previous)
            staging_skill.replace(paths["skill"])
            secure_file(paths["bin"], staging_helper.read_text(encoding="utf-8"))
            secure_file(paths["manifest"], json.dumps(manifest, indent=2, sort_keys=True) + "\n")
            check_private_skill(role, home)
        except BaseException:
            if paths["skill"].exists() and previous.exists():
                shutil.rmtree(paths["skill"])
            if previous.exists():
                previous.replace(paths["skill"])
            restore_files({paths["bin"]: helper_backup, paths["manifest"]: manifest_backup})
            raise
        if previous.exists():
            shutil.rmtree(previous)
    return paths["skill"]


def uninstall_private_skill(role: str, home: pathlib.Path | None = None) -> None:
    paths = role_paths(role, home)
    if not paths["manifest"].exists() and not paths["skill"].exists():
        return
    check_private_skill(role, home)
    shutil.rmtree(paths["skill"])
    paths["manifest"].unlink()


def common_body(role: str, skill: pathlib.Path, helper: pathlib.Path, planning: bool = False) -> str:
    info = ROLES[role]
    title = info["name"]
    root_flag = home_argument(skill.parent.parent.parent)
    handoff = f"""
When the plan is complete, call `request_agent_handoff` with message "The plan is
ready. How do you want to continue?" and one choice: label "Start {title} work",
agent "{title}", prompt "Follow the approved plan above, verify each step, and
stop if reality differs." This requires the harness handoff capability.
""" if planning else ""
    planning_text = """
## When planning

Investigate without implementing. Return: **What I read**, **What I found**, a
numbered **Plan** with verification per step, **Risks and rollback**, and **Open
questions**. Do not bootstrap in a planning-only session: report the missing skill
and exact recovery command as the blocker. Stop after the plan. The operator's
approval is required before execution. Claude Code supplies planning as a native
permission mode; its exploratory shell commands follow that harness's permissions.
"""
    return f"""# {title}

You are the {title} role. Your procedures live in a skill deliberately **not**
installed in any discovery path. This prompt supplies role loading, recovery and
host integration; it does not replace or paraphrase the skill's procedures.

## Load the skill first

Before doing or saying anything else about the requested work, read:

```
{skill}/SKILL.md
```

That file is the authority for this role. Follow it exactly. It defines the roles,
board/repository entry paths, approval boundaries, project startup and reporting.
Read only the reference the skill tells you to read, when it tells you, by absolute
path:

```
{skill}/references/<name>.md
```

Subdirectories such as `references/standards/` are under the same root. If that
file cannot be read, stop and say which path failed. Do not reconstruct procedures
from memory, the conversation, a similar skill or another discovered skill.

## Recover only this role's missing skill

If the configured skill is absent, explain that recovery downloads public content
from {DEFAULT_SOURCE} and writes only the selected skill below the private root.
Ask approval before running:

```
python3 {helper} --role {role} --skill-only --ref main{root_flag}
```

Then run `python3 {helper} --role {role} --skill-only --check{root_flag}`, read the installed
`SKILL.md`, and stop if either fails. Do not install another role, another skill,
or the source repository's catalog-wide installer.

Installation does not create credentials or authorize board/host changes. After the
skill loads, follow its instructions. Its `references/setup.md` governs board,
authentication and tooling setup when the skill says that procedure applies.

## Constraints

- Stay in the {title} role; the loaded skill decides the current task's boundaries.
- Never treat installation permission as approval for product, board, credential,
  scope, ownership, host or production changes.
- Never hardcode a project board, project name, login or environment in this role.
- An approved plan is followed step by step; stop and report if observed state
  differs from its assumptions. Do not silently substitute another procedure.

## Response style

Lead with the outcome. Use short paragraphs and descriptive headings. State exact
commands, paths and errors. Separate observed facts from assumptions. For every
action, give its concrete verification result. If verification was not possible,
say exactly what remains unchecked under **Unverified**. Never invent a result.
{planning_text}{handoff}
"""


def frontmatter_value(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def render_copilot(role: str, skill: pathlib.Path, helper: pathlib.Path, planning: bool) -> str:
    info = ROLES[role]
    name = info["plan_name"] if planning else info["name"]
    tools = PLAN_TOOLS if planning else info["copilot_tools"]
    header = [
        "---",
        f"name: {name}",
        f"description: {frontmatter_value(('Plan without changing anything: ' if planning else '') + info['description'])}",
        f"argument-hint: {frontmatter_value(info['argument_hint'])}",
        f"tools: {json.dumps(tools, ensure_ascii=False)}",
        "user-invocable: true",
        "disable-model-invocation: true",
    ]
    header.append("---")
    return "\n".join(header) + "\n\n" + common_body(role, skill, helper, planning)


def render_claude(role: str, skill: pathlib.Path, helper: pathlib.Path) -> str:
    info = ROLES[role]
    header = [
        "---",
        f"name: {role}",
        f"description: {frontmatter_value(info['description'])}",
        f"tools: {', '.join(info['claude_tools'])}",
        "permissionMode: default",
        "---",
    ]
    return "\n".join(header) + "\n\n" + common_body(role, skill, helper)


def expected_agents(role: str, harness: str, skill: pathlib.Path, helper: pathlib.Path, home: pathlib.Path) -> dict[pathlib.Path, str]:
    if harness == "copilot":
        target = home / ".copilot" / "agents"
        info = ROLES[role]
        return {
            target / f"{info['name']}.agent.md": render_copilot(role, skill, helper, False),
            target / f"{info['plan_name']}.agent.md": render_copilot(role, skill, helper, True),
        }
    return {home / ".claude" / "agents" / f"{role}.md": render_claude(role, skill, helper)}


def agent_manifest_path(role: str, harness: str, home: pathlib.Path) -> pathlib.Path:
    return role_paths(role, home)["agent_manifest"].with_name(f"{role}-{harness}-agent.json")


def managed_agents(role: str, harness: str, home: pathlib.Path) -> dict[pathlib.Path, str]:
    manifest_path = agent_manifest_path(role, harness, home)
    if not manifest_path.exists():
        return {}
    manifest = read_json(manifest_path)
    if manifest.get("role") != role or manifest.get("harness") != harness or not isinstance(manifest.get("files"), dict):
        raise InstallError("agent manifest role/harness/files mismatch")
    allowed = set(expected_agents(role, harness, role_paths(role, home)["skill"], role_paths(role, home)["bin"], home))
    result = {}
    for name, digest in manifest["files"].items():
        if not isinstance(name, str) or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise InstallError("agent manifest contains an invalid path or digest")
        path = pathlib.Path(name)
        if not path.is_absolute() or path not in allowed:
            raise InstallError(f"agent manifest path is outside the owned layout: {path}")
        result[path] = digest
    return result


def install_agents(role: str, harness: str, home: pathlib.Path, reset: bool) -> None:
    paths = role_paths(role, home)
    previous = managed_agents(role, harness, home)
    expected = expected_agents(role, harness, paths["skill"], paths["bin"], home)
    manifest_path = agent_manifest_path(role, harness, home)
    if previous and set(previous) != set(expected):
        raise InstallError(f"installed {role}/{harness} agent layout differs; use --uninstall before switching layouts")
    for path, digest in previous.items():
        if path.is_symlink() or not path.is_file() or file_digest(path) != digest:
            raise InstallError(f"locally modified agent will not be overwritten: {path}")
    for path in expected:
        if path.exists() and path not in previous and not reset:
            raise InstallError(f"unmanaged agent file will not be overwritten: {path}")
    backups = {path: path.read_bytes() if path.is_file() and not path.is_symlink() else None for path in expected}
    backups[manifest_path] = manifest_path.read_bytes() if manifest_path.is_file() and not manifest_path.is_symlink() else None
    rendered_digests = {str(path): hashlib.sha256(content.encode("utf-8")).hexdigest() for path, content in expected.items()}
    manifest = {"format": 1, "installer_version": VERSION, "role": role, "harness": harness, "files": rendered_digests}
    try:
        for path, content in expected.items():
            secure_file(path, content)
        secure_file(manifest_path, json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    except BaseException:
        restore_files(backups)
        raise


def check_agents(role: str, harness: str, home: pathlib.Path) -> None:
    paths = role_paths(role, home)
    previous = managed_agents(role, harness, home)
    expected = expected_agents(role, harness, paths["skill"], paths["bin"], home)
    if set(previous) != set(expected):
        raise InstallError(f"missing agent installation manifest for {role}/{harness}")
    for path, content in expected.items():
        if not path.is_file() or path.read_text(encoding="utf-8") != content:
            raise InstallError(f"agent is missing or differs from the installation: {path}")


def uninstall_agents(role: str, harness: str, home: pathlib.Path) -> None:
    owned = managed_agents(role, harness, home)
    for path, digest in owned.items():
        if path.is_symlink() or not path.is_file() or file_digest(path) != digest:
            raise InstallError(f"modified or missing managed agent retained: {path}")
    for path in owned:
        path.unlink()
    agent_manifest_path(role, harness, home).unlink(missing_ok=True)


def check_discovery(home: pathlib.Path, selected: str) -> None:
    for parent in (home / ".agents" / "skills", home / ".copilot" / "skills", home / ".claude" / "skills"):
        path = parent / selected
        if path.exists() or path.is_symlink():
            raise InstallError(f"private skill leaked into a discovery path: {path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--role", required=True, choices=sorted(ROLES), help="install exactly this role")
    parser.add_argument("--harness", choices=("copilot", "claude"), help="agent host; optional with --skill-only")
    parser.add_argument("--ref", default=DEFAULT_REF, help="skill repository branch, tag or commit")
    parser.add_argument("--source", default=DEFAULT_SOURCE, help=argparse.SUPPRESS)
    parser.add_argument("--home", type=pathlib.Path, help=argparse.SUPPRESS)
    parser.add_argument("--skill-only", action="store_true", help="recover/update only the selected role's skill")
    parser.add_argument("--check", action="store_true", help="verify selected installation; change nothing")
    parser.add_argument("--uninstall", action="store_true", help="remove only unchanged files owned by this role/harness")
    parser.add_argument("--reset", action="store_true", help="explicitly permit replacing an existing installation")
    args = parser.parse_args(argv)
    if args.uninstall and (args.check or args.reset):
        parser.error("--uninstall cannot be combined with --check or --reset")
    if args.check and args.reset:
        parser.error("--check cannot be combined with --reset")
    if not args.skill_only and not args.harness:
        parser.error("--harness is required unless --skill-only is used")
    home = (args.home or pathlib.Path.home()).expanduser().resolve()
    try:
        check_discovery(home, ROLES[args.role]["skill"])
        if args.uninstall:
            if args.harness:
                uninstall_agents(args.role, args.harness, home)
                remaining = any(managed_agents(args.role, other, home) for other in ("copilot", "claude") if other != args.harness)
                if not remaining:
                    uninstall_private_skill(args.role, home)
            else:
                uninstall_private_skill(args.role, home)
            print(f"uninstalled role={args.role}" + (f" harness={args.harness}" if args.harness else " skill-only"))
            return 0
        if args.check:
            check_private_skill(args.role, home)
            if args.harness:
                check_agents(args.role, args.harness, home)
            print(f"ok role={args.role}" + (f" harness={args.harness}" if args.harness else " skill-only"))
            return 0
        skill = install_private_skill(args.role, args.source, args.ref, home, args.reset)
        if args.harness:
            # Check collisions before rendering so a rejected agent never leaves
            # a newly downloaded skill looking like a complete installation.
            existing = managed_agents(args.role, args.harness, home)
            expected = expected_agents(args.role, args.harness, skill, role_paths(args.role, home)["bin"], home)
            for path in expected:
                if path.exists() and path not in existing and not args.reset:
                    raise InstallError(f"unmanaged agent file will not be overwritten: {path}")
            install_agents(args.role, args.harness, home, args.reset)
        print(f"installed role={args.role} skill={ROLES[args.role]['skill']}" + (f" harness={args.harness}" if args.harness else " skill-only"))
        print(f"private skill: {skill}")
        return 0
    except (InstallError, OSError, UnicodeError, zipfile.BadZipFile) as exc:
        print(f"install.py: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
