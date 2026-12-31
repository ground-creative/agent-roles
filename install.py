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
import getpass
import hashlib
import json
import os
import pathlib
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile

VERSION = "0.4.6"
DEFAULT_CATALOG = (
    "https://raw.githubusercontent.com/ground-creative/agent-roles/main/roles"
)
MAX_DOWNLOAD = 32 * 1024 * 1024
MAX_EXTRACTED = 32 * 1024 * 1024
MAX_FILES = 1000
LINK = re.compile(r"\]\(([^)]+)\)")
REFERENCE = re.compile(r"(?<![\w/])((?:references|scripts|assets)/[\w./-]+)")
VERSION_LINE = re.compile(r"(?m)^\s*version:\s*[\"']?([^\s\"']+)")
INSTALLER_VERSION_LINE = re.compile(r'(?m)^VERSION = "(\d+\.\d+\.\d+)"')
FENCE = re.compile(r"^(```|~~~)")
PLACEHOLDER = re.compile(r"\{\{([A-Z_]+)\}\}")
PROJECT_OPTION_PLACEHOLDER = "<project {}>"
ASSIGNEE_PLACEHOLDER = "<the account that created the board>"


class InstallError(RuntimeError):
    """An expected, safely reported installation failure."""


def load_role_package(location: str) -> dict:
    """Load one independent package from a local directory or URL prefix."""
    if "://" in location:
        base = location.rstrip("/")
        try:

            def fetch(name: str) -> bytes:
                request = urllib.request.Request(
                    base + "/" + name, headers={"User-Agent": f"agent-roles/{VERSION}"}
                )
                with urllib.request.urlopen(request, timeout=30) as response:
                    return response.read()

            config = json.loads(fetch("role.json").decode("utf-8"))
            prompt = fetch("prompt.md").decode("utf-8")
            try:
                plan = fetch("plan.md").decode("utf-8")
            except urllib.error.HTTPError as exc:
                if exc.code != 404:
                    raise
                plan = ""
        except (
            urllib.error.URLError,
            TimeoutError,
            json.JSONDecodeError,
            UnicodeError,
            OSError,
        ) as exc:
            raise InstallError(f"cannot load role package {location}: {exc}") from exc
        plan_text: str | None = plan
    else:
        root = pathlib.Path(location).expanduser().resolve()
        config = read_json(root / "role.json")
        prompt = (root / "prompt.md").read_text(encoding="utf-8")
        plan_path = root / "plan.md"
        plan_text = (
            plan_path.read_text(encoding="utf-8") if plan_path.is_file() else None
        )
    if (
        not isinstance(config, dict)
        or not isinstance(prompt, str)
        or not prompt.strip()
    ):
        raise InstallError("role package requires role.json and a nonempty prompt.md")
    config["prompt"] = prompt
    if plan_text and plan_text.strip():
        config["plan"] = plan_text
    validate_role(config)
    return config


def validate_role(role: dict) -> None:
    if (
        role.get("schema") != 1
        or not isinstance(role.get("id"), str)
        or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", role["id"])
    ):
        raise InstallError("role package needs schema 1 and a lowercase-hyphen id")
    if "version" in role and (
        not isinstance(role["version"], str)
        or not re.fullmatch(r"\d+\.\d+\.\d+", role["version"])
    ):
        raise InstallError("role version must be semantic major.minor.patch")
    for field in ("name", "description", "argument_hint"):
        if not isinstance(role.get(field), str) or not role[field].strip():
            raise InstallError(f"role package requires nonempty {field}")
    harnesses = role.get("harnesses")
    if not isinstance(harnesses, dict) or not harnesses:
        raise InstallError("role package requires at least one harness")
    for name, harness in harnesses.items():
        if (
            name not in ("copilot", "claude")
            or not isinstance(harness, dict)
            or not isinstance(harness.get("tools"), list)
            or not all(isinstance(tool, str) and tool for tool in harness["tools"])
        ):
            raise InstallError(f"invalid harness configuration: {name}")
            if not str(role.get("plan", "")).strip():
                raise InstallError(
                    "a separate planning view needs a plan.md with the planning instructions"
                )
        if name == "copilot" and harness.get("planning") == "separate-view":
            if not isinstance(role.get("plan_name"), str) or not isinstance(
                harness.get("plan_tools"), list
            ):
                raise InstallError(
                    "separate planning view needs plan_name and plan_tools"
                )
    skill = role.get("skill")
    if skill is not None:
        if not isinstance(skill, dict) or not all(
            isinstance(skill.get(field), str) and skill[field]
            for field in ("source", "path", "ref")
        ):
            raise InstallError("optional skill requires source, path and ref")
        path = pathlib.PurePosixPath(skill["path"])
        if path.is_absolute() or ".." in path.parts or len(path.parts) < 2:
            raise InstallError(
                "optional skill path must be a safe repository-relative directory"
            )
    mcp = role.get("mcp")
    if mcp is not None:
        if not isinstance(mcp, dict) or not all(
            isinstance(mcp.get(field), str) and mcp[field]
            for field in ("source", "path", "ref", "server", "role")
        ):
            raise InstallError(
                "optional mcp requires source, path, ref, server and role"
            )
        if mcp["role"] != role["id"] or not re.fullmatch(
            r"agent-board-[a-z0-9-]+", mcp["server"]
        ):
            raise InstallError("mcp role/server must match the role package")
        path = pathlib.PurePosixPath(mcp["path"])
        if path.is_absolute() or ".." in path.parts:
            raise InstallError("mcp path must be a safe repository-relative directory")
        if (
            not github_repository(mcp["source"])
            and not pathlib.Path(mcp["source"]).is_dir()
        ):
            raise InstallError(
                "mcp source must be a GitHub repository URL or an existing local directory"
            )
        if mcp["path"] != ".":
            raise InstallError(
                "the agent-board package must be the MCP repository root"
            )
        copilot = harnesses.get("copilot")
        if isinstance(copilot, dict):
            tool_lists = [("tools", copilot["tools"])]
            if copilot.get("planning") == "separate-view":
                plan_tools = copilot.get("plan_tools")
                tool_lists.append(
                    ("plan_tools", plan_tools if isinstance(plan_tools, list) else [])
                )
            for field, tools in tool_lists:
                if not any(
                    isinstance(tool, str)
                    and (tool == mcp["server"] or tool.startswith(mcp["server"] + "/"))
                    for tool in tools
                ):
                    raise InstallError(
                        f"role {role['id']} declares mcp server {mcp['server']} "
                        f"but copilot {field} does not reference it"
                    )


def resolve_role(
    role_id: str | None,
    package: str | None,
    catalog: str,
    installed: pathlib.Path | None = None,
) -> dict:
    if package:
        return load_role_package(package)
    if installed and installed.is_dir() and (installed / "role.json").is_file():
        return load_role_package(str(installed))
    if not role_id or not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", role_id):
        raise InstallError("choose a role ID or --package URL/path")
    local = pathlib.Path(__file__).resolve().parent / "roles"
    if (
        catalog == DEFAULT_CATALOG
        and role_id
        and (local / role_id / "role.json").is_file()
    ):
        return load_role_package(str(local / role_id))
    if catalog == DEFAULT_CATALOG and (local / "index.json").is_file():
        registry = read_json(local / "index.json")
        entry = registry.get("roles", {}).get(role_id)
        if not isinstance(entry, str) or not re.fullmatch(
            r"[a-z0-9]+(?:-[a-z0-9]+)*", entry
        ):
            raise InstallError(f"unknown role in local catalog: {role_id}")
        return load_role_package(str(local / entry))
    if "://" not in catalog:
        raise InstallError(
            "a role package must be supplied when no local catalog exists"
        )
    base = catalog.rstrip("/")
    try:
        with urllib.request.urlopen(
            urllib.request.Request(
                base + "/index.json", headers={"User-Agent": f"agent-roles/{VERSION}"}
            ),
            timeout=30,
        ) as response:
            registry = json.load(response)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        raise InstallError(f"cannot load role catalog {base}: {exc}") from exc
    entry = (
        registry.get("roles", {}).get(role_id) if isinstance(registry, dict) else None
    )
    if not isinstance(entry, str) or not re.fullmatch(
        r"[a-z0-9]+(?:-[a-z0-9]+)*", entry
    ):
        raise InstallError(f"unknown role in catalog: {role_id}")
    return load_role_package(base + "/" + entry)


def private_root(home: pathlib.Path | None = None) -> pathlib.Path:
    explicit_home = home is not None and home_argument(home) != ""
    home = home or pathlib.Path.home()
    configured = os.environ.get("AGENT_OPS_HOME")
    if configured and not explicit_home:
        return pathlib.Path(configured).expanduser().resolve()
    data = os.environ.get("XDG_DATA_HOME")
    base = (
        pathlib.Path(data).expanduser()
        if data and not explicit_home
        else home / ".local" / "share"
    )
    return base.resolve() / "agent-ops"


def role_paths(role: dict, home: pathlib.Path | None = None) -> dict[str, pathlib.Path]:
    root = private_root(home)
    role_id = role["id"]
    return {
        "skill": (
            root / "private-skills" / pathlib.PurePosixPath(role["skill"]["path"]).name
            if role.get("skill")
            else root / "private-skills" / role_id
        ),
        "manifest": root / "manifests" / f"{role_id}-skill.json",
        "bin": root / "bin" / f"{role_id}-install.py",
        "package": root / "packages" / role_id,
        "mcp": root / "mcp" / role_id,
        "mcp_manifest": root / "manifests" / f"{role_id}-mcp.json",
        "mcp_launcher": root / "bin" / f"{role_id}-mcp",
        "mcp_credential": root / "credentials" / f"{role_id}-github-token",
        "agent_manifest": root / "manifests" / f"{role_id}-agent.json",
    }


