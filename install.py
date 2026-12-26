#!/usr/bin/env python3
"""Install one role package on a supported agent harness.

Examples (from a source checkout):
    python3 install.py --role example --harness copilot
    python3 install.py --role example --harness claude
    python3 install.py --package ./roles/example --harness copilot --check

An installed role can recover only its own configured missing capability with:
    python3 <private-bin>/<role>-install.py --skill-only

No command installs a bundle implicitly. Role metadata, prompts and capabilities
live in independent packages, not in this runtime. Git and third-party packages
are not required. Downloads are temporary snapshots, never clones.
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

VERSION = "0.2.0"
DEFAULT_CATALOG = "https://raw.githubusercontent.com/ground-creative/agent-roles/main/roles"
MAX_DOWNLOAD = 32 * 1024 * 1024
MAX_EXTRACTED = 32 * 1024 * 1024
MAX_FILES = 1000
LINK = re.compile(r"\]\(([^)]+)\)")
REFERENCE = re.compile(r"(?<![\w/])((?:references|scripts|assets)/[\w./-]+)")
VERSION_LINE = re.compile(r"(?m)^\s*version:\s*[\"']?([^\s\"']+)")
FENCE = re.compile(r"^(```|~~~)")


class InstallError(RuntimeError):
    """An expected, safely reported installation failure."""


def load_role_package(location: str) -> dict:
    """Load one independent package from a local directory or URL prefix."""
    if "://" in location:
        base = location.rstrip("/")
        try:
            with urllib.request.urlopen(urllib.request.Request(base + "/role.json", headers={"User-Agent": f"agent-roles/{VERSION}"}), timeout=30) as response:
                config = json.load(response)
            with urllib.request.urlopen(urllib.request.Request(base + "/prompt.md", headers={"User-Agent": f"agent-roles/{VERSION}"}), timeout=30) as response:
                prompt = response.read().decode("utf-8")
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, UnicodeError, OSError) as exc:
            raise InstallError(f"cannot load role package {location}: {exc}") from exc
    else:
        root = pathlib.Path(location).expanduser().resolve()
        config = read_json(root / "role.json")
        prompt = (root / "prompt.md").read_text(encoding="utf-8")
    if not isinstance(config, dict) or not isinstance(prompt, str) or not prompt.strip():
        raise InstallError("role package requires role.json and a nonempty prompt.md")
    config["prompt"] = prompt
    validate_role(config)
    return config


def validate_role(role: dict) -> None:
    if role.get("schema") != 1 or not isinstance(role.get("id"), str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", role["id"]):
        raise InstallError("role package needs schema 1 and a lowercase-hyphen id")
    for field in ("name", "description", "argument_hint"):
        if not isinstance(role.get(field), str) or not role[field].strip():
            raise InstallError(f"role package requires nonempty {field}")
    harnesses = role.get("harnesses")
    if not isinstance(harnesses, dict) or not harnesses:
        raise InstallError("role package requires at least one harness")
    for name, harness in harnesses.items():
        if name not in ("copilot", "claude") or not isinstance(harness, dict) or not isinstance(harness.get("tools"), list) or not all(isinstance(tool, str) and tool for tool in harness["tools"]):
            raise InstallError(f"invalid harness configuration: {name}")
        if name == "copilot" and harness.get("planning") == "separate-view":
            if not isinstance(role.get("plan_name"), str) or not isinstance(harness.get("plan_tools"), list):
                raise InstallError("separate planning view needs plan_name and plan_tools")
    skill = role.get("skill")
    if skill is not None:
        if not isinstance(skill, dict) or not all(isinstance(skill.get(field), str) and skill[field] for field in ("source", "path", "ref")):
            raise InstallError("optional skill requires source, path and ref")
        path = pathlib.PurePosixPath(skill["path"])
        if path.is_absolute() or ".." in path.parts or len(path.parts) < 2:
            raise InstallError("optional skill path must be a safe repository-relative directory")


def resolve_role(role_id: str | None, package: str | None, catalog: str, installed: pathlib.Path | None = None) -> dict:
    if package:
        return load_role_package(package)
    if installed and installed.is_dir() and (installed / "role.json").is_file():
        return load_role_package(str(installed))
    if not role_id or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", role_id):
        raise InstallError("choose a role ID or --package URL/path")
    local = pathlib.Path(__file__).resolve().parent / "roles"
    if role_id and (local / role_id / "role.json").is_file():
        return load_role_package(str(local / role_id))
    if (local / "index.json").is_file():
        registry = read_json(local / "index.json")
        entry = registry.get("roles", {}).get(role_id)
        if not isinstance(entry, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", entry):
            raise InstallError(f"unknown role in local catalog: {role_id}")
        return load_role_package(str(local / entry))
    if "://" not in catalog:
        raise InstallError("a role package must be supplied when no local catalog exists")
    base = catalog.rstrip("/")
    try:
        with urllib.request.urlopen(urllib.request.Request(base + "/index.json", headers={"User-Agent": f"agent-roles/{VERSION}"}), timeout=30) as response:
            registry = json.load(response)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        raise InstallError(f"cannot load role catalog {base}: {exc}") from exc
    entry = registry.get("roles", {}).get(role_id) if isinstance(registry, dict) else None
    if not isinstance(entry, str) or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", entry):
        raise InstallError(f"unknown role in catalog: {role_id}")
    return load_role_package(base + "/" + entry)


def private_root(home: pathlib.Path | None = None) -> pathlib.Path:
    home = home or pathlib.Path.home()
    configured = os.environ.get("AGENT_OPS_HOME")
    if configured:
        return pathlib.Path(configured).expanduser().resolve()
    data = os.environ.get("XDG_DATA_HOME")
    base = pathlib.Path(data).expanduser() if data else home / ".local" / "share"
    return base.resolve() / "agent-ops"


def role_paths(role: dict, home: pathlib.Path | None = None) -> dict[str, pathlib.Path]:
    root = private_root(home)
    role_id = role["id"]
    return {
        "skill": root / "private-skills" / pathlib.PurePosixPath(role["skill"]["path"]).name if role.get("skill") else root / "private-skills" / role_id,
        "manifest": root / "manifests" / f"{role_id}-skill.json",
        "bin": root / "bin" / f"{role_id}-install.py",
        "package": root / "packages" / role_id,
        "agent_manifest": root / "manifests" / f"{role_id}-agent.json",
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


def validate_skill(skill: pathlib.Path, expected_name: str) -> dict[str, object]:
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


def check_private_skill(role: dict, home: pathlib.Path | None = None) -> dict:
    paths = role_paths(role, home)
    manifest = read_json(paths["manifest"])
    if manifest.get("role") != role["id"] or manifest.get("skill") != role["skill"]["path"]:
        raise InstallError(f"manifest does not belong to role {role['id']}")
    validated = validate_skill(paths["skill"], parse_frontmatter(paths["skill"]).get("name", ""))
    for key in ("version", "digest"):
        if manifest.get(key) != validated[key]:
            raise InstallError(f"installed {role['id']} skill {key} differs from its manifest")
    if manifest.get("files") != validated["files"]:
        raise InstallError(f"installed {role['id']} skill files differ from its manifest")
    return validated


def ensure_replaceable(paths: dict[str, pathlib.Path], role: dict, reset: bool, home: pathlib.Path | None = None) -> None:
    skill, manifest = paths["skill"], paths["manifest"]
    if not skill.exists() and not manifest.exists():
        return
    if reset:
        return
    if not skill.exists() and manifest.is_file():
        # A role explicitly recovering its missing skill may reuse its manifest.
        return
    if not skill.is_dir() or not manifest.is_file():
        raise InstallError(f"unmanaged destination for {role['id']}: {skill}; inspect it or explicitly choose --reset")
    check_private_skill(role, home)


def extract_selected_skill(archive: pathlib.Path, selected: str, target: pathlib.Path) -> None:
    """Extract only the configured skill path, never a sibling directory."""
    selected_path = pathlib.PurePosixPath(selected)
    if selected_path.is_absolute() or ".." in selected_path.parts or len(selected_path.parts) < 2:
        raise InstallError("unsafe selected skill path")
    prefix = selected_path.as_posix().rstrip("/") + "/"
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
            if len(relative.parts) < len(selected_path.parts) or relative.parts[:len(selected_path.parts)] != selected_path.parts:
                raise InstallError(f"archive entry crosses the selected skill boundary: {member.filename}")
            if member.is_dir():
                continue
            if len(relative.parts) == len(selected_path.parts):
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
            destination = target.joinpath(*relative.parts[len(selected_path.parts):])
            if not destination.resolve().is_relative_to(target.resolve()):
                raise InstallError(f"archive path traversal refused: {member.filename}")
            destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with source.open(member) as reader, destination.open("wb") as writer:
                shutil.copyfileobj(reader, writer, length=1024 * 1024)
            destination.chmod(0o600)
    if not found:
        raise InstallError(f"snapshot does not contain {selected_path.as_posix()}/SKILL.md")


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


def github_repository(source: str) -> tuple[str, str] | None:
    match = re.fullmatch(r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?", source)
    return (match.group(1), match.group(2)) if match else None


def fetch_selected_skill(role: dict, source: str | None, ref: str | None, staging: pathlib.Path) -> dict:
    """Fetch only the configured skill subtree for this role package."""
    skill = role["skill"]
    source = source or skill["source"]
    ref = ref or skill["ref"]
    relative = pathlib.PurePosixPath(skill["path"])
    if relative.is_absolute() or ".." in relative.parts or len(relative.parts) < 2:
        raise InstallError("unsafe skill path in role package")
    selected = relative.name
    repository = github_repository(source)
    if repository:
        owner, name = repository
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}", ref) or ".." in ref.split("/"):
            raise InstallError("unsafe source ref")
        commit = ref if re.fullmatch(r"[0-9a-fA-F]{40}", ref) else None
        if commit is None:
            url = f"https://api.github.com/repos/{owner}/{name}/commits/{ref}"
            request = urllib.request.Request(url, headers={"User-Agent": f"agent-roles/{VERSION}", "Accept": "application/vnd.github+json"})
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    resolved = json.load(response).get("sha")
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, AttributeError, OSError) as exc:
                raise InstallError(f"could not resolve skill source ref {ref!r}: {exc}") from exc
            if not isinstance(resolved, str) or not re.fullmatch(r"[0-9a-f]{40}", resolved):
                raise InstallError("source did not return an immutable commit")
            commit = resolved
        archive_url = f"https://codeload.github.com/{owner}/{name}/zip/{commit}"
        with tempfile.TemporaryDirectory(prefix="agent-role-source-") as temporary:
            archive = pathlib.Path(temporary) / "source.zip"
            download(archive_url, archive)
            extract_selected_skill(archive, skill["path"], staging / selected)
        return {"source": source, "ref": ref, "commit": commit}
    local = pathlib.Path(source).expanduser().resolve()
    selected_source = local.joinpath(*relative.parts)
    if not selected_source.is_dir():
        raise InstallError(f"local source has no {skill['path']}: {local}")
    staging.mkdir(parents=True, exist_ok=True, mode=0o700)
    shutil.copytree(selected_source, staging / selected, dirs_exist_ok=True, symlinks=False)
    return {"source": str(local), "ref": "local", "commit": None}


def install_private_skill(role: dict, source: str | None = None, ref: str | None = None, home: pathlib.Path | None = None, reset: bool = False) -> pathlib.Path:
    paths = role_paths(role, home)
    selected = pathlib.PurePosixPath(role["skill"]["path"]).name
    ensure_replaceable(paths, role, reset, home)
    paths["skill"].parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    paths["manifest"].parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(prefix=".skill-staging-", dir=paths["skill"].parent) as temporary:
        staging_root = pathlib.Path(temporary)
        provenance = fetch_selected_skill(role, source, ref, staging_root)
        staging_skill = staging_root / selected
        capability_name = parse_frontmatter(staging_skill).get("name", "")
        validated = validate_skill(staging_skill, capability_name)
        staging_helper = staging_root / "role_install.py"
        secure_file(staging_helper, pathlib.Path(__file__).read_text(encoding="utf-8"))
        manifest = {"format": 2, "installer_version": VERSION, "role": role["id"], "skill": role["skill"]["path"], **provenance, **validated}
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


def uninstall_private_skill(role: dict, home: pathlib.Path | None = None) -> None:
    paths = role_paths(role, home)
    if not paths["manifest"].exists() and not paths["skill"].exists():
        return
    check_private_skill(role, home)
    shutil.rmtree(paths["skill"])
    paths["manifest"].unlink()


def common_body(role: dict, skill: pathlib.Path, helper: pathlib.Path, planning: bool = False) -> str:
    title = role["name"]
    root_flag = home_argument(skill.parent.parent.parent)
    skill_config = role.get("skill")
    skill_text = ""
    if skill_config:
        skill_text = f"""
## Role capability

This role loads its private capability from:

```
{skill}/SKILL.md
```

Read it before work and follow its selected references relative to that directory.
If it cannot be read, say which path failed and stop; do not substitute remembered
procedures, another skill or another role. Recovery downloads public content from
{skill_config['source']} and writes only this role's configured capability.
Explain that machine change and ask approval before running:

```
python3 {helper} --skill-only{root_flag}
```

Then run `python3 {helper} --skill-only --check{root_flag}`. The helper is bound
to this role's private package, so it does not consult a catalog or install any
other role or skill. Package recovery does not itself run operational setup; the
loaded capability decides when its procedures apply.
"""
    handoff = f"""
When the plan is complete, call `request_agent_handoff` with message "The plan is
ready. How do you want to continue?" and one choice: label "Start {title} work",
agent "{title}", prompt "Follow the approved plan above, verify each step, and
stop if reality differs." This requires the harness handoff capability.
""" if planning else ""
    planning_text = """
## When planning

Investigate without implementing. Return evidence, assumptions, numbered steps
with verification, risks/rollback and open questions. Do not install or change
anything in a planning-only session. Stop after the plan; execution needs operator
approval. Claude Code supplies native plan mode with its own shell permissions.
"""
    return f"""# {title}

{role['prompt'].strip()}
{skill_text}
## Constraints