def file_digest(path: pathlib.Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def tree_files(root: pathlib.Path) -> dict[str, str]:
    return {
        p.relative_to(root).as_posix(): file_digest(p)
        for p in sorted(root.rglob("*"))
        if p.is_file() and not p.is_symlink()
    }


def runtime_files(root: pathlib.Path) -> dict[str, str]:
    """Hash regular files and safe relative npm links without following them."""
    result: dict[str, str] = {}
    for directory, folders, files in os.walk(root, followlinks=False):
        current = pathlib.Path(directory)
        for name in folders + files:
            path = current / name
            relative = path.relative_to(root).as_posix()
            if path.is_symlink():
                target = pathlib.Path(os.readlink(path))
                resolved = path.parent / target
                if (
                    target.is_absolute()
                    or not resolved.resolve().is_relative_to(root.resolve())
                    or not resolved.exists()
                ):
                    raise InstallError(f"unsafe or broken MCP runtime link: {relative}")
                result[relative] = (
                    "link:" + hashlib.sha256(os.readlink(path).encode()).hexdigest()
                )
                if name in folders:
                    folders.remove(name)
            elif path.is_file():
                result[relative] = file_digest(path)
    return result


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
            raise InstallError(
                f"{expected_name}: symbolic links are not accepted: {path.relative_to(skill)}"
            )
    metadata = parse_frontmatter(skill)
    if metadata.get("name") != expected_name:
        raise InstallError(
            f"skill name must be {expected_name!r}; got {metadata.get('name')!r}"
        )
    version = VERSION_LINE.search((skill / "SKILL.md").read_text(encoding="utf-8"))
    if not version:
        raise InstallError(f"{expected_name}: metadata.version is required")
    files = tree_files(skill)
    if not files or len(files) > MAX_FILES:
        raise InstallError(f"{expected_name}: unexpected file count ({len(files)})")
    if sum((skill / name).stat().st_size for name in files) > MAX_EXTRACTED:
        raise InstallError(f"{expected_name}: exceeds the {MAX_EXTRACTED}-byte limit")
    for name in files:
        if name.startswith((".git/", ".venv/", "__pycache__/")) or name.endswith(
            (".pyc", ".zip", ".tar.gz")
        ):
            raise InstallError(f"{expected_name}: excluded content in skill: {name}")
        text = (
            (skill / name).read_text(encoding="utf-8") if name.endswith(".md") else ""
        )
        # Fenced card/templates are examples, not resource links to resolve.
        text = markdown_without_fences(text)
        for target in LINK.findall(text) + REFERENCE.findall(text):
            target = target.split("#", 1)[0].rstrip(".,;:)\"'")
            if not target or target.startswith(
                ("http:", "https:", "mailto:", "#", "/")
            ):
                continue
            # Skill-root paths (references/example.md) are common in nested
            # documents; other relative links start at their document's folder.
            origin = (
                skill
                if target.startswith(("references/", "scripts/", "assets/"))
                else (skill / name).parent
            )
            resolved = origin.joinpath(target).resolve()
            if (
                resolved != skill.resolve() and skill.resolve() not in resolved.parents
            ) or not resolved.exists():
                raise InstallError(
                    f"{expected_name}: unresolved or escaping reference {target!r} in {name}"
                )
    return {"version": version.group(1), "digest": tree_digest(files), "files": files}


def read_json(path: pathlib.Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InstallError(
            f"cannot read valid installation manifest {path}: {exc}"
        ) from exc
    if not isinstance(value, dict):
        raise InstallError(f"installation manifest is not an object: {path}")
    return value


def mcp_launcher_text(role: dict, home: pathlib.Path) -> str:
    credential = shlex.quote(str(role_paths(role, home)["mcp_credential"]))
    return f"""#!/bin/sh
# Read the local credential without printing or logging it.
set -eu
if IFS= read -r GITHUB_TOKEN < {credential} || [ -n "${{GITHUB_TOKEN:-}}" ]; then
    case $GITHUB_TOKEN in
        *"$(printf '\\r')"*) printf '%s\\n' 'Invalid stored GitHub credential' >&2; exit 1 ;;
    esac
    if [ -n "$GITHUB_TOKEN" ]; then
        export GITHUB_TOKEN
        exec "$@"
    fi
fi
printf '%s\\n' 'GitHub credential missing. Ask the operator to run the installed role helper with --credentials in their own terminal; the agent must not run it.' >&2
exit 1
"""


def credential_scopes(role: dict) -> str:
    """Return the documented least-privilege scopes for this role."""
    if role["id"] == "devops":
        return "repo, project and read:org"
    return "repo, project and read:org"


def credential_operator_handoff(role: dict, home: pathlib.Path) -> str:
    """Instructions for the agent to give the user, not a command to execute."""
    command = f"python3 {shlex.quote(str(role_paths(role, home)['bin']))} --credentials"
    return f"""Credential pending: relay this handoff verbatim; the agent must not run the command.

AGENT: DO NOT run this command, open a terminal for it, or retry it elsewhere.
Copy the handoff exactly as written, including the full absolute path and the
token-creation steps. Never use a relative path, never cd, never shorten it, and
never send only the command without the steps above it.

Reply only with this, then stop:

Credential pending. Do not paste the token into chat. Create the token first, then run the command in your own terminal and paste it at the hidden prompt:

1. Sign in to GitHub with the account {role['name']} will use.
2. Open https://github.com/settings/tokens (Settings -> Developer settings -> Personal access tokens -> Tokens (classic)).
3. Choose Generate new token -> Generate new token (classic), name it, and choose a limited expiry.
4. Select exactly {credential_scopes(role)}. Do not select admin:org or workflow.
5. Make sure the account has access to the required repositories and the organization Projects board.
6. Keep the token page open, open your own terminal, and run:

```bash
{command}
```

Paste the token at the `{role['name']} GitHub token:` hidden prompt and press Enter.

Only after the user says it finished may the agent run --check. Never ask for the token in chat."""


def assert_private_path(path: pathlib.Path, mode: int) -> None:
    try:
        details = path.lstat()
    except FileNotFoundError as exc:
        raise InstallError(f"required private file is missing: {path}") from exc
    if not stat.S_ISREG(details.st_mode) or path.is_symlink():
        raise InstallError(f"private file must be a regular file, not a link: {path}")
    if details.st_uid != os.getuid():
        raise InstallError(f"private file is owned by another user: {path}")
    actual = stat.S_IMODE(details.st_mode)
    if actual != mode:
        raise InstallError(
            f"private file permissions must be {mode:04o}, not {actual:04o}: {path}"
        )


def write_private_credential(paths: dict[str, pathlib.Path], value: str) -> None:
    path = paths["mcp_credential"]
    if not value or "\n" in value or "\r" in value:
        raise InstallError("GitHub token cannot be empty or contain multiple lines")
    if path.exists() or path.is_symlink():
        assert_private_path(path, 0o600)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.parent.stat().st_mode & 0o077:
        raise InstallError(
            f"private credential directory must be accessible only to its owner: {path.parent}"
        )
    secure_file(path, value + "\n")
    assert_private_path(path, 0o600)


def configure_mcp_credential(role: dict, home: pathlib.Path) -> None:
    """Operator-run command: write only the token file, never install components."""
    if not role.get("mcp"):
        raise InstallError(f"role {role['id']} has no MCP credential")
    paths = role_paths(role, home)
    if paths["mcp_credential"].exists() or paths["mcp_credential"].is_symlink():
        raise InstallError(
            "a GitHub credential already exists; revoke/delete it locally before adding a replacement"
        )
    print(
        f"Paste a limited-expiry classic GitHub PAT with {credential_scopes(role)}. "
        "Typing is hidden. This command changes no installed components.",
        flush=True,
    )
    write_private_credential(paths, getpass.getpass(f"{role['name']} GitHub token: "))
    print("GitHub credential saved privately; its value was not displayed.")


def ensure_mcp_credentials(role: dict, home: pathlib.Path) -> None:
    """Install/check only the launcher; never prompt during an agent installation."""
    paths = role_paths(role, home)
    if paths["mcp_credential"].is_file() and not paths["mcp_credential"].is_symlink():
        assert_private_path(paths["mcp_credential"], 0o600)
    elif paths["mcp_credential"].exists() or paths["mcp_credential"].is_symlink():
        raise InstallError(
            f"private credential must be a regular file: {paths['mcp_credential']}"
        )
    launcher = paths["mcp_launcher"]
    if launcher.exists() or launcher.is_symlink():
        assert_private_path(launcher, 0o700)
        if launcher.read_text(encoding="utf-8") != mcp_launcher_text(role, home):
            raise InstallError(
                f"modified private MCP launcher will not be replaced: {launcher}"
            )
    else:
        launcher.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=launcher.parent, delete=False
        ) as handle:
            temporary = pathlib.Path(handle.name)
            handle.write(mcp_launcher_text(role, home))
        try:
            temporary.chmod(0o700)
            temporary.replace(launcher)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    assert_private_path(launcher, 0o700)
    if paths["mcp_credential"].is_file():
        print(f"GitHub credential is configured privately for {role['id']}.")
    else:
        print(credential_operator_handoff(role, home))


def check_mcp_launcher(role: dict, home: pathlib.Path) -> None:
    paths = role_paths(role, home)
    assert_private_path(paths["mcp_launcher"], 0o700)
    if paths["mcp_launcher"].read_text(encoding="utf-8") != mcp_launcher_text(
        role, home
    ):
        raise InstallError("private MCP launcher differs from its expected content")


def check_mcp_credentials(role: dict, home: pathlib.Path) -> None:
    paths = role_paths(role, home)
    check_mcp_launcher(role, home)
    assert_private_path(paths["mcp_credential"], 0o600)
    credential = paths["mcp_credential"].read_text(encoding="utf-8")
    if (
        not credential.rstrip("\n")
        or credential.count("\n") != 1
        or not credential.endswith("\n")
    ):
        raise InstallError("stored GitHub credential is empty or malformed")


def secure_file(path: pathlib.Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", dir=path.parent, delete=False
    ) as handle:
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
    if (
        manifest.get("role") != role["id"]
        or manifest.get("skill") != role["skill"]["path"]
    ):
        raise InstallError(f"manifest does not belong to role {role['id']}")
    validated = validate_skill(
        paths["skill"], parse_frontmatter(paths["skill"]).get("name", "")
    )
    for key in ("version", "digest"):
        if manifest.get(key) != validated[key]:
            raise InstallError(
                f"installed {role['id']} skill {key} differs from its manifest"
            )
    if manifest.get("files") != validated["files"]:
        raise InstallError(
            f"installed {role['id']} skill files differ from its manifest"
        )
    return validated


def ensure_replaceable(
    paths: dict[str, pathlib.Path],
    role: dict,
    reset: bool,
    home: pathlib.Path | None = None,
) -> None:
    skill, manifest = paths["skill"], paths["manifest"]
    if not skill.exists() and not manifest.exists():
        return
    if reset:
        return
    if not skill.exists() and manifest.is_file():
        # A role explicitly recovering its missing skill may reuse its manifest.
        return
    if not skill.is_dir() or not manifest.is_file():
        raise InstallError(
            f"unmanaged destination for {role['id']}: {skill}; inspect it or explicitly choose --reset"
        )
    check_private_skill(role, home)


def extract_selected_skill(
    archive: pathlib.Path, selected: str, target: pathlib.Path
) -> None:
    """Extract only the configured skill path, never a sibling directory."""
    selected_path = pathlib.PurePosixPath(selected)
    if (
        selected_path.is_absolute()
        or ".." in selected_path.parts
        or len(selected_path.parts) < 2
    ):
        raise InstallError("unsafe selected skill path")
    prefix = selected_path.as_posix().rstrip("/") + "/"
    found = False
    total = 0
    count = 0
    with zipfile.ZipFile(archive) as source:
        for member in source.infolist():
            if member.filename.endswith("/") and member.filename.count("/") == 1:
                continue
            parts = pathlib.PurePosixPath(member.filename).parts
            if (
                member.filename.startswith(("/", "\\"))
                or "\\" in member.filename
                or not parts
                or parts[0] in ("", ".", "..")
                or any(part in ("", ".", "..") for part in parts)
            ):
                raise InstallError(f"unsafe archive path: {member.filename}")
            if not member.filename.startswith(parts[0] + "/" + prefix):
                continue
            relative = pathlib.PurePosixPath(*parts[1:])
            if (
                len(relative.parts) < len(selected_path.parts)
                or relative.parts[: len(selected_path.parts)] != selected_path.parts
            ):
                raise InstallError(
                    f"archive entry crosses the selected skill boundary: {member.filename}"
                )
            if member.is_dir():
                continue
            if len(relative.parts) == len(selected_path.parts):
                raise InstallError(
                    f"selected skill has an invalid file entry: {member.filename}"
                )
            mode = member.external_attr >> 16
            file_type = stat.S_IFMT(mode)
            if stat.S_ISLNK(mode) or (file_type and file_type != stat.S_IFREG):
                raise InstallError(
                    f"non-regular file in selected skill: {member.filename}"
                )
            found = True
            count += 1
            total += member.file_size
            if (
                count > MAX_FILES
                or total > MAX_EXTRACTED
                or member.file_size > MAX_EXTRACTED
            ):
                raise InstallError("selected skill exceeds archive extraction limits")
            destination = target.joinpath(*relative.parts[len(selected_path.parts) :])
            if not destination.resolve().is_relative_to(target.resolve()):
                raise InstallError(f"archive path traversal refused: {member.filename}")
            destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with source.open(member) as reader, destination.open("wb") as writer:
                shutil.copyfileobj(reader, writer, length=1024 * 1024)
            destination.chmod(0o600)
    if not found:
        raise InstallError(
            f"snapshot does not contain {selected_path.as_posix()}/SKILL.md"
        )


def download(url: str, destination: pathlib.Path) -> None:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": f"agent-roles/{VERSION}", "Accept": "application/zip"},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response, destination.open(
            "wb"
        ) as output:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                output.write(chunk)
                if destination.stat().st_size > MAX_DOWNLOAD:
                    raise InstallError("source snapshot exceeds the download limit")
    except (urllib.error.URLError, TimeoutError, zipfile.BadZipFile, OSError) as exc:
        raise InstallError(
            f"could not download a valid source snapshot: {exc}"
        ) from exc