- Stay in this role; its own prompt and configured capabilities govern the work.
- Installation or recovery permission is not approval for unrelated changes.
- An approved plan stops if observed state contradicts its assumptions.
- Never invent a check or verification result; label unverified work clearly.
{planning_text}{handoff}
"""


def frontmatter_value(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def render_copilot(role: dict, skill: pathlib.Path, helper: pathlib.Path, planning: bool) -> str:
    name = role["plan_name"] if planning else role["name"]
    harness = role["harnesses"]["copilot"]
    tools = harness["plan_tools"] if planning else harness["tools"]
    header = [
        "---",
        f"name: {name}",
        f"description: {frontmatter_value(('Plan without changing anything: ' if planning else '') + role['description'])}",
        f"argument-hint: {frontmatter_value(role['argument_hint'])}",
        f"tools: {json.dumps(tools, ensure_ascii=False)}",
        "user-invocable: true",
        "disable-model-invocation: true",
    ]
    header.append("---")
    return "\n".join(header) + "\n\n" + common_body(role, skill, helper, planning)


def render_claude(role: dict, skill: pathlib.Path, helper: pathlib.Path) -> str:
    header = [
        "---",
        f"name: {role['id']}",
        f"description: {frontmatter_value(role['description'])}",
        f"tools: {', '.join(role['harnesses']['claude']['tools'])}",
        "permissionMode: default",
        "---",
    ]
    return "\n".join(header) + "\n\n" + common_body(role, skill, helper)


def expected_agents(role: dict, harness: str, skill: pathlib.Path, helper: pathlib.Path, home: pathlib.Path) -> dict[pathlib.Path, str]:
    if harness == "copilot":
        target = home / ".copilot" / "agents"
        outputs = {target / f"{role['name']}.agent.md": render_copilot(role, skill, helper, False)}
        if role["harnesses"]["copilot"].get("planning") == "separate-view":
            outputs[target / f"{role['plan_name']}.agent.md"] = render_copilot(role, skill, helper, True)
        return outputs
    return {home / ".claude" / "agents" / f"{role['id']}.md": render_claude(role, skill, helper)}


def agent_manifest_path(role: dict, harness: str, home: pathlib.Path) -> pathlib.Path:
    return role_paths(role, home)["agent_manifest"].with_name(f"{role['id']}-{harness}-agent.json")


def managed_agents(role: dict, harness: str, home: pathlib.Path) -> dict[pathlib.Path, str]:
    manifest_path = agent_manifest_path(role, harness, home)
    if not manifest_path.exists():
        return {}
    manifest = read_json(manifest_path)
    if manifest.get("role") != role["id"] or manifest.get("harness") != harness or not isinstance(manifest.get("files"), dict):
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


def install_agents(role: dict, harness: str, home: pathlib.Path, reset: bool) -> None:
    paths = role_paths(role, home)
    previous = managed_agents(role, harness, home)
    expected = expected_agents(role, harness, paths["skill"], paths["bin"], home)
    manifest_path = agent_manifest_path(role, harness, home)
    if previous and set(previous) != set(expected):
        raise InstallError(f"installed {role['id']}/{harness} agent layout differs; use --uninstall before switching layouts")
    for path, digest in previous.items():
        if path.is_symlink() or not path.is_file() or file_digest(path) != digest:
            raise InstallError(f"locally modified agent will not be overwritten: {path}")
    for path in expected:
        if path.exists() and path not in previous and not reset:
            raise InstallError(f"unmanaged agent file will not be overwritten: {path}")
    backups = {path: path.read_bytes() if path.is_file() and not path.is_symlink() else None for path in expected}
    backups[manifest_path] = manifest_path.read_bytes() if manifest_path.is_file() and not manifest_path.is_symlink() else None
    rendered_digests = {str(path): hashlib.sha256(content.encode("utf-8")).hexdigest() for path, content in expected.items()}
    manifest = {"format": 1, "installer_version": VERSION, "role": role["id"], "harness": harness, "files": rendered_digests}
    try:
        for path, content in expected.items():
            secure_file(path, content)
        secure_file(manifest_path, json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    except BaseException:
        restore_files(backups)
        raise


def check_agents(role: dict, harness: str, home: pathlib.Path) -> None:
    paths = role_paths(role, home)
    previous = managed_agents(role, harness, home)
    expected = expected_agents(role, harness, paths["skill"], paths["bin"], home)
    if set(previous) != set(expected):
        raise InstallError(f"missing agent installation manifest for {role}/{harness}")
    for path, content in expected.items():
        if not path.is_file() or path.read_text(encoding="utf-8") != content:
            raise InstallError(f"agent is missing or differs from the installation: {path}")


def uninstall_agents(role: dict, harness: str, home: pathlib.Path) -> None:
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
    parser.add_argument("--role", help="one catalog role ID; no bundle or other role is implied")
    parser.add_argument("--package", help="one role package directory or URL containing role.json and prompt.md")
    parser.add_argument("--catalog", default=DEFAULT_CATALOG, help=argparse.SUPPRESS)
    parser.add_argument("--harness", choices=("copilot", "claude"), help="agent host; optional with --skill-only")
    parser.add_argument("--ref", help="optional skill source branch, tag or commit override")
    parser.add_argument("--source", help=argparse.SUPPRESS)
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
        if args.package and args.role:
            raise InstallError("choose either --role or --package, not both")
        helper_match = re.fullmatch(r"([a-z0-9]+(?:-[a-z0-9]+)*)-install(?:\.py)?", pathlib.Path(__file__).name)
        if not args.role and args.skill_only and helper_match:
            args.role = helper_match.group(1)
        # An installed helper carries its package privately, so recovery does
        # not depend on this repository, its catalog or the original checkout.
        saved = private_root(home) / "packages" / args.role if args.role else None
        role = resolve_role(args.role, args.package, args.catalog, saved)
        if args.harness and args.harness not in role["harnesses"]:
            raise InstallError(f"role {role['id']} does not support harness {args.harness}")
        if role.get("skill"):
            check_discovery(home, pathlib.PurePosixPath(role["skill"]["path"]).name)
        if args.uninstall:
            if args.harness:
                uninstall_agents(role, args.harness, home)
                remaining = any(managed_agents(role, other, home) for other in role["harnesses"] if other != args.harness)
                if not remaining and role.get("skill"):
                    uninstall_private_skill(role, home)
            elif role.get("skill"):
                uninstall_private_skill(role, home)
            print(f"uninstalled role={role['id']}" + (f" harness={args.harness}" if args.harness else " skill-only"))
            return 0
        if args.check:
            if role.get("skill"):
                check_private_skill(role, home)
            if args.harness:
                check_agents(role, args.harness, home)
            print(f"ok role={role['id']}" + (f" harness={args.harness}" if args.harness else " skill-only"))
            return 0
        if args.skill_only and not role.get("skill"):
            raise InstallError(f"role {role['id']} has no skill to recover")
        if role.get("skill"):
            skill = install_private_skill(role, args.source, args.ref, home, args.reset)
        else:
            skill = role_paths(role, home)["skill"]
        if args.harness:
            package = role_paths(role, home)["package"]
            secure_file(package / "role.json", json.dumps({key: value for key, value in role.items() if key != "prompt"}, indent=2, sort_keys=True) + "\n")
            secure_file(package / "prompt.md", role["prompt"])
            existing = managed_agents(role, args.harness, home)
            expected = expected_agents(role, args.harness, skill, role_paths(role, home)["bin"], home)
            for path in expected:
                if path.exists() and path not in existing and not args.reset:
                    raise InstallError(f"unmanaged agent file will not be overwritten: {path}")
            install_agents(role, args.harness, home, args.reset)
        print(f"installed role={role['id']}" + (f" harness={args.harness}" if args.harness else " skill-only"))
        if role.get("skill"):
            print(f"private skill: {skill}")
        return 0
    except (InstallError, OSError, UnicodeError, zipfile.BadZipFile) as exc:
        print(f"install.py: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