def github_repository(source: str) -> tuple[str, str] | None:
    match = re.fullmatch(
        r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?", source
    )
    return (match.group(1), match.group(2)) if match else None


def remote_skill_head(role: dict, manifest: dict) -> str | None:
    """Return the commit the skill's branch points at now, or None when unknown."""
    skill = role.get("skill")
    if not skill:
        return None
    repository = github_repository(manifest.get("source") or skill["source"])
    ref = manifest.get("ref") or skill["ref"]
    if (
        not repository
        or not isinstance(ref, str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}", ref)
        or ".." in ref.split("/")
    ):
        return None
    owner, name = repository
    request = urllib.request.Request(
        f"https://api.github.com/repos/{owner}/{name}/commits/{ref}",
        headers={
            "User-Agent": f"agent-roles/{VERSION}",
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            head = json.load(response).get("sha")
    except (
        urllib.error.URLError,
        TimeoutError,
        json.JSONDecodeError,
        AttributeError,
        OSError,
    ):
        return None
    return (
        head if isinstance(head, str) and re.fullmatch(r"[0-9a-f]{40}", head) else None
    )


def check_skill_update(
    role: dict, home: pathlib.Path, candidate: dict | None = None
) -> str:
    """Report whether the installed skill is current. Changes nothing."""
    manifest = read_json(role_paths(role, home)["manifest"])
    check_private_skill(role, home)
    installed = manifest.get("commit")
    if not isinstance(installed, str) or not re.fullmatch(r"[0-9a-f]{40}", installed):
        return "unknown: the installed skill did not come from a pinned commit"
    source_role = candidate or role
    provenance = dict(manifest)
    if candidate and candidate.get("skill"):
        if candidate["skill"]["path"] != manifest.get("skill"):
            return "update available: the candidate changes the managed skill path"
        provenance["source"] = candidate["skill"]["source"]
        provenance["ref"] = candidate["skill"]["ref"]
    head = remote_skill_head(source_role, provenance)
    if head is None:
        return "unknown: the skill source could not be reached"
    if head == installed:
        return f"current: {manifest['skill']} at {installed[:12]}"
    return f"update available: {manifest['skill']} is at {installed[:12]} and the source is at {head[:12]}"


def fetch_selected_skill(
    role: dict, source: str | None, ref: str | None, staging: pathlib.Path
) -> dict:
    """Fetch only the configured skill subtree for this role package."""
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
        if not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}", ref
        ) or ".." in ref.split("/"):
            raise InstallError("unsafe source ref")
        commit = ref if re.fullmatch(r"[0-9a-fA-F]{40}", ref) else None
        if commit is None:
            url = f"https://api.github.com/repos/{owner}/{name}/commits/{ref}"
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": f"agent-roles/{VERSION}",
                    "Accept": "application/vnd.github+json",
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=30) as response:
                    resolved = json.load(response).get("sha")
            except (
                urllib.error.URLError,
                TimeoutError,
                json.JSONDecodeError,
                AttributeError,
                OSError,
            ) as exc:
                raise InstallError(
                    f"could not resolve skill source ref {ref!r}: {exc}"
                ) from exc
            if not isinstance(resolved, str) or not re.fullmatch(
                r"[0-9a-f]{40}", resolved
            ):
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
    shutil.copytree(
        selected_source, staging / selected, dirs_exist_ok=True, symlinks=False
    )
    return {"source": str(local), "ref": "local", "commit": None}


def resolve_remote_ref(source: str, ref: str) -> tuple[str, str]:
    repository = github_repository(source)
    if (
        not repository
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}", ref)
        or ".." in ref.split("/")
    ):
        raise InstallError("unsafe component source or ref")
    owner, name = repository
    commit = ref if re.fullmatch(r"[0-9a-fA-F]{40}", ref) else None
    if commit is None:
        request = urllib.request.Request(
            f"https://api.github.com/repos/{owner}/{name}/commits/{ref}",
            headers={
                "User-Agent": f"agent-roles/{VERSION}",
                "Accept": "application/vnd.github+json",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                commit = json.load(response).get("sha")
        except (
            urllib.error.URLError,
            TimeoutError,
            json.JSONDecodeError,
            AttributeError,
            OSError,
        ) as exc:
            raise InstallError(f"could not resolve source ref {ref!r}: {exc}") from exc
    if not isinstance(commit, str) or not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise InstallError("source did not return an immutable commit")
    return f"https://codeload.github.com/{owner}/{name}/zip/{commit}", commit


def extract_mcp_snapshot(archive: pathlib.Path, target: pathlib.Path) -> None:
    """Extract a repository-root package without VCS/dependency/build content."""
    with zipfile.ZipFile(archive) as source:
        total = 0
        count = 0
        for member in source.infolist():
            if member.filename.endswith("/") and member.filename.count("/") == 1:
                continue
            parts = pathlib.PurePosixPath(member.filename).parts
            if (
                len(parts) < 2
                or any(part in ("", ".", "..") for part in parts)
                or "\\" in member.filename
            ):
                raise InstallError(f"unsafe archive path: {member.filename}")
            relative = pathlib.PurePosixPath(*parts[1:])
            if any(
                part in (".git", "node_modules", "build", "__pycache__")
                for part in relative.parts
            ):
                continue
            mode = member.external_attr >> 16
            if stat.S_ISLNK(mode) or (stat.S_IFMT(mode) and not stat.S_ISREG(mode)):
                raise InstallError(f"non-regular MCP source: {member.filename}")
            if member.is_dir():
                continue
            count += 1
            total += member.file_size
            if count > MAX_FILES or total > MAX_EXTRACTED:
                raise InstallError("MCP source exceeds extraction limits")
            destination = target.joinpath(*relative.parts)
            if not destination.resolve().is_relative_to(target.resolve()):
                raise InstallError("archive path traversal refused")
            destination.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with source.open(member) as reader, destination.open("wb") as writer:
                shutil.copyfileobj(reader, writer)
            destination.chmod(0o600)
    if (
        not (target / "package.json").is_file()
        or not (target / "scripts/install.mjs").is_file()
    ):
        raise InstallError("MCP snapshot lacks package.json or scripts/install.mjs")


def run_process(command: list[str], cwd: pathlib.Path, env: dict[str, str]) -> None:
    """Run a build without a shell or credentials in arguments."""
    try:
        result = subprocess.run(
            command, cwd=cwd, env=env, capture_output=True, text=True, timeout=180
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise InstallError(f"could not run {command[0]}: {exc}") from exc
    if result.returncode != 0:
        raise InstallError(
            f"{command[0]} failed with exit {result.returncode}: {result.stderr[-4000:]}"
        )


def process_executable(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise InstallError(f"{name} is required for the MCP server")
    return path


def mcp_environment(home: pathlib.Path, isolated: bool | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["HOME"] = str(home)
    if home_argument(home) if isolated is None else isolated:
        # Only an explicitly isolated --home may redirect host configuration.
        env.pop("COPILOT_HOME", None)
        env.pop("CLAUDE_CONFIG_DIR", None)
    env.pop("GITHUB_TOKEN", None)
    env.pop("AGENT_BOARD_DEVELOPER_GITHUB_TOKEN", None)
    return env


def check_component_updates(role: dict, home: pathlib.Path) -> str:
    """Read-only, per-component report. Unknown never means current."""
    paths = role_paths(role, home)
    package_manifest = paths["package"] / "installation.json"
    package_version = (
        read_json(package_manifest).get("version")
        if package_manifest.is_file()
        else role.get("version")
    )
    installed_version = package_version or "unversioned"
    if package_manifest.is_file():
        try:
            check_saved_package(role, home)
        except (InstallError, OSError) as exc:
            lines = [f"role: error: {exc}"]
            if role.get("skill"):
                lines.append("skill: unknown: saved role package integrity failed")
            if role.get("mcp"):
                lines.append("mcp: unknown: saved role package integrity failed")
            lines.append("installer: unknown: saved role package integrity failed")
            return "\n".join(lines)
    provenance = (
        read_json(paths["package"] / "source.json")
        if (paths["package"] / "source.json").is_file()
        else {}
    )
    catalog = provenance.get("catalog", DEFAULT_CATALOG)
    try:
        fresh = resolve_role(role["id"], None, catalog)
        remote_version = fresh.get("version")
        if not remote_version or installed_version == "unversioned":
            role_status = (
                f"unknown: installed {installed_version}; remote package is unversioned"
            )
        elif package_digest(fresh) != package_digest(role):
            role_status = f"update available: installed {installed_version}; source {remote_version} (content differs)"
        else:
            role_status = f"current: {installed_version}"
    except (InstallError, OSError):
        role_status = "unknown: the role source could not be reached"
    lines = ["role: " + role_status]
    if role.get("skill"):
        try:
            lines.append(
                "skill: "
                + check_skill_update(role, home, fresh if "fresh" in locals() else None)
            )
        except (InstallError, OSError) as exc:
            lines.append(f"skill: error: {exc}")
    if role.get("mcp"):
        try:
            manifest = check_mcp(role, home)
            installed = manifest.get("commit")
            if not isinstance(installed, str) or not re.fullmatch(
                r"[0-9a-f]{40}", installed
            ):
                status = "unknown: the installed MCP server did not come from a pinned commit"
            else:
                try:
                    declaration = (
                        fresh["mcp"]
                        if "fresh" in locals() and fresh.get("mcp")
                        else manifest
                    )
                    if declaration.get("path", ".") != manifest.get(
                        "path", "."
                    ) or declaration.get("role", role["id"]) != manifest.get(
                        "mcp_role", role["id"]
                    ):
                        status = "update available: the candidate changes the managed MCP identity"
                    else:
                        _, head = resolve_remote_ref(
                            declaration["source"], declaration["ref"]
                        )
                        status = (
                            f"current: {manifest['version']} at {installed[:12]}"
                            if head == installed
                            else f"update available: {manifest['version']} at {installed[:12]}; source at {head[:12]}"
                        )
                except InstallError:
                    status = "unknown: the MCP source could not be reached"
            lines.append("mcp: " + status)
        except (InstallError, OSError) as exc:
            lines.append(f"mcp: error: {exc}")
    lines.append(check_installer_update(paths, provenance))
    return "\n".join(lines)


def package_payload(role: dict) -> dict[str, str]:
    """Canonical files that define the role, excluding installation metadata."""
    return {
        "role.json": json.dumps(
            {
                key: value
                for key, value in role.items()
                if key not in ("prompt", "plan")
            },
            indent=2,
            sort_keys=True,
        )
        + "\n",
        "prompt.md": role["prompt"],
        **({"plan.md": role["plan"]} if role.get("plan") else {}),
    }


def package_digest(role: dict) -> str:
    files = package_payload(role)
    canonical = "\n".join(
        f"{hashlib.sha256(content.encode()).hexdigest()}  {name}"
        for name, content in sorted(files.items())
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def catalog_provenance(catalog: str) -> dict:
    """Retain the actual catalog and its installer source for later updates."""
    match = re.fullmatch(
        r"https://raw\.githubusercontent\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/([^/]+)/roles/?",
        catalog,
    )
    if not match:
        return {"catalog": catalog}
    owner, name, ref = match.groups()
    return {
        "catalog": catalog.rstrip("/"),
        "installer_source": f"https://raw.githubusercontent.com/{owner}/{name}",
        "installer_ref": ref,
    }


def check_saved_package(role: dict, home: pathlib.Path) -> None:
    path = role_paths(role, home)["package"]
    manifest = read_json(path / "installation.json")
    if manifest.get("digest") != package_digest(role):
        raise InstallError("saved role package differs from its installation manifest")
    for name, content in package_payload(role).items():
        file = path / name
        if not file.is_file() or file.read_text(encoding="utf-8") != content:
            raise InstallError(f"saved role package is missing or modified: {file}")


def check_installer_update(paths: dict[str, pathlib.Path], provenance: dict) -> str:
    """Check the saved private helper and its recorded source independently."""
    helper = paths["bin"]
    if not helper.is_file():
        return "installer: error: the private helper is missing"
    content = helper.read_text(encoding="utf-8")
    match = INSTALLER_VERSION_LINE.search(content)
    installed = match[1] if match else None
    if not installed:
        return "installer: error: the private helper has no version"
    source = provenance.get("installer_source")
    ref = provenance.get("installer_ref", "main")
    if not source:
        return f"installer: unknown: {installed}; source was not recorded"
    try:
        with tempfile.TemporaryDirectory(prefix="agent-installer-check-") as temporary:
            target = pathlib.Path(temporary) / "install.py"
            download(f"{source}/{ref}/install.py", target)
            candidate = target.read_text(encoding="utf-8")
        version = INSTALLER_VERSION_LINE.search(candidate)
        if not version:
            return f"installer: unknown: {installed}; source version could not be read"
        if content == candidate:
            return f"installer: current: {installed}"
        return (
            f"installer: update available: installed {installed}; source {version[1]}"
        )
    except (InstallError, OSError):
        return f"installer: unknown: {installed}; source could not be reached"


def fetch_mcp_snapshot(
    role: dict, source: str | None, ref: str | None, staging: pathlib.Path
) -> dict:
    declaration = role["mcp"]
    source = source or declaration["source"]
    ref = ref or declaration["ref"]
    if github_repository(source):
        archive_url, commit = resolve_remote_ref(source, ref)
        with tempfile.TemporaryDirectory(prefix="agent-mcp-source-") as temporary:
            archive = pathlib.Path(temporary) / "source.zip"
            download(archive_url, archive)
            extract_mcp_snapshot(archive, staging)
        provenance = {"source": source, "ref": ref, "commit": commit}
    else:
        root = pathlib.Path(source).expanduser().resolve()
        if not (root / "package.json").is_file():
            raise InstallError("local MCP source has no package.json")
        ignored = {".git", "node_modules", "build", ".venv", "__pycache__"}
        for directory, folders, files in os.walk(root, followlinks=False):
            folders[:] = [name for name in folders if name not in ignored]
            for name in folders + files:
                if (pathlib.Path(directory) / name).is_symlink():
                    raise InstallError("local MCP source must not contain symlinks")
        shutil.copytree(root, staging, ignore=shutil.ignore_patterns(*ignored))
        provenance = {"source": str(root), "ref": "local", "commit": None}
    package = read_json(staging / "package.json")
    if package.get("name") != "@ground-creative/agent-board-mcp" or not isinstance(
        package.get("version"), str
    ):
        raise InstallError("MCP snapshot is not the agent-board package")
    return {**provenance, "version": package["version"]}


def check_mcp(role: dict, home: pathlib.Path) -> dict:
    paths = role_paths(role, home)
    manifest = read_json(paths["mcp_manifest"])
    entry = paths["mcp"] / "build" / "index.js"
    if manifest.get("role") != role["id"] or manifest.get("entry") != str(entry):
        raise InstallError("MCP manifest role or entry is invalid")
    if not entry.is_file():
        raise InstallError("managed MCP entry is missing")
    if runtime_files(paths["mcp"]) != manifest.get("files"):
        raise InstallError("managed MCP runtime differs from its manifest")
    check_mcp_launcher(role, home)
    return manifest


def mcp_smoke_test(role: dict, harness: str, home: pathlib.Path) -> None:
    """Start the registered MCP and require a protocol response and tool list."""
    paths = role_paths(role, home)
    if not paths["mcp_credential"].is_file():
        raise InstallError("MCP credential is pending; startup was not verified")
    config_home = home / ".copilot" if harness == "copilot" else home / ".claude"
    config = config_home / "mcp-config.json"
    if harness == "claude":
        # Claude registration is inspected by its adapter; process environment is
        # reconstructed from the manifest for the isolated protocol check.
        entry = {
            "command": str(paths["mcp_launcher"]),
            "args": [process_executable("node"), str(paths["mcp"] / "build/index.js")],
            "env": {"AGENT_BOARD_ROLE": role["mcp"]["role"]},
        }
    else:
        entry = read_json(config).get("mcpServers", {}).get(role["mcp"]["server"])
        if not isinstance(entry, dict):
            raise InstallError(f"MCP registration is missing: {config}")
    script = r"""const { spawn } = require("node:child_process");
const entry = JSON.parse(process.argv[1]);
const env = { PATH: process.env.PATH, HOME: process.env.HOME, ...entry.env };
const child = spawn(entry.command, entry.args, { env, stdio: ["pipe", "pipe", "pipe"] });
let stderr = "";
child.stderr.on("data", chunk => { stderr += chunk.toString(); });
child.on("error", error => { console.error(error.message); process.exit(1); });
const timer = setTimeout(() => { console.error("MCP startup timed out"); child.kill(); process.exit(1); }, 15000);
function send(message) { child.stdin.write(JSON.stringify(message) + "\n"); }
let buffer = "";
child.stdout.on("data", chunk => {
  buffer += chunk.toString();
  const lines = buffer.split("\n"); buffer = lines.pop();
  for (const line of lines) {
    if (!line.trim()) continue;
    let message;
    try { message = JSON.parse(line); } catch { continue; }
    if (message.id === 1 && message.result) {
      send({ jsonrpc: "2.0", method: "notifications/initialized" });
      send({ jsonrpc: "2.0", id: 2, method: "tools/list", params: {} });
    }
    if (message.id === 2 && Array.isArray(message.result?.tools)) {
      console.log(`MCP startup verified: ${message.result.tools.length} tools`);
      clearTimeout(timer); child.kill(); process.exit(0);
    }
  }
});
child.on("close", code => {
  clearTimeout(timer);
  console.error(stderr.replace(/(?:gh[pousr]_[A-Za-z0-9]+|github_pat_[A-Za-z0-9_]+)/g, "[redacted]"));
  process.exit(code || 1);
});
send({ jsonrpc: "2.0", id: 1, method: "initialize", params: {
  protocolVersion: "2025-06-18", capabilities: {},
  clientInfo: { name: "agent-roles-installer-check", version: "1" }
} });"""
    env = dict(os.environ)
    env["HOME"] = str(home)
    if harness == "claude":
        env["CLAUDE_CONFIG_DIR"] = str(home / ".claude")
    result = subprocess.run(
        [process_executable("node"), "-e", script, json.dumps(entry)],
        env=env,
        capture_output=True,
        text=True,
        timeout=25,
    )
    if result.returncode != 0:
        error = re.sub(
            r"(?:gh[pousr]_[A-Za-z0-9]+|github_pat_[A-Za-z0-9_]+)",
            "[redacted]",
            result.stderr.strip(),
        )
        raise InstallError(
            f"MCP startup verification failed: {error or 'unknown process failure'}"
        )
    print(result.stdout.strip())


def claude_executable() -> str:
    path = shutil.which("claude")
    if not path:
        raise InstallError(
            "claude CLI not found; the Claude harness requires the 'claude' CLI on PATH"
        )
    return path


def mcp_adapter(
    role: dict,
    harness: str,
    home: pathlib.Path,
    operation: str,
    entry: pathlib.Path | None = None,
) -> None:
    if harness == "claude":
        claude_executable()
    paths = role_paths(role, home)
    manifest = read_json(paths["mcp_manifest"])
    command = [
        process_executable("node"),
        str(paths["mcp"] / "scripts" / "install.mjs"),
        "--role",
        role["mcp"]["role"],
        "--harness",
        harness,
        "--entry",
        str(entry) if entry is not None else manifest["entry"],
        "--launcher",
        str(paths["mcp_launcher"]),
        f"--{operation}",
    ]
    run_process(command, paths["mcp"], mcp_environment(home))


def mcp_adapter_at(
    paths: dict[str, pathlib.Path],
    role: dict,
    harness: str,
    home: pathlib.Path,
    operation: str,
    entry: pathlib.Path,
    staging: pathlib.Path | None = None,
) -> None:
    root = staging or paths["mcp"]
    command = [
        process_executable("node"),
        str(root / "scripts" / "install.mjs"),
        "--role",
        role["mcp"]["role"],
        "--harness",
        harness,
        "--entry",
        str(entry),
        "--launcher",
        str(paths["mcp_launcher"]),
        f"--{operation}",
    ]
    if operation == "install":
        command.append("--allow-pending")
    run_process(command, root, mcp_environment(home))


def install_mcp(
    role: dict,
    harness: str,
    source: str | None,
    ref: str | None,
    home: pathlib.Path,
    reset: bool,
) -> None:
    paths = role_paths(role, home)
    exists = paths["mcp_manifest"].exists()
    if exists:
        check_mcp(role, home)
        if not reset:
            raise InstallError(
                "MCP is already installed; choose --reset for an explicit update"
            )
    previous_manifest = (
        read_json(paths["mcp_manifest"]) if paths["mcp_manifest"].is_file() else None
    )
    if previous_manifest and previous_manifest.get("ref") == "local" and source is None:
        source = previous_manifest.get("source")
    paths["mcp"].parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(
        prefix=".mcp-staging-", dir=paths["mcp"].parent
    ) as temporary:
        staging = pathlib.Path(temporary) / "package"
        provenance = fetch_mcp_snapshot(role, source, ref, staging)
        env = mcp_environment(home)
        npm = process_executable("npm.cmd" if os.name == "nt" else "npm")
        node = process_executable("node")
        version = subprocess.run(
            [node, "--version"], capture_output=True, text=True, timeout=10
        )
        match = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", version.stdout.strip())
        if (
            version.returncode != 0
            or not match
            or (int(match[1]), int(match[2])) < (22, 12)
        ):
            raise InstallError("MCP requires Node 22.12 or newer")
        run_process([npm, "ci", "--legacy-peer-deps"], staging, env)
        run_process([npm, "run", "build"], staging, env)
        if not (staging / "build" / "index.js").is_file():
            raise InstallError("MCP build did not produce build/index.js")
        files = runtime_files(staging)
        manifest = {
            "format": 1,
            "role": role["id"],
            "mcp_role": role["mcp"]["role"],
            "path": role["mcp"].get("path", "."),
            **provenance,
            "files": files,
        }
        manifest["entry"] = str(paths["mcp"] / "build" / "index.js")
        previous = paths["mcp"].with_name(paths["mcp"].name + ".previous")
        if previous.exists():
            raise InstallError("MCP rollback destination is occupied")
        credential_backup = (
            paths["mcp_credential"].read_bytes()
            if paths["mcp_credential"].is_file()
            else None
        )
        launcher_backup = (
            paths["mcp_launcher"].read_bytes()
            if paths["mcp_launcher"].is_file()
            else None
        )
        manifest_backup = (
            paths["mcp_manifest"].read_bytes()
            if paths["mcp_manifest"].is_file()
            else None
        )
        # The configured entry path is stable across updates. Validate it before
        # activation; a fresh install permits the staged path until it is renamed.
        # Use install (not check) so a missing registration is repaired rather
        # than treated as an error.
        try:
            ensure_mcp_credentials(role, home)
            mcp_adapter_at(
                paths,
                role,
                harness,
                home,
                "install",
                paths["mcp"] / "build" / "index.js",
                staging,
            )
            if paths["mcp"].exists():
                paths["mcp"].replace(previous)
            staging.replace(paths["mcp"])
            secure_file(
                paths["mcp_manifest"],
                json.dumps(manifest, indent=2, sort_keys=True) + "\n",
            )
            check_mcp(role, home)
        except BaseException:
            if paths["mcp"].exists():
                shutil.rmtree(paths["mcp"])
            if previous.exists():
                previous.replace(paths["mcp"])
            restore_files(
                {
                    paths["mcp_manifest"]: manifest_backup,
                    paths["mcp_credential"]: credential_backup,
                    paths["mcp_launcher"]: launcher_backup,
                }
            )
            raise
        if previous.exists():
            shutil.rmtree(previous)


def target_installer_source() -> pathlib.Path:
    return pathlib.Path(__file__)


def validated_installer(path: pathlib.Path) -> str:
    content = path.read_text(encoding="utf-8")
    if (
        "def role_command(" not in content
        or "def main(" not in content
        or not INSTALLER_VERSION_LINE.search(content)
    ):
        raise InstallError("downloaded source is not a valid role installer")
    try:
        compile(content, str(path), "exec")
    except SyntaxError as exc:
        raise InstallError(
            f"downloaded installer is not valid Python: {exc.msg}"
        ) from exc
    return content


def install_private_skill(
    role: dict,
    source: str | None = None,
    ref: str | None = None,
    home: pathlib.Path | None = None,
    reset: bool = False,
) -> pathlib.Path:
    paths = role_paths(role, home)
    selected = pathlib.PurePosixPath(role["skill"]["path"]).name
    ensure_replaceable(paths, role, reset, home)
    paths["skill"].parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    paths["manifest"].parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(
        prefix=".skill-staging-", dir=paths["skill"].parent
    ) as temporary:
        staging_root = pathlib.Path(temporary)
        provenance = fetch_selected_skill(role, source, ref, staging_root)
        staging_skill = staging_root / selected
        capability_name = parse_frontmatter(staging_skill).get("name", "")
        validated = validate_skill(staging_skill, capability_name)
        staging_helper = staging_root / "role_install.py"
        content = validated_installer(target_installer_source())
        secure_file(staging_helper, content)
        manifest = {
            "format": 2,
            "installer_version": VERSION,
            "role": role["id"],
            "skill": role["skill"]["path"],
            **provenance,
            **validated,
        }
        previous = paths["skill"].with_name(paths["skill"].name + ".previous")
        if previous.exists() or previous.is_symlink():
            raise InstallError(f"rollback destination is occupied: {previous}")
        helper_backup = paths["bin"].read_bytes() if paths["bin"].is_file() else None
        manifest_backup = (
            paths["manifest"].read_bytes() if paths["manifest"].is_file() else None
        )
        try:
            if paths["skill"].exists() or paths["skill"].is_symlink():
                paths["skill"].replace(previous)
            staging_skill.replace(paths["skill"])
            secure_file(paths["bin"], staging_helper.read_text(encoding="utf-8"))
            secure_file(
                paths["manifest"], json.dumps(manifest, indent=2, sort_keys=True) + "\n"
            )
            check_private_skill(role, home)
        except BaseException:
            if paths["skill"].exists() and previous.exists():
                shutil.rmtree(paths["skill"])
            if previous.exists():
                previous.replace(paths["skill"])
            restore_files(
                {paths["bin"]: helper_backup, paths["manifest"]: manifest_backup}
            )
            raise
        if previous.exists():
            shutil.rmtree(previous)
    return paths["skill"]


def uninstall_private_skill(
    role: dict, home: pathlib.Path | None = None, force: bool = False
) -> None:
    paths = role_paths(role, home)
    if not paths["manifest"].exists() and not paths["skill"].exists():
        return
    if not force:
        check_private_skill(role, home)
    shutil.rmtree(paths["skill"])
    paths["manifest"].unlink()


def remove_legacy_mcp_registration(
    home: pathlib.Path, role_id: str, force: bool
) -> bool:
    """Remove this role's old editor-managed entry, never its DevOps sibling.

    The pre-native installer wrote `servers` in the VS Code user profile. That
    file is independent of native Copilot's `mcpServers` configuration.
    """
    configured = os.environ.get("XDG_CONFIG_HOME")
    config_root = (
        pathlib.Path(configured).expanduser()
        if configured and not home_argument(home)
        else home / ".config"
    )
    path = config_root / "Code" / "User" / "mcp.json"
    if not path.is_file():
        return False
    config = read_json(path)
    servers = config.get("servers", {})
    if not isinstance(servers, dict):
        raise InstallError(
            f"legacy MCP configuration has an invalid servers object: {path}"
        )
    name = f"agent-board-{role_id}"
    entry = servers.get(name)
    if entry is None:
        return False
    recognized = (
        isinstance(entry, dict)
        and entry.get("type") == "stdio"
        and entry.get("env", {}).get("AGENT_BOARD_ROLE") == role_id
        and isinstance(entry.get("command"), str)
        and re.search(r"(?:^|[/\\])node(?:\.exe)?$", entry["command"])
        and isinstance(entry.get("args"), list)
        and len(entry["args"]) == 1
        and isinstance(entry["args"][0], str)
        and re.search(r"(?:^|[/\\])build[/\\]index\.js$", entry["args"][0])
    )
    if not recognized and not force:
        raise InstallError(
            f"unrecognized legacy {name} entry retained; use --force-uninstall to remove it"
        )
    del servers[name]
    secure_file(path, json.dumps(config, indent=2) + "\n")
    return True


def render_body(role: dict, planning: bool, home: pathlib.Path | None) -> str:
    """Fill the package's own text with the paths only the installer knows."""
    paths = role_paths(role, home)
    values = {"ROLE_ID": role["id"]}
    if role.get("skill"):
        values["SKILL_DIR"] = str(paths["skill"])
        values["HELPER"] = str(paths["bin"])
    text = role["prompt"]
    if planning and role.get("plan"):
        text = text.rstrip() + "\n\n" + role["plan"].strip() + "\n"

    def substitute(match: re.Match[str]) -> str:
        key = match.group(1)
        if key not in values:
            reason = (
                "; it exists only for a role that declares a skill"
                if key in ("SKILL_DIR", "HELPER")
                else ""
            )
            raise InstallError(
                f"{role['id']}: placeholder {{{{{key}}}}} is not available{reason}"
            )
        return values[key]

    return PLACEHOLDER.sub(substitute, text)


def frontmatter_value(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def render_copilot(role: dict, planning: bool, home: pathlib.Path | None) -> str:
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
    return "\n".join(header) + "\n\n" + render_body(role, planning, home)


def render_claude(role: dict, home: pathlib.Path | None) -> str:
    header = [
        "---",
        f"name: {role['id']}",
        f"description: {frontmatter_value(role['description'])}",
        f"tools: {', '.join(role['harnesses']['claude']['tools'])}",
        "permissionMode: default",
    ]
    if role.get("mcp"):
        header.extend(["mcpServers:", f"  - {role['mcp']['server']}"])
    header.append("---")
    # The same role enters Claude Code's plan mode, so it carries plan.md too.
    return "\n".join(header) + "\n\n" + render_body(role, True, home)


def expected_agents(
    role: dict, harness: str, home: pathlib.Path
) -> dict[pathlib.Path, str]:
    if harness == "copilot":
        target = home / ".copilot" / "agents"
        outputs = {
            target / f"{role['name']}.agent.md": render_copilot(role, False, home)
        }
        if role["harnesses"]["copilot"].get("planning") == "separate-view":
            outputs[target / f"{role['plan_name']}.agent.md"] = render_copilot(
                role, True, home
            )
        return outputs
    return {home / ".claude" / "agents" / f"{role['id']}.md": render_claude(role, home)}


def agent_manifest_path(role: dict, harness: str, home: pathlib.Path) -> pathlib.Path:
    return role_paths(role, home)["agent_manifest"].with_name(
        f"{role['id']}-{harness}-agent.json"
    )


def managed_agents(
    role: dict, harness: str, home: pathlib.Path
) -> dict[pathlib.Path, str]:
    manifest_path = agent_manifest_path(role, harness, home)
    if not manifest_path.exists():
        return {}
    manifest = read_json(manifest_path)
    if (
        manifest.get("role") != role["id"]
        or manifest.get("harness") != harness
        or not isinstance(manifest.get("files"), dict)
    ):
        raise InstallError("agent manifest role/harness/files mismatch")
    allowed = set(expected_agents(role, harness, home))
    result = {}
    for name, digest in manifest["files"].items():
        if (
            not isinstance(name, str)
            or not isinstance(digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
        ):
            raise InstallError("agent manifest contains an invalid path or digest")
        path = pathlib.Path(name)
        if not path.is_absolute() or path not in allowed:
            raise InstallError(
                f"agent manifest path is outside the owned layout: {path}"
            )
        result[path] = digest
    return result


def install_agents(role: dict, harness: str, home: pathlib.Path, reset: bool) -> None:
    paths = role_paths(role, home)
    previous = managed_agents(role, harness, home)
    expected = expected_agents(role, harness, home)
    manifest_path = agent_manifest_path(role, harness, home)
    if previous and set(previous) != set(expected):
        raise InstallError(
            f"installed {role['id']}/{harness} agent layout differs; use --uninstall before switching layouts"
        )
    for path, digest in previous.items():
        if path.is_symlink() or not path.is_file() or file_digest(path) != digest:
            raise InstallError(
                f"locally modified agent will not be overwritten: {path}"
            )
    for path in expected:
        if path.exists() and path not in previous and not reset:
            raise InstallError(f"unmanaged agent file will not be overwritten: {path}")
    backups = {
        path: path.read_bytes() if path.is_file() and not path.is_symlink() else None
        for path in expected
    }
    backups[manifest_path] = (
        manifest_path.read_bytes()
        if manifest_path.is_file() and not manifest_path.is_symlink()
        else None
    )
    rendered_digests = {
        str(path): hashlib.sha256(content.encode("utf-8")).hexdigest()
        for path, content in expected.items()
    }
    manifest = {
        "format": 1,
        "installer_version": VERSION,
        "role": role["id"],
        "harness": harness,
        "files": rendered_digests,
    }
    try:
        for path, content in expected.items():
            secure_file(path, content)
        secure_file(
            manifest_path, json.dumps(manifest, indent=2, sort_keys=True) + "\n"
        )
    except BaseException:
        restore_files(backups)
        raise


def check_agents(role: dict, harness: str, home: pathlib.Path) -> None:
    paths = role_paths(role, home)
    previous = managed_agents(role, harness, home)
    expected = expected_agents(role, harness, home)
    if set(previous) != set(expected):
        raise InstallError(f"missing agent installation manifest for {role}/{harness}")
    for path, content in expected.items():
        if not path.is_file() or path.read_text(encoding="utf-8") != content:
            raise InstallError(
                f"agent is missing or differs from the installation: {path}"
            )


def uninstall_agents(
    role: dict, harness: str, home: pathlib.Path, force: bool = False
) -> None:
    owned = managed_agents(role, harness, home)
    for path, digest in owned.items():
        if not force and (
            path.is_symlink() or not path.is_file() or file_digest(path) != digest
        ):
            raise InstallError(
                f"modified or missing managed agent retained: {path} (use --force-uninstall to remove it)"
            )
    for path in owned:
        # --force-uninstall must also clear a manifest entry whose file is
        # already gone instead of failing on a missing file.
        path.unlink(missing_ok=True)
    agent_manifest_path(role, harness, home).unlink(missing_ok=True)


def check_discovery(home: pathlib.Path, selected: str) -> None:
    for parent in (
        home / ".agents" / "skills",
        home / ".copilot" / "skills",
        home / ".claude" / "skills",
    ):
        path = parent / selected
        if path.exists() or path.is_symlink():
            raise InstallError(f"private skill leaked into a discovery path: {path}")


def export_board(url: str) -> dict:
    """Read a GitHub Projects board's fields into a template. Never writes to it."""
    match = re.fullmatch(
        r"https://github\.com/(?:orgs/([A-Za-z0-9_.-]+)|users/([A-Za-z0-9_.-]+))/projects/([0-9]+)/?",
        url.strip(),
    )
    if not match:
        raise InstallError(
            "board URL must look like https://github.com/orgs/<org>/projects/<number> or https://github.com/users/<user>/projects/<number>"
        )
    org, user, number = match.group(1), match.group(2), match.group(3)
    owner = f'organization(login: "{org}")' if org else f'user(login: "{user}")'
    query = (
        "query { "
        + owner
        + " { projectV2(number: "
        + number
        + ") { title shortDescription url closed fields(first: 50) { nodes { __typename ... on ProjectV2FieldCommon { name } ... on ProjectV2SingleSelectField { name options { name color description } } } } views(first: 30) { nodes { name layout filter } } } } }"
    )
    try:
        result = subprocess.run(
            ["gh", "api", "graphql", "-f", "query=" + query, "--jq", ".data"],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except OSError as exc:
        raise InstallError(
            f"the GitHub CLI (gh) is needed to read a board and could not be run: {exc}"
        ) from exc
    if result.returncode != 0:
        raise InstallError(
            f"could not read the board at {url}: {result.stderr.strip()}"
        )
    try:
        board = json.loads(result.stdout)[list(json.loads(result.stdout).keys())[0]][
            "projectV2"
        ]
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        raise InstallError(
            f"the board at {url} returned an unexpected answer: {exc}"
        ) from exc
    if not isinstance(board, dict):
        raise InstallError(
            f"no board found at {url}, or the logged-in account cannot see it"
        )
    description = board.get("shortDescription")
    template: dict[str, object] = {
        "schema": 1,
        "kind": "board-template",
        "source": {"url": board.get("url"), "title": board.get("title")},
        "description": description if isinstance(description, str) else None,
        "fields": [],
        "views": [],
    }
    # A new board already has the built-in fields (Title, Assignees, Labels, ...).
    # Only the single-select fields added for this workflow are recorded, because
    # those are what a new board lacks.
    for field in board.get("fields", {}).get("nodes", []):
        if not isinstance(field, dict) or not isinstance(field.get("options"), list):
            continue
        options = []
        for index, option in enumerate(field["options"]):
            if not isinstance(option, dict):
                continue
            kept = {
                key: option[key]
                for key in ("name", "color", "description")
                if option.get(key)
            }
            if field.get("name") == "Project" and kept.get("name") not in (
                "New Project",
                "Miscellaneous",
            ):
                # The other "Project" options name the team's clients. The template
                # keeps a numbered slot for each, and the real names stay on the board.
                kept = {
                    "name": PROJECT_OPTION_PLACEHOLDER.format(index + 1),
                    "color": kept["color"],
                }
            options.append(kept)
        template["fields"].append({"name": field.get("name"), "options": options})
    for view in board.get("views", {}).get("nodes", []):
        if not isinstance(view, dict):
            continue
        entry = {"name": view.get("name"), "layout": view.get("layout")}
        # A view's filter is plain text, such as "-status:Production -status:Done".
        # A filter may name the account that created the board; that name becomes
        # a slot, so the template does not carry one team's account.
        if view.get("filter"):
            entry["filter"] = re.sub(
                r"assignee:([A-Za-z0-9-]+)",
                r"assignee:" + ASSIGNEE_PLACEHOLDER,
                view["filter"],
            )
        template["views"].append(entry)
    return template


def write_board_template(url: str, output: str | None) -> dict:
    template = export_board(url)
    text = json.dumps(template, indent=2, ensure_ascii=False) + "\n"
    if output and output != "-":
        target = pathlib.Path(output).expanduser().resolve()
        if target.exists():
            raise InstallError(f"refusing to overwrite an existing file: {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("x", encoding="utf-8") as handle:
            handle.write(text)
    else:
        sys.stdout.write(text)
    return template


def build_role_parser() -> argparse.ArgumentParser:
    """Parse the flags for installing, checking, updating or removing one role."""
    parser = argparse.ArgumentParser(
        prog="install.py role", description="Install, check, update or remove one role."
    )
    parser.add_argument(
        "--role", help="one catalog role ID; no bundle or other role is implied"
    )
    parser.add_argument(
        "--package",
        help="one role package directory or URL containing role.json and prompt.md",
    )
    parser.add_argument("--catalog", default=DEFAULT_CATALOG, help=argparse.SUPPRESS)
    parser.add_argument(
        "--harness",
        choices=("copilot", "claude"),
        help="agent host; optional with --skill-only",
    )
    parser.add_argument(
        "--ref", help="optional skill source branch, tag or commit override"
    )
    parser.add_argument("--source", help=argparse.SUPPRESS)
    parser.add_argument(
        "--mcp-source", help="optional MCP source repository or local checkout override"
    )
    parser.add_argument(
        "--mcp-ref", help="optional MCP source branch, tag or commit override"
    )
    parser.add_argument("--home", type=pathlib.Path, help=argparse.SUPPRESS)
    parser.add_argument(
        "--credentials",
        action="store_true",
        help="user only: show the hidden token prompt; never run through an agent",
    )
    parser.add_argument(
        "--skill-only",
        action="store_true",
        help="recover/update only the selected role's skill",
    )
    parser.add_argument(
        "--mcp-only",
        action="store_true",
        help="recover/update only the selected role's MCP server",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="verify selected installation; change nothing",
    )
    parser.add_argument(
        "--update-check",
        action="store_true",
        help="report component updates; changes nothing and installs nothing",
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="apply the operator-approved update of this installed role and its components",
    )
    parser.add_argument(
        "--uninstall",
        action="store_true",
        help="remove only unchanged files owned by this role/harness",
    )
    parser.add_argument(
        "--force-uninstall",
        action="store_true",
        help="with --uninstall, remove manifest-owned files even if locally modified",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="explicitly permit replacing an existing installation",
    )
    return parser


def board_command(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="install.py board",
        description="Read a GitHub Projects board into a JSON template. Writes nothing to the board.",
    )
    parser.add_argument(
        "--url",
        required=True,
        help="board URL, like https://github.com/orgs/<org>/projects/<number>",
    )
    parser.add_argument(
        "--out", default="-", help="file to write; default prints to stdout"
    )
    args = parser.parse_args(argv)
    try:
        write_board_template(args.url, args.out)
        if args.out != "-":
            print(
                f"board template written to {pathlib.Path(args.out).expanduser().resolve()}"
            )
        return 0
    except InstallError as exc:
        print(f"install.py: {exc}", file=sys.stderr)
        return 1


def snapshot_component(path: pathlib.Path, backup: pathlib.Path) -> None:
    if backup.exists() or backup.is_symlink():
        raise InstallError(f"update backup destination is occupied: {backup}")
    if path.is_symlink():
        raise InstallError(f"cannot update a symlinked component: {path}")
    if path.exists():
        if path.is_dir():
            shutil.copytree(path, backup, symlinks=True)
        else:
            backup.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.copy2(path, backup)


def restore_component(path: pathlib.Path, backup: pathlib.Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    elif path.exists() or path.is_symlink():
        path.unlink()
    if backup.exists():
        backup.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if backup.is_dir():
            backup.replace(path)
        else:
            backup.replace(path)


def update_installer(role: dict, home: pathlib.Path, provenance: dict) -> None:
    """Acquire the selected catalog installer, not the currently running helper."""
    if not provenance.get("installer_source"):
        current = read_json(role_paths(role, home)["package"] / "source.json")
        provenance = {**current, **provenance}
    source = provenance.get("installer_source")
    ref = provenance.get("installer_ref", "main")
    if not source:
        raise InstallError(
            "the installed role's installer source was not recorded; use the repository installer once"
        )
    paths = role_paths(role, home)
    with tempfile.TemporaryDirectory(prefix="agent-installer-update-") as temporary:
        target = pathlib.Path(temporary) / "install.py"
        download(f"{source}/{ref}/install.py", target)
        content = validated_installer(target)
        secure_file(paths["bin"], content)


def update_role(role: dict, harness: str, catalog: str, home: pathlib.Path) -> None:
    """Update all installed components as one operator-approved operation."""
    if harness not in role["harnesses"]:
        raise InstallError(f"role {role['id']} does not support harness {harness}")
    check_saved_package(role, home)
    check_agents(role, harness, home)
    if role.get("skill"):
        check_private_skill(role, home)
    if role.get("mcp"):
        check_mcp(role, home)
        mcp_adapter(role, harness, home, "check")
    provenance_path = role_paths(role, home)["package"] / "source.json"
    saved_provenance = read_json(provenance_path) if provenance_path.is_file() else {}
    catalog = saved_provenance.get("catalog", catalog)
    candidate = resolve_role(role["id"], None, catalog)
    if candidate["id"] != role["id"]:
        raise InstallError("update source returned a different role")
    if (candidate.get("skill") or {}).get("path") != (role.get("skill") or {}).get(
        "path"
    ):
        raise InstallError(
            "update changes the managed skill path; install it explicitly instead"
        )
    if (candidate.get("mcp") or {}).get("role") != (role.get("mcp") or {}).get("role"):
        raise InstallError(
            "update changes the MCP role identity; install it explicitly instead"
        )
    if (candidate.get("mcp") or {}).get("path") != (role.get("mcp") or {}).get("path"):
        raise InstallError(
            "update changes the MCP package path; install it explicitly instead"
        )
    paths = role_paths(role, home)
    installed_harnesses = [
        name for name in role["harnesses"] if managed_agents(role, name, home)
    ]
    for name in installed_harnesses:
        if name not in candidate["harnesses"]:
            raise InstallError(
                f"update would leave unsupported {name} agent files; remove that harness first"
            )
        check_agents(role, name, home)
        if role.get("mcp"):
            mcp_adapter(role, name, home, "check")
    components = [paths["package"], paths["bin"]]
    if role.get("skill"):
        components.extend([paths["skill"], paths["manifest"]])
    if role.get("mcp"):
        components.extend(
            [
                paths["mcp"],
                paths["mcp_manifest"],
                paths["mcp_launcher"],
                paths["mcp_credential"],
            ]
        )
    for other in candidate["harnesses"]:
        if managed_agents(role, other, home):
            components.extend(expected_agents(role, other, home).keys())
            components.append(agent_manifest_path(role, other, home))
    provenance = catalog_provenance(catalog)
    with tempfile.TemporaryDirectory(
        prefix=".role-update-", dir=private_root(home)
    ) as temporary:
        root = pathlib.Path(temporary)
        backups = {
            path: root / "backups" / str(index) for index, path in enumerate(components)
        }
        for path, backup in backups.items():
            snapshot_component(path, backup)
        try:
            if role.get("skill"):
                install_private_skill(candidate, None, None, home, False)
            if role.get("mcp"):
                manifest = read_json(paths["mcp_manifest"])
                _, candidate_commit = resolve_remote_ref(
                    candidate["mcp"]["source"], candidate["mcp"]["ref"]
                )
                if manifest.get("commit") != candidate_commit:
                    install_mcp(candidate, harness, None, None, home, True)
            payload = package_payload(candidate)
            for name in ("role.json", "prompt.md", "plan.md"):
                file = paths["package"] / name
                if name in payload:
                    secure_file(file, payload[name])
                else:
                    file.unlink(missing_ok=True)
            secure_file(
                paths["package"] / "installation.json",
                json.dumps(
                    {
                        "version": candidate.get("version"),
                        "digest": package_digest(candidate),
                    },
                    indent=2,
                    sort_keys=True,
                )
                + "\n",
            )
            secure_file(
                paths["package"] / "source.json",
                json.dumps(provenance, indent=2, sort_keys=True) + "\n",
            )
            for other in candidate["harnesses"]:
                if managed_agents(role, other, home):
                    install_agents(candidate, other, home, False)
            update_installer(role, home, provenance)
            check_saved_package(candidate, home)
            for other in installed_harnesses:
                check_agents(candidate, other, home)
                if role.get("mcp"):
                    mcp_adapter(candidate, other, home, "check")
            if role.get("skill"):
                check_private_skill(candidate, home)
            if role.get("mcp"):
                check_mcp(candidate, home)
        except BaseException:
            for path, backup in backups.items():
                restore_component(path, backup)
            raise
    print(f"updated role={role['id']} harness={harness}")


def role_command(argv: list[str]) -> int:
    """Install, check, update or remove one role. Also the installed recovery helper."""
    parser = build_role_parser()
    args = parser.parse_args(argv)
    if args.uninstall and args.check:
        parser.error("--uninstall cannot be combined with --check")
    if args.credentials and any(
        (
            args.check,
            args.reset,
            args.uninstall,
            args.force_uninstall,
            args.update,
            args.update_check,
            args.skill_only,
            args.mcp_only,
            args.harness,
        )
    ):
        parser.error("--credentials changes only the private credential; use it alone")
    if args.force_uninstall and not args.uninstall:
        parser.error("--force-uninstall requires --uninstall")
    if args.check and args.reset:
        parser.error("--check cannot be combined with --reset")
    if args.update and (
        args.check
        or args.reset
        or args.uninstall
        or args.update_check
        or args.skill_only
        or args.mcp_only
    ):
        parser.error(
            "--update cannot be combined with check/reset/uninstall/update-check/component recovery"
        )
    if args.update and not args.harness:
        parser.error("--update requires --harness")
    for other in ("check", "uninstall", "reset"):
        if args.update_check and getattr(args, other):
            parser.error(
                f"--update-check cannot be combined with --{other.replace('_', '-')}"
            )
    if args.skill_only and args.mcp_only:
        parser.error("--skill-only and --mcp-only cannot be combined")
    if args.mcp_only and not args.harness:
        parser.error("--mcp-only requires --harness")
    if (
        not args.skill_only
        and not args.mcp_only
        and not args.update_check
        and not args.credentials
        and not args.check
        and not args.uninstall
        and not args.harness
    ):
        parser.error(
            "--harness is required unless checking, uninstalling, or recovering a saved role"
        )
    home = (args.home or pathlib.Path.home()).expanduser().resolve()
    try:
        if args.package and args.role:
            raise InstallError("choose either --role or --package, not both")
        helper_match = re.fullmatch(
            r"([a-z0-9]+(?:-[a-z0-9]+)*)-install(?:\.py)?", pathlib.Path(__file__).name
        )
        saved = private_root(home) / "packages" / args.role if args.role else None
        if (
            not args.role
            and (
                args.skill_only
                or args.mcp_only
                or args.update_check
                or args.update
                or args.credentials
                or args.check
                or args.uninstall
            )
            and helper_match
        ):
            args.role = helper_match.group(1)
            saved = private_root(home) / "packages" / args.role
        elif not args.role and args.credentials:
            package_root = private_root(home) / "packages"
            packages = (
                sorted(
                    path
                    for path in package_root.iterdir()
                    if path.is_dir() and (path / "role.json").is_file()
                )
                if package_root.is_dir()
                else []
            )
            if len(packages) == 1:
                args.role = packages[0].name
                saved = packages[0]
            else:
                credential_packages = []
                for package in packages:
                    try:
                        if load_role_package(str(package)).get("mcp"):
                            credential_packages.append(package)
                    except InstallError:
                        continue
                if len(credential_packages) == 1:
                    args.role = credential_packages[0].name
                    saved = credential_packages[0]
                else:
                    print("specify --role <id> with --credentials", file=sys.stderr)
                    return 1
        recovery = (
            args.skill_only
            or args.mcp_only
            or args.update_check
            or args.uninstall
            or args.update
            or args.credentials
            or args.check
        )
        if args.update and saved and saved.is_dir():
            role = load_role_package(str(saved))
        elif recovery and not args.package and (saved is None or not saved.is_dir()):
            # The saved package is the record of what was installed. Without it
            # this role is not installed, so do not reach for the catalog.
            print(f"not installed: role={args.role or 'unknown'}")
            return 0 if args.check or args.update_check else 1
        else:
            role = resolve_role(
                args.role, args.package, args.catalog, saved if recovery else None
            )
        if args.uninstall and saved is not None and not args.package:
            # Removing the installation that is on disk must use the package that
            # installed it. A saved pre-MCP package therefore has no MCP component,
            # even when the current source role now declares one.
            legacy = load_role_package(str(saved))
            legacy.pop("mcp", None)
            if role_paths(legacy, home)["mcp_manifest"].is_file():
                # Runtime manifests outlive an interrupted/updated saved package;
                # use the source role's current adapter declaration to remove them.
                current = load_role_package(str(saved))
                if current.get("mcp"):
                    legacy["mcp"] = current["mcp"]
            role = legacy
        if args.harness and args.harness not in role["harnesses"]:
            raise InstallError(
                f"role {role['id']} does not support harness {args.harness}"
            )
        if role.get("skill"):
            check_discovery(home, pathlib.PurePosixPath(role["skill"]["path"]).name)
        if args.credentials:
            configure_mcp_credential(role, home)
            return 0
        if args.uninstall:
            if args.harness:
                if role.get("mcp") and role_paths(role, home)["mcp_manifest"].is_file():
                    check_mcp(role, home)
                    mcp_adapter(role, args.harness, home, "uninstall")
                    remaining = any(
                        managed_agents(role, other, home)
                        for other in role["harnesses"]
                        if other != args.harness
                    )
                    if not remaining:
                        shutil.rmtree(role_paths(role, home)["mcp"])
                        role_paths(role, home)["mcp_manifest"].unlink()
                uninstall_agents(role, args.harness, home, args.force_uninstall)
                remaining = any(
                    managed_agents(role, other, home)
                    for other in role["harnesses"]
                    if other != args.harness
                )
                if not remaining and role.get("skill"):
                    uninstall_private_skill(role, home, args.force_uninstall)
                if not remaining and role.get("mcp"):
                    role_paths(role, home)["mcp_launcher"].unlink(missing_ok=True)
                    role_paths(role, home)["mcp_credential"].unlink(missing_ok=True)
                if remove_legacy_mcp_registration(
                    home, role["id"], args.force_uninstall
                ):
                    print(f"removed legacy editor MCP registration for {role['id']}")
            else:
                installed_harnesses = [
                    name
                    for name in role["harnesses"]
                    if managed_agents(role, name, home)
                ]
                if role.get("mcp") and role_paths(role, home)["mcp_manifest"].is_file():
                    check_mcp(role, home)
                    for name in installed_harnesses:
                        mcp_adapter(role, name, home, "uninstall")
                    shutil.rmtree(role_paths(role, home)["mcp"])
                    role_paths(role, home)["mcp_manifest"].unlink()
                for name in installed_harnesses:
                    uninstall_agents(role, name, home, args.force_uninstall)
                if role.get("skill"):
                    uninstall_private_skill(role, home, args.force_uninstall)
                if role.get("mcp"):
                    role_paths(role, home)["mcp_launcher"].unlink(missing_ok=True)
                    role_paths(role, home)["mcp_credential"].unlink(missing_ok=True)
                remove_legacy_mcp_registration(home, role["id"], args.force_uninstall)
            remaining_roles = [
                name for name in role["harnesses"] if managed_agents(role, name, home)
            ]
            if not remaining_roles:
                shutil.rmtree(role_paths(role, home)["package"], ignore_errors=True)
                role_paths(role, home)["bin"].unlink(missing_ok=True)
                for manifest in (
                    role_paths(role, home)["manifest"],
                    role_paths(role, home)["mcp_manifest"],
                ):
                    manifest.unlink(missing_ok=True)
            print(
                f"uninstalled role={role['id']}"
                + (f" harness={args.harness}" if args.harness else "")
            )
            return 0
        if args.update:
            update_role(role, args.harness, args.catalog, home)
            return 0
        if args.update_check:
            if saved and saved.is_dir():
                installed = load_role_package(str(saved))
                check_saved_package(installed, home)
                if not any(
                    role_paths(installed, home)[key].exists()
                    for key in ("manifest", "mcp_manifest")
                ):
                    print(f"not installed: role={installed['id']}")
                    return 0
                role = installed
            print(check_component_updates(role, home))
            return 0
        if args.check:
            if saved and saved.is_dir():
                installed = load_role_package(str(saved))
                check_saved_package(installed, home)
                if not any(
                    role_paths(installed, home)[key].exists()
                    for key in ("manifest", "mcp_manifest")
                ):
                    print(f"not installed: role={installed['id']}")
                    return 0
                role = installed
            credential_pending = bool(
                role.get("mcp")
                and not role_paths(role, home)["mcp_credential"].is_file()
            )
            if credential_pending:
                print(credential_operator_handoff(role, home))
            if role.get("skill"):
                check_private_skill(role, home)
            if args.harness:
                check_agents(role, args.harness, home)
                if role.get("mcp"):
                    check_mcp(role, home)
                    mcp_adapter(role, args.harness, home, "check")
                    if not credential_pending:
                        mcp_smoke_test(role, args.harness, home)
            elif saved and saved.is_dir():
                for name in role["harnesses"]:
                    if managed_agents(role, name, home):
                        check_agents(role, name, home)
                        if role.get("mcp"):
                            check_mcp(role, home)
                            mcp_adapter(role, name, home, "check")
                            if not credential_pending:
                                mcp_smoke_test(role, name, home)
            print(
                f"ok role={role['id']}"
                + (f" harness={args.harness}" if args.harness else "")
            )
            return 0
        if args.skill_only and not role.get("skill"):
            raise InstallError(f"role {role['id']} has no skill to recover")
        if args.mcp_only and not role.get("mcp"):
            raise InstallError(f"role {role['id']} has no MCP server to recover")
        if role.get("skill") and not args.mcp_only:
            skill_source = args.source
            if skill_source is None:
                installed_skill_manifest = (
                    read_json(role_paths(role, home)["manifest"])
                    if role_paths(role, home)["manifest"].is_file()
                    else None
                )
                if (
                    installed_skill_manifest
                    and installed_skill_manifest.get("ref") == "local"
                    and (args.mcp_only or args.mcp_source)
                ):
                    skill_source = installed_skill_manifest.get("source")
            skill = install_private_skill(
                role, skill_source, args.ref, home, args.reset
            )
        else:
            skill = role_paths(role, home)["skill"]
        if args.harness and not args.mcp_only:
            package = role_paths(role, home)["package"]
            metadata = {
                key: value
                for key, value in role.items()
                if key not in ("prompt", "plan")
            }
            secure_file(
                package / "role.json",
                json.dumps(metadata, indent=2, sort_keys=True) + "\n",
            )
            secure_file(package / "prompt.md", role["prompt"])
            if role.get("plan"):
                secure_file(package / "plan.md", role["plan"])
            secure_file(
                package / "installation.json",
                json.dumps(
                    {
                        "version": role.get("version"),
                        "digest": package_digest(role),
                    },
                    indent=2,
                    sort_keys=True,
                )
                + "\n",
            )
            secure_file(
                package / "source.json",
                json.dumps(catalog_provenance(args.catalog), indent=2, sort_keys=True)
                + "\n",
            )
            existing = managed_agents(role, args.harness, home)
            expected = expected_agents(role, args.harness, home)
            for path in expected:
                if path.exists() and path not in existing and not args.reset:
                    raise InstallError(
                        f"unmanaged agent file will not be overwritten: {path}"
                    )
            install_agents(role, args.harness, home, args.reset)
        if (
            role.get("mcp")
            and args.harness
            and (args.reset or not role_paths(role, home)["mcp_manifest"].exists())
        ):
            install_mcp(
                role, args.harness, args.mcp_source, args.mcp_ref, home, args.reset
            )
        elif role.get("mcp") and args.harness:
            # If the registration is missing (e.g. a user config was reset),
            # repair it instead of failing on the strict check first.
            try:
                mcp_adapter(role, args.harness, home, "check")
            except InstallError:
                if not args.mcp_only:
                    mcp_adapter(role, args.harness, home, "install")
        print(
            f"installed role={role['id']}"
            + (f" harness={args.harness}" if args.harness else " skill-only")
        )
        if role.get("skill"):
            print(f"private skill: {skill}")
        return 0
    except (InstallError, OSError, UnicodeError, zipfile.BadZipFile) as exc:
        print(f"install.py: {exc}", file=sys.stderr)
        return 1
    return 0


def bootstrap_command(argv: list[str]) -> int:
    """Download the selected catalog's installer and continue in this terminal."""
    parser = argparse.ArgumentParser(
        prog="install.py bootstrap",
        description="Bootstrap one role from an HTTPS GitHub repository URL.",
    )
    parser.add_argument(
        "--repo", required=True, help="HTTPS GitHub role-catalog repository URL"
    )
    parser.add_argument("--role", required=True, help="role ID in that catalog")
    parser.add_argument("--harness", required=True, choices=("copilot", "claude"))
    parser.add_argument("--ref", default="main", help="catalog branch, tag or commit")
    args = parser.parse_args(argv)
    match = re.fullmatch(
        r"https://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?",
        args.repo.strip(),
    )
    if not match:
        parser.error(
            "--repo must be a canonical https://github.com/<owner>/<repository> URL"
        )
    if not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}", args.ref
    ) or ".." in args.ref.split("/"):
        parser.error("unsafe catalog ref")
    owner, name = match.groups()
    url = f"https://raw.githubusercontent.com/{owner}/{name}/{args.ref}/install.py"
    with tempfile.TemporaryDirectory(prefix="agent-role-bootstrap-") as temporary:
        target = pathlib.Path(temporary) / "install.py"
        try:
            download(url, target)
            source = target.read_text(encoding="utf-8")
            if "def role_command(" not in source or "def main(" not in source:
                raise InstallError(
                    "downloaded catalog installer is not the expected role installer"
                )
            result = subprocess.run(
                [
                    sys.executable,
                    str(target),
                    "--role",
                    args.role,
                    "--harness",
                    args.harness,
                    "--catalog",
                    f"https://raw.githubusercontent.com/{owner}/{name}/{args.ref}/roles",
                ],
                check=False,
            )
            return result.returncode
        except InstallError as exc:
            print(f"bootstrap: {exc}", file=sys.stderr)
            return 1


def main(argv: list[str] | None = None) -> int:
    """The first word selects board export, bootstrap or role installation."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "board":
        return board_command(argv[1:])
    if argv and argv[0] == "bootstrap":
        return bootstrap_command(argv[1:])
    return role_command(argv)


if __name__ == "__main__":
    raise SystemExit(main())
