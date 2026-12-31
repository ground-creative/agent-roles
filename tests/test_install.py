from __future__ import annotations

import importlib.util
import json
import io
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("role_installer", ROOT / "install.py")
installer = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(installer)

SOURCE = pathlib.Path("unused: tests construct isolated source fixtures")


def role_package(
    root: pathlib.Path, name: str, skill: str | None = None
) -> pathlib.Path:
    root.mkdir(parents=True, exist_ok=True)
    config = {
        "schema": 1,
        "id": name,
        "name": name.title(),
        "plan_name": name.title() + "-Plan",
        "description": f"Test {name} role",
        "argument_hint": "Task",
        "harnesses": {
            "copilot": {
                "tools": ["read", "execute"],
                "plan_tools": ["read", "request_agent_handoff"],
                "planning": "separate-view",
            },
            "claude": {"tools": ["Read", "Bash"], "planning": "native-mode"},
        },
    }
    if skill:
        config["skill"] = {
            "source": "https://github.com/example/skills",
            "path": f"skills/{skill}",
            "ref": "main",
        }
    (root / "role.json").write_text(json.dumps(config))
    (root / "prompt.md").write_text(f"You are the test {name} role.\n")
    (root / "plan.md").write_text(f"Plan only for the test {name} role.\n")
    return root


def reference_mcp(config: dict, server: str) -> None:
    """Add the declared MCP server to the copilot tool lists a fixture grants."""
    copilot = config["harnesses"]["copilot"]
    if f"{server}/*" not in copilot["tools"]:
        copilot["tools"].append(f"{server}/*")
    plan_tools = copilot.get("plan_tools")
    if isinstance(plan_tools, list) and not any(
        tool.startswith(f"{server}/") for tool in plan_tools
    ):
        plan_tools.append(f"{server}/board_whoami")


class InstallerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.temporary.name) / "home"
        self.home.mkdir()
        self.source = pathlib.Path(self.temporary.name) / "source"
        for role, skill_name in (
            ("developer", "dev-rules"),
            ("devops", "devops-rules"),
        ):
            role_package(
                pathlib.Path(self.temporary.name) / "packages" / role, role, skill_name
            )
            skill = self.source / "skills" / skill_name
            (skill / "references" / "languages").mkdir(parents=True)
            (skill / "SKILL.md").write_text(
                f"---\nname: {skill_name}\ndescription: Test skill\nmetadata:\n  version: 1.0.0\n---\n# Test role\n"
            )
            (skill / "references" / "languages" / "python.md").write_text("# Python\n")
        unrelated = self.source / "skills" / "web-access"
        unrelated.mkdir(parents=True)
        (unrelated / "SKILL.md").write_text("---\nname: web-access\n---\n")
        self.paths = installer.role_paths(
            installer.load_role_package(
                str(pathlib.Path(self.temporary.name) / "packages/devops")
            ),
            self.home,
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def install(self, role: str = "devops", harness: str = "copilot") -> None:
        package = pathlib.Path(self.temporary.name) / "packages" / role
        result = installer.main(
            [
                "--package",
                str(package),
                "--harness",
                harness,
                "--source",
                str(self.source),
                "--home",
                str(self.home),
            ]
        )
        self.assertEqual(result, 0)

    def test_skill_free_role_installs_without_skill_or_capability_recovery(
        self,
    ) -> None:
        package = role_package(
            pathlib.Path(self.temporary.name) / "packages/writer", "writer"
        )
        result = installer.main(
            [
                "--package",
                str(package),
                "--harness",
                "copilot",
                "--home",
                str(self.home),
            ]
        )
        self.assertEqual(result, 0)
        role = installer.load_role_package(str(package))
        self.assertFalse(installer.role_paths(role, self.home)["skill"].exists())
        self.assertFalse(installer.role_paths(role, self.home)["bin"].exists())
        text = (self.home / ".copilot/agents/Writer.agent.md").read_text()
        self.assertIn("test writer role", text)
        self.assertNotIn("--skill-only", text)
        self.assertNotIn("board", text)
        self.assertEqual(
            installer.main(
                [
                    "--package",
                    str(package),
                    "--harness",
                    "copilot",
                    "--check",
                    "--home",
                    str(self.home),
                ]
            ),
            0,
        )

    def test_remote_role_package_loads_metadata_and_prompt(self) -> None:
        package = role_package(
            pathlib.Path(self.temporary.name) / "remote/writer", "writer"
        )

        def read_url(request: object, timeout: int = 30) -> mock.MagicMock:
            name = request.full_url.rsplit("/", 1)[-1]
            if not (package / name).is_file():
                raise installer.urllib.error.HTTPError(
                    request.full_url, 404, "not found", None, None
                )
            response = mock.MagicMock()
            response.__enter__.return_value = response
            response.read.return_value = (package / name).read_bytes()
            return response

        with mock.patch.object(
            installer.urllib.request, "urlopen", side_effect=read_url
        ):
            role = installer.load_role_package("https://example.invalid/roles/writer")
        self.assertEqual(role["id"], "writer")
        self.assertNotIn("skill", role)
        self.assertEqual(role["prompt"], "You are the test writer role.\n")
        self.assertEqual(role["plan"], "Plan only for the test writer role.\n")

    def test_devops_installs_only_devops_skill_and_copilot_planner(self) -> None:
        self.install()
        self.assertTrue((self.paths["skill"] / "SKILL.md").is_file())
        self.assertFalse((self.paths["skill"] / "references/setup.md").exists())
        self.assertFalse(
            installer.role_paths(
                installer.load_role_package(
                    str(pathlib.Path(self.temporary.name) / "packages/developer")
                ),
                self.home,
            )["skill"].exists()
        )
        self.assertFalse((self.paths["skill"].parent / "web-access").exists())
        self.assertEqual(
            installer.main(
                [
                    "--package",
                    str(pathlib.Path(self.temporary.name) / "packages/devops"),
                    "--harness",
                    "copilot",
                    "--check",
                    "--home",
                    str(self.home),
                ]
            ),
            0,
        )
        planner = self.home / ".copilot/agents/Devops-Plan.agent.md"
        text = planner.read_text()
        self.assertIn("Plan only for the test devops role.", text)
        self.assertIn("You are the test devops role.", text)
        body = text.split("---\n", 2)[2]
        self.assertNotIn("request_agent_handoff", body)
        self.assertNotIn(
            "Plan only", (self.home / ".copilot/agents/Devops.agent.md").read_text()
        )
        self.assertNotIn(str(self.source), text)
        self.assertNotIn("/home/irony", text)
        self.assertNotIn("ms-python.python", text)
        tools = json.loads(
            next(line for line in text.splitlines() if line.startswith("tools: "))[7:]
        )
        self.assertNotIn("execute", tools)
        self.assertNotIn("edit", tools)

    def test_developer_installs_only_developer_and_claude_agent(self) -> None:
        self.install("developer", "claude")
        paths = installer.role_paths(
            installer.load_role_package(
                str(pathlib.Path(self.temporary.name) / "packages/developer")
            ),
            self.home,
        )
        self.assertTrue((paths["skill"] / "references/languages/python.md").is_file())
        self.assertFalse(
            installer.role_paths(
                installer.load_role_package(
                    str(pathlib.Path(self.temporary.name) / "packages/devops")
                ),
                self.home,
            )["skill"].exists()
        )
        text = (self.home / ".claude/agents/developer.md").read_text()
        self.assertIn("name: developer", text)
        self.assertIn("permissionMode: default", text)
        self.assertIn("test developer role", text)
        self.assertNotIn("devops-rules", text)
        self.assertNotIn("bypassPermissions", text)
        self.assertNotIn("Agent,", text)
        self.assertFalse((self.home / ".claude/agents/developer-plan.md").exists())
        self.assertFalse((self.home / ".claude/agents/devops.md").exists())

    def test_local_recovery_installs_only_selected_skill(self) -> None:
        result = installer.main(
            [
                "--package",
                str(pathlib.Path(self.temporary.name) / "packages/devops"),
                "--skill-only",
                "--source",
                str(self.source),
                "--home",
                str(self.home),
            ]
        )
        self.assertEqual(result, 0)
        self.assertTrue((self.paths["skill"] / "SKILL.md").is_file())
        self.assertFalse(
            installer.role_paths(
                installer.load_role_package(
                    str(pathlib.Path(self.temporary.name) / "packages/developer")
                ),
                self.home,
            )["skill"].exists()
        )
        self.assertEqual(
            installer.main(
                [
                    "--package",
                    str(pathlib.Path(self.temporary.name) / "packages/devops"),
                    "--skill-only",
                    "--check",
                    "--home",
                    str(self.home),
                ]
            ),
            0,
        )

    def test_existing_valid_skill_needs_no_fetch_for_check(self) -> None:
        self.install()
        with mock.patch.object(
            installer,
            "fetch_selected_skill",
            side_effect=AssertionError("unexpected fetch"),
        ):
            self.assertEqual(
                installer.main(
                    [
                        "--package",
                        str(pathlib.Path(self.temporary.name) / "packages/devops"),
                        "--harness",
                        "copilot",
                        "--check",
                        "--home",
                        str(self.home),
                    ]
                ),
                0,
            )

    def test_failed_update_restores_previous_skill(self) -> None:
        self.install()
        original = installer.file_digest(self.paths["skill"] / "SKILL.md")
        source_file = self.source / "skills/devops-rules/SKILL.md"
        source_file.write_text(source_file.read_text() + "\nChanged upstream\n")
        with mock.patch.object(
            installer,
            "check_private_skill",
            side_effect=[{}, installer.InstallError("simulated post-swap failure")],
        ):
            with self.assertRaises(installer.InstallError):
                installer.install_private_skill(
                    installer.load_role_package(
                        str(pathlib.Path(self.temporary.name) / "packages/devops")
                    ),
                    str(self.source),
                    "main",
                    self.home,
                )
        self.assertEqual(
            installer.file_digest(self.paths["skill"] / "SKILL.md"), original
        )
        self.assertFalse(
            self.paths["skill"]
            .with_name(self.paths["skill"].name + ".previous")
            .exists()
        )
        self.assertEqual(
            installer.main(
                [
                    "--package",
                    str(pathlib.Path(self.temporary.name) / "packages/devops"),
                    "--skill-only",
                    "--check",
                    "--home",
                    str(self.home),
                ]
            ),
            0,
        )

    def test_both_harnesses_have_independent_manifests_and_removal(self) -> None:
        self.install("devops", "copilot")
        self.install("devops", "claude")
        self.assertEqual(
            installer.main(
                [
                    "--package",
                    str(pathlib.Path(self.temporary.name) / "packages/devops"),
                    "--harness",
                    "copilot",
                    "--check",
                    "--home",
                    str(self.home),
                ]
            ),
            0,
        )
        self.assertEqual(
            installer.main(
                [
                    "--package",
                    str(pathlib.Path(self.temporary.name) / "packages/devops"),
                    "--harness",
                    "claude",
                    "--check",
                    "--home",
                    str(self.home),
                ]
            ),
            0,
        )
        self.assertEqual(
            installer.main(
                [
                    "--package",
                    str(pathlib.Path(self.temporary.name) / "packages/devops"),
                    "--harness",
                    "claude",
                    "--uninstall",
                    "--home",
                    str(self.home),
                ]
            ),
            0,
        )
        self.assertFalse((self.home / ".claude/agents/devops.md").exists())
        self.assertTrue((self.home / ".copilot/agents/Devops.agent.md").exists())
        self.assertTrue(self.paths["skill"].exists())

    def test_installed_helper_can_restore_missing_skill(self) -> None:
        self.install()
        shutil.rmtree(self.paths["skill"])
        command = [
            sys.executable,
            str(self.paths["bin"]),
            "--skill-only",
            "--source",
            str(self.source),
            "--home",
            str(self.home),
        ]
        environment = dict(__import__("os").environ)
        environment.pop("AGENT_OPS_HOME", None)
        environment.pop("XDG_DATA_HOME", None)
        result = subprocess.run(
            command, env=environment, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            installer.main(
                [
                    "--package",
                    str(pathlib.Path(self.temporary.name) / "packages/devops"),
                    "--harness",
                    "copilot",
                    "--check",
                    "--home",
                    str(self.home),
                ]
            ),
            0,
        )
        self.assertNotIn(
            "role_install.py",
            (self.home / ".copilot/agents/Devops.agent.md").read_text(),
        )
        result = subprocess.run(
            [
                sys.executable,
                str(self.paths["bin"]),
                "--check",
                "--home",
                str(self.home),
            ],
            env=environment,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ok role=devops", result.stdout)
        result = subprocess.run(
            [
                sys.executable,
                str(self.paths["bin"]),
                "--uninstall",
                "--harness",
                "copilot",
                "--home",
                str(self.home),
            ],
            env=environment,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.home / ".copilot/agents/Devops.agent.md").exists())

    def test_drift_is_detected_and_not_uninstalled(self) -> None:
        self.install()
        file = self.paths["skill"] / "SKILL.md"
        file.write_text(file.read_text() + "\nlocal change\n")
        package = str(pathlib.Path(self.temporary.name) / "packages/devops")
        self.assertEqual(
            installer.main(
                [
                    "--package",
                    package,
                    "--skill-only",
                    "--check",
                    "--home",
                    str(self.home),
                ]
            ),
            1,
        )
        self.assertEqual(
            installer.main(
                [
                    "--package",
                    package,
                    "--skill-only",
                    "--uninstall",
                    "--home",
                    str(self.home),
                ]
            ),
            1,
        )
        self.assertTrue(file.exists())
        self.assertEqual(
            installer.main(
                [
                    "--package",
                    package,
                    "--skill-only",
                    "--source",
                    str(self.source),
                    "--home",
                    str(self.home),
                ]
            ),
            1,
        )
        self.assertIn("local change", file.read_text())

    def test_unmanaged_destination_is_not_overwritten(self) -> None:
        self.paths["skill"].mkdir(parents=True)
        (self.paths["skill"] / "SKILL.md").write_text("not mine")
        self.assertEqual(
            installer.main(
                [
                    "--package",
                    str(pathlib.Path(self.temporary.name) / "packages/devops"),
                    "--skill-only",
                    "--source",
                    str(self.source),
                    "--home",
                    str(self.home),
                ]
            ),
            1,
        )
        self.assertEqual((self.paths["skill"] / "SKILL.md").read_text(), "not mine")

    def test_uninstall_removes_only_selected_role(self) -> None:
        self.install("devops", "copilot")
        self.install("developer", "claude")
        self.assertEqual(
            installer.main(
                [
                    "--package",
                    str(pathlib.Path(self.temporary.name) / "packages/devops"),
                    "--harness",
                    "copilot",
                    "--uninstall",
                    "--home",
                    str(self.home),
                ]
            ),
            0,
        )
        self.assertFalse(self.paths["skill"].exists())
        self.assertFalse((self.home / ".copilot/agents/Devops.agent.md").exists())
        # Fully uninstalled role leaves no saved package or private helper.
        self.assertFalse(self.paths["package"].exists())
        self.assertFalse(self.paths["bin"].exists())
        other = installer.load_role_package(
            str(pathlib.Path(self.temporary.name) / "packages/developer")
        )
        self.assertTrue(installer.role_paths(other, self.home)["skill"].exists())
        self.assertTrue((self.home / ".claude/agents/developer.md").exists())

    def test_uninstall_without_harness_removes_role_and_checks_report_not_installed(
        self,
    ) -> None:
        self.install("devops", "copilot")
        paths = self.paths
        self.assertEqual(
            installer.main(
                [
                    "--package",
                    str(pathlib.Path(self.temporary.name) / "packages/devops"),
                    "--uninstall",
                    "--home",
                    str(self.home),
                ]
            ),
            0,
        )
        self.assertFalse((self.home / ".copilot/agents/Devops.agent.md").exists())
        self.assertFalse(paths["package"].exists())
        self.assertFalse(paths["bin"].exists())
        self.assertFalse(paths["manifest"].exists())
        self.assertFalse(paths["mcp_manifest"].exists())
        # After uninstall, role-based check/update-check must report not installed,
        # not crash on deleted manifests.
        for flag in ("--check", "--update-check"):
            result = installer.main(
                ["--role", "devops", flag, "--home", str(self.home)]
            )
            self.assertEqual(result, 0)

    def test_check_reports_not_installed_without_saved_package(self) -> None:
        self.assertFalse(self.paths["package"].exists())
        self.assertEqual(
            installer.main(["--role", "devops", "--check", "--home", str(self.home)]),
            0,
        )
        self.assertEqual(
            installer.main(
                ["--role", "devops", "--update-check", "--home", str(self.home)]
            ),
            0,
        )

    def test_update_check_reports_mcp_without_keyerror(self) -> None:
        package = role_package(
            pathlib.Path(self.temporary.name) / "packages/mcp-update", "developer"
        )
        config = json.loads((package / "role.json").read_text())
        config["mcp"] = {
            "source": "https://github.com/ground-creative/agent-board-mcp",
            "path": ".",
            "ref": "dev",
            "server": "agent-board-developer",
            "role": "developer",
        }
        reference_mcp(config, "agent-board-developer")
        (package / "role.json").write_text(json.dumps(config))
        role = installer.load_role_package(str(package))
        paths = installer.role_paths(role, self.home)
        paths["package"].mkdir(parents=True)
        installer.secure_file(
            paths["package"] / "role.json", installer.package_payload(role)["role.json"]
        )
        installer.secure_file(
            paths["package"] / "installation.json",
            json.dumps({"version": "1.0.0", "digest": installer.package_digest(role)}),
        )
        # Create a valid installed MCP manifest with pinned commit.
        paths["mcp"].mkdir(parents=True)
        (paths["mcp"] / "build").mkdir()
        (paths["mcp"] / "build/index.js").write_text("// runtime")
        manifest = {
            "format": 1,
            "role": "developer",
            "mcp_role": "developer",
            "path": ".",
            "source": config["mcp"]["source"],
            "ref": "dev",
            "commit": "a" * 40,
            "version": "0.1.0",
            "entry": str(paths["mcp"] / "build/index.js"),
            "files": installer.tree_files(paths["mcp"]),
        }
        installer.secure_file(paths["mcp_manifest"], json.dumps(manifest))
        with mock.patch.object(
            installer, "check_mcp", return_value=manifest
        ), mock.patch.object(installer, "check_mcp_launcher"), mock.patch.object(
            installer,
            "resolve_remote_ref",
            return_value=("https://example/archive.zip", "b" * 40),
        ), mock.patch.object(
            installer, "resolve_role", return_value=role
        ):
            report = installer.check_component_updates(role, self.home)
        self.assertIn("mcp:", report)
        self.assertNotIn("Traceback", report)
        self.assertNotIn("KeyError", report)

    def test_credentials_requires_role_when_multiple_roles_declare_mcp(self) -> None:
        first = role_package(
            pathlib.Path(self.temporary.name) / "packages/cred-a", "cred-a"
        )
        second = role_package(
            pathlib.Path(self.temporary.name) / "packages/cred-b", "cred-b"
        )
        for package in (first, second):
            config = json.loads((package / "role.json").read_text())
            config["mcp"] = {
                "source": str(self.source),
                "path": ".",
                "ref": "main",
                "server": f"agent-board-{package.name}",
                "role": config["id"],
            }
            reference_mcp(config, f"agent-board-{package.name}")
            (package / "role.json").write_text(json.dumps(config))
        for role_id in ("cred-a", "cred-b"):
            paths = installer.role_paths(
                installer.load_role_package(
                    str(pathlib.Path(self.temporary.name) / "packages" / role_id)
                ),
                self.home,
            )
            paths["package"].mkdir(parents=True, exist_ok=True)
            shutil.copytree(
                pathlib.Path(self.temporary.name) / "packages" / role_id,
                paths["package"],
                dirs_exist_ok=True,
            )
        self.assertEqual(
            installer.main(["--credentials", "--home", str(self.home)]),
            1,
        )

    def test_claude_harness_without_cli_gives_clear_error(self) -> None:
        with mock.patch.object(installer.shutil, "which", return_value=None):
            with self.assertRaises(installer.InstallError) as caught:
                installer.claude_executable()
        self.assertIn("claude CLI not found", str(caught.exception))

    def test_uninstall_pre_mcp_role_ignores_new_mcp_declaration(self) -> None:
        legacy = role_package(
            pathlib.Path(self.temporary.name) / "packages/legacy", "legacy", "dev-rules"
        )
        role = installer.load_role_package(str(legacy))
        paths = installer.role_paths(role, self.home)
        paths["package"].mkdir(parents=True)
        shutil.copytree(legacy, paths["package"], dirs_exist_ok=True)
        installer.install_private_skill(role, str(self.source), "main", self.home, True)
        installer.install_agents(role, "copilot", self.home, False)
        current = role_package(
            pathlib.Path(self.temporary.name) / "packages/legacy-current", "legacy"
        )
        config = json.loads((current / "role.json").read_text())
        config["mcp"] = {
            "source": str(self.source),
            "path": ".",
            "ref": "main",
            "server": "agent-board-legacy",
            "role": "legacy",
        }
        reference_mcp(config, "agent-board-legacy")
        (current / "role.json").write_text(json.dumps(config))
        self.assertEqual(
            installer.main(
                [
                    "--role",
                    "legacy",
                    "--harness",
                    "copilot",
                    "--uninstall",
                    "--home",
                    str(self.home),
                ]
            ),
            0,
        )
        self.assertFalse((self.home / ".copilot/agents/Legacy.agent.md").exists())
        self.assertFalse(paths["skill"].exists())
        self.assertFalse(paths["mcp_manifest"].exists())

    def test_force_uninstall_removes_manifest_owned_drifted_files(self) -> None:
        self.install()
        agent = self.home / ".copilot/agents/Devops.agent.md"
        agent.write_text(agent.read_text() + "\nlocal drift\n")
        self.assertEqual(
            installer.main(
                [
                    "--package",
                    str(pathlib.Path(self.temporary.name) / "packages/devops"),
                    "--harness",
                    "copilot",
                    "--uninstall",
                    "--home",
                    str(self.home),
                ]
            ),
            1,
        )
        self.assertTrue(agent.exists())
        self.assertEqual(
            installer.main(
                [
                    "--package",
                    str(pathlib.Path(self.temporary.name) / "packages/devops"),
                    "--harness",
                    "copilot",
                    "--uninstall",
                    "--force-uninstall",
                    "--home",
                    str(self.home),
                ]
            ),
            0,
        )
        self.assertFalse(agent.exists())
        self.assertFalse(self.paths["skill"].exists())

    def test_legacy_mcp_uninstall_removes_developer_only(self) -> None:
        legacy_config = self.home / ".config/Code/User/mcp.json"
        legacy_config.parent.mkdir(parents=True)
        legacy_config.write_text(
            json.dumps(
                {
                    "servers": {
                        "github": {"type": "stdio", "command": "github-mcp"},
                        "agent-board-developer": {
                            "type": "stdio",
                            "command": "node",
                            "args": ["/old/agent-board/build/index.js"],
                            "env": {
                                "AGENT_BOARD_ROLE": "developer",
                                "GITHUB_TOKEN": "synthetic-token",
                            },
                        },
                        "agent-board-devops": {
                            "type": "stdio",
                            "command": "node",
                            "args": ["/old/agent-board/build/index.js"],
                            "env": {
                                "AGENT_BOARD_ROLE": "devops",
                                "GITHUB_TOKEN": "synthetic-token",
                            },
                        },
                    }
                }
            )
        )
        self.assertTrue(
            installer.remove_legacy_mcp_registration(self.home, "developer", False)
        )
        remaining = json.loads(legacy_config.read_text())["servers"]
        self.assertEqual(list(remaining), ["github", "agent-board-devops"])
        self.assertNotIn("agent-board-developer", remaining)
        self.assertFalse(
            installer.remove_legacy_mcp_registration(self.home, "developer", False)
        )

    def test_discovery_path_leak_is_refused(self) -> None:
        link = self.home / ".claude/skills/devops-rules"
        link.parent.mkdir(parents=True)
        link.symlink_to(self.paths["skill"])
        self.assertEqual(
            installer.main(
                [
                    "--package",
                    str(pathlib.Path(self.temporary.name) / "packages/devops"),
                    "--skill-only",
                    "--source",
                    str(self.source),
                    "--home",
                    str(self.home),
                ]
            ),
            1,
        )

    def test_update_check_reports_current_update_and_unknown(self) -> None:
        self.install()
        helper = self.paths["bin"]
        manifest = self.home / ".local/share/agent-ops/manifests/devops-skill.json"
        skill = self.paths["skill"] / "SKILL.md"
        before = installer.file_digest(skill)
        head = "b" * 40

        def remote(request: object, timeout: int = 30) -> mock.MagicMock:
            response = mock.MagicMock()
            response.__enter__.return_value = response
            response.read.return_value = json.dumps({"sha": head}).encode()
            return response

        def recorded(commit: str) -> None:
            content = json.loads(manifest.read_text())
            content["commit"] = commit
            manifest.write_text(json.dumps(content))

        with mock.patch.object(installer.urllib.request, "urlopen", side_effect=remote):
            recorded(head)
            self.assertEqual(
                installer.main(
                    ["--role", "devops", "--update-check", "--home", str(self.home)]
                ),
                0,
            )
            recorded("a" * 40)
            self.assertEqual(
                installer.main(
                    ["--role", "devops", "--update-check", "--home", str(self.home)]
                ),
                0,
            )
        self.assertEqual(installer.file_digest(skill), before)
        self.assertTrue(helper.is_file())

    def test_update_check_without_network_does_not_change_the_skill(self) -> None:
        self.install()
        skill = self.paths["skill"] / "SKILL.md"
        before = installer.file_digest(skill)
        with mock.patch.object(
            installer.urllib.request,
            "urlopen",
            side_effect=installer.urllib.error.URLError("offline"),
        ):
            self.assertEqual(
                installer.main(
                    ["--role", "devops", "--update-check", "--home", str(self.home)]
                ),
                0,
            )
        self.assertEqual(installer.file_digest(skill), before)

    def test_manifest_cannot_delete_an_unrelated_path(self) -> None:
        self.install()
        manifest = (
            self.home / ".local/share/agent-ops/manifests/devops-copilot-agent.json"
        )
        content = json.loads(manifest.read_text())
        first = next(iter(content["files"]))
        content["files"]["/tmp/not-owned-by-agent-roles"] = content["files"].pop(first)
        manifest.write_text(json.dumps(content))
        with self.assertRaises(installer.InstallError):
            installer.uninstall_agents(
                installer.load_role_package(
                    str(pathlib.Path(self.temporary.name) / "packages/devops")
                ),
                "copilot",
                self.home,
            )
        self.assertTrue((self.home / ".copilot/agents/Devops.agent.md").exists())

    def test_download_writes_the_opened_file(self) -> None:
        response = mock.MagicMock()
        response.__enter__.return_value = response
        response.read.side_effect = [b"zip bytes", b""]
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(
            installer.urllib.request, "urlopen", return_value=response
        ):
            target = pathlib.Path(temp) / "source.zip"
            installer.download("https://example.invalid/source.zip", target)
            self.assertEqual(target.read_bytes(), b"zip bytes")

    def test_archive_extracts_only_selected_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "source.zip"
            output = pathlib.Path(temp) / "out"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("repo-main/", "")
                zf.writestr("repo-main/skills/devops-rules/", "")
                zf.writestr("repo-main/skills/dev-rules/SKILL.md", "developer")
                zf.writestr("repo-main/skills/devops-rules/SKILL.md", "devops")
                zf.writestr("repo-main/skills/web-access/SKILL.md", "web")
            installer.extract_selected_skill(archive, "skills/devops-rules", output)
            self.assertEqual((output / "SKILL.md").read_text(), "devops")
            self.assertEqual([p.name for p in output.iterdir()], ["SKILL.md"])

    def test_mcp_archive_excludes_dependencies_and_refuses_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "source.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("repo-main/", "")
                zf.writestr("repo-main/package.json", "{}")
                zf.writestr("repo-main/scripts/install.mjs", "// installer")
                zf.writestr("repo-main/node_modules/pkg/index.js", "ignored")
                zf.writestr("repo-main/build/index.js", "ignored")
            output = pathlib.Path(temp) / "out"
            installer.extract_mcp_snapshot(archive, output)
            self.assertTrue((output / "package.json").exists())
            self.assertFalse((output / "node_modules").exists())
            self.assertFalse((output / "build").exists())

            bad = pathlib.Path(temp) / "bad.zip"
            with zipfile.ZipFile(bad, "w") as zf:
                zf.writestr("repo-main/../escape", "bad")
            with self.assertRaises(installer.InstallError):
                installer.extract_mcp_snapshot(bad, pathlib.Path(temp) / "bad-out")

    def test_mcp_source_is_staged_with_version_and_nonsecret_adapter_arguments(
        self,
    ) -> None:
        package = role_package(
            pathlib.Path(self.temporary.name) / "packages/mcp-developer", "developer"
        )
        config = json.loads((package / "role.json").read_text())
        config["mcp"] = {
            "source": str(self.source),
            "path": ".",
            "ref": "main",
            "server": "agent-board-developer",
            "role": "developer",
        }
        reference_mcp(config, "agent-board-developer")
        (package / "role.json").write_text(json.dumps(config))
        (self.source / "scripts").mkdir()
        (self.source / "package.json").write_text(
            json.dumps({"name": "@ground-creative/agent-board-mcp", "version": "0.1.0"})
        )
        (self.source / "scripts/install.mjs").write_text("// adapter")
        (self.source / "build").mkdir()
        (self.source / "build/index.js").write_text("// runtime")
        role = installer.load_role_package(str(package))
        paths = installer.role_paths(role, self.home)
        staging = pathlib.Path(self.temporary.name) / "mcp-staged"

        provenance = installer.fetch_mcp_snapshot(role, None, None, staging)
        self.assertEqual(provenance["version"], "0.1.0")
        self.assertEqual(provenance["ref"], "local")
        self.assertIsNone(provenance["commit"])
        self.assertFalse((staging / "build").exists())

        paths["mcp"].mkdir(parents=True)
        shutil.copytree(staging, paths["mcp"], dirs_exist_ok=True)
        (paths["mcp"] / "build").mkdir()
        (paths["mcp"] / "build/index.js").write_text("// runtime")
        manifest = {
            "format": 1,
            "role": "developer",
            **provenance,
            "entry": str(paths["mcp"] / "build/index.js"),
            "files": installer.tree_files(paths["mcp"]),
        }
        installer.secure_file(paths["mcp_manifest"], json.dumps(manifest))
        with mock.patch.object(
            installer.getpass, "getpass", return_value="synthetic-token"
        ):
            installer.ensure_mcp_credentials(role, self.home)
        with mock.patch.object(
            installer, "process_executable", return_value="node"
        ), mock.patch.object(installer, "run_process") as adapter:
            installer.mcp_adapter(role, "copilot", self.home, "check")
        arguments = adapter.call_args.args[0]
        self.assertIn(str(paths["mcp_launcher"]), arguments)
        self.assertNotIn("synthetic-token", " ".join(arguments))
        self.assertNotIn("synthetic-token", json.dumps(manifest))
        self.assertEqual(installer.check_mcp(role, self.home)["version"], "0.1.0")

        (paths["mcp"] / "build/index.js").write_text("// modified")
        with self.assertRaises(installer.InstallError):
            installer.check_mcp(role, self.home)

    def test_mcp_manifest_requires_valid_declaration_and_matching_role(self) -> None:
        package = role_package(
            pathlib.Path(self.temporary.name) / "packages/invalid-mcp", "developer"
        )
        config = json.loads((package / "role.json").read_text())
        config["mcp"] = {
            "source": "https://github.com/example/mcp",
            "path": "..",
            "ref": "main",
            "server": "agent-board-developer",
            "role": "devops",
        }
        (package / "role.json").write_text(json.dumps(config))
        with self.assertRaises(installer.InstallError):
            installer.load_role_package(str(package))

    def test_mcp_role_must_reference_its_server_in_copilot_tool_lists(self) -> None:
        package = role_package(
            pathlib.Path(self.temporary.name) / "packages/unreferenced-mcp", "devops"
        )
        config = json.loads((package / "role.json").read_text())
        config["mcp"] = {
            "source": str(self.source),
            "path": ".",
            "ref": "main",
            "server": "agent-board-devops",
            "role": "devops",
        }
        (package / "role.json").write_text(json.dumps(config))
        with self.assertRaisesRegex(installer.InstallError, "copilot tools"):
            installer.load_role_package(str(package))

        config["harnesses"]["copilot"]["tools"].append("agent-board-devops/*")
        (package / "role.json").write_text(json.dumps(config))
        with self.assertRaisesRegex(installer.InstallError, "copilot plan_tools"):
            installer.load_role_package(str(package))

        config["harnesses"]["copilot"]["plan_tools"].append(
            "agent-board-devops/board_whoami"
        )
        (package / "role.json").write_text(json.dumps(config))
        installer.load_role_package(str(package))

    def test_actual_devops_role_gives_the_plan_view_read_only_board_tools(self) -> None:
        role = installer.load_role_package(str(ROOT / "roles/devops"))
        self.assertEqual(role["mcp"]["role"], "devops")
        self.assertEqual(role["mcp"]["server"], "agent-board-devops")
        tools = role["harnesses"]["copilot"]["tools"]
        plan_tools = role["harnesses"]["copilot"]["plan_tools"]
        self.assertIn("agent-board-devops/*", tools)
        self.assertNotIn("agent-board-devops/*", plan_tools)
        for tool in (
            "agent-board-devops/board_whoami",
            "agent-board-devops/board_projects",
            "agent-board-devops/board_triage",
            "agent-board-devops/board_list",
            "agent-board-devops/board_get_card",
            "agent-board-devops/board_draft_read",
            "agent-board-devops/devops_read_scratchpad",
            "agent-board-devops/devops_env_read",
        ):
            self.assertIn(tool, plan_tools)
        planner = installer.render_copilot(role, True, self.home)
        self.assertIn("agent-board-devops/board_whoami", planner)

    def test_mcp_update_check_reports_local_unknown_without_changing_files(
        self,
    ) -> None:
        package = role_package(
            pathlib.Path(self.temporary.name) / "packages/mcp-update", "developer"
        )
        config = json.loads((package / "role.json").read_text())
        config["mcp"] = {
            "source": str(self.source),
            "path": ".",
            "ref": "main",
            "server": "agent-board-developer",
            "role": "developer",
        }
        reference_mcp(config, "agent-board-developer")
        (package / "role.json").write_text(json.dumps(config))
        role = installer.load_role_package(str(package))
        paths = installer.role_paths(role, self.home)
        (paths["mcp"] / "build").mkdir(parents=True)
        (paths["mcp"] / "build/index.js").write_text("runtime")
        manifest = {
            "format": 1,
            "role": "developer",
            "source": str(self.source),
            "ref": "local",
            "commit": None,
            "version": "0.1.0",
            "entry": str(paths["mcp"] / "build/index.js"),
            "files": installer.tree_files(paths["mcp"]),
        }
        installer.secure_file(paths["mcp_manifest"], json.dumps(manifest))
        with mock.patch.object(
            installer.getpass, "getpass", return_value="synthetic-token"
        ):
            installer.ensure_mcp_credentials(role, self.home)
        report = installer.check_component_updates(role, self.home)
        self.assertIn(
            "mcp: unknown: the installed MCP server did not come from a pinned commit",
            report,
        )
        self.assertIn("installer:", report)
        self.assertNotIn("skill:", report)

    def test_role_update_uses_fresh_catalog_and_reports_remote_version(self) -> None:
        package = role_package(
            pathlib.Path(self.temporary.name) / "packages/fresh-developer", "developer"
        )
        config = json.loads((package / "role.json").read_text())
        config["version"] = "1.0.0"
        (package / "role.json").write_text(json.dumps(config))
        role = installer.load_role_package(str(package))
        saved = installer.role_paths(role, self.home)["package"]
        shutil.copytree(package, saved)
        installer.secure_file(
            saved / "role.json", installer.package_payload(role)["role.json"]
        )
        installer.secure_file(
            saved / "installation.json",
            json.dumps({"version": "1.0.0", "digest": installer.package_digest(role)}),
        )
        remote = dict(role)
        remote["version"] = "1.1.0"
        with mock.patch.object(
            installer, "resolve_role", return_value=remote
        ) as resolved:
            report = installer.check_component_updates(role, self.home)
        self.assertIn("role: update available: installed 1.0.0; source 1.1.0", report)
        self.assertEqual(resolved.call_args.args[2], installer.DEFAULT_CATALOG)

        remote["version"] = "1.0.0"
        remote["prompt"] = "A changed instruction with the same version.\n"
        with mock.patch.object(installer, "resolve_role", return_value=remote):
            report = installer.check_component_updates(role, self.home)
        self.assertIn("role: update available:", report)
        self.assertIn("content differs", report)

        (saved / "prompt.md").write_text("Locally modified saved package.\n")
        with mock.patch.object(installer, "resolve_role") as resolved:
            report = installer.check_component_updates(role, self.home)
        self.assertIn("role: error:", report)
        resolved.assert_not_called()

    def test_developer_skill_references_only_registered_developer_mcp_tools(
        self,
    ) -> None:
        role = installer.load_role_package(str(ROOT / "roles/developer"))
        skill_root = ROOT.parent / "agent-skills/skills/dev-rules"
        text = "\n".join(path.read_text() for path in skill_root.rglob("*.md"))
        for forbidden in ("gh api", "gh auth", "gh pr", "gh --version"):
            self.assertNotIn(forbidden, text)
        expected = {
            "board_whoami",
            "board_triage",
            "board_get_card",
            "board_list",
            "board_projects",
            "board_notifications",
            "board_mark_notification_read",
            "board_watch_repository",
            "board_create_card",
            "board_create_draft",
            "board_set_priority",
            "board_comment",
            "board_edit_comment",
            "board_draft_read",
            "board_draft_reply",
            "board_draft_edit_section",
            "board_edit_card_body",
            "board_delete_item",
            "developer_start_card",
            "developer_set_status",
            "developer_ask_question",
            "developer_handoff_card",
            "developer_open_pull_request",
        }
        import re

        referenced = set(re.findall(r"\b(?:board|developer)_[a-z_]+\b", text))
        self.assertLessEqual(referenced, expected)
        self.assertIn("agent-board-developer/*", role["harnesses"]["copilot"]["tools"])
        self.assertIn(
            "mcp__agent-board-developer__*", role["harnesses"]["claude"]["tools"]
        )

    def test_mcp_smoke_test_requires_a_working_protocol_server(self) -> None:
        package = role_package(
            pathlib.Path(self.temporary.name) / "packages/mcp-smoke", "developer"
        )
        config = json.loads((package / "role.json").read_text())
        config["mcp"] = {
            "source": str(self.source),
            "path": ".",
            "ref": "main",
            "server": "agent-board-developer",
            "role": "developer",
        }
        reference_mcp(config, "agent-board-developer")
        (package / "role.json").write_text(json.dumps(config))
        role = installer.load_role_package(str(package))
        paths = installer.role_paths(role, self.home)
        with mock.patch.object(
            installer.getpass, "getpass", return_value="synthetic-token"
        ):
            installer.configure_mcp_credential(role, self.home)
            installer.ensure_mcp_credentials(role, self.home)
        runtime = paths["mcp"] / "build"
        runtime.mkdir(parents=True)
        (runtime / "index.js").write_text(
            'const readline = require("node:readline");\n'
            'readline.createInterface({input:process.stdin}).on("line", line => {\n'
            "const m=JSON.parse(line);\n"
            'if(m.id===1) console.log(JSON.stringify({jsonrpc:"2.0",id:1,result:{protocolVersion:"2025-06-18",capabilities:{tools:{}},serverInfo:{name:"test",version:"1"}}}));\n'
            'if(m.id===2) console.log(JSON.stringify({jsonrpc:"2.0",id:2,result:{tools:[{name:"test_tool"}]}}));\n'
            "});\n"
        )
        entry = {
            "type": "stdio",
            "command": str(paths["mcp_launcher"]),
            "args": [installer.process_executable("node"), str(runtime / "index.js")],
            "env": {"AGENT_BOARD_ROLE": "developer"},
        }
        config = self.home / ".copilot/mcp-config.json"
        config.parent.mkdir(parents=True)
        config.write_text(json.dumps({"mcpServers": {"agent-board-developer": entry}}))
        with mock.patch("sys.stdout", new_callable=io.StringIO) as output:
            installer.mcp_smoke_test(role, "copilot", self.home)
        self.assertIn("MCP startup verified: 1 tools", output.getvalue())

        (runtime / "index.js").write_text(
            'process.stderr.write("server failed\\n"); process.exit(1);\n'
        )
        with self.assertRaisesRegex(
            installer.InstallError, "MCP startup verification failed"
        ):
            installer.mcp_smoke_test(role, "copilot", self.home)

    def test_first_mcp_install_creates_launcher_before_adapter_and_rolls_back_credentials(
        self,
    ) -> None:
        package = role_package(
            pathlib.Path(self.temporary.name) / "packages/mcp-first-install",
            "developer",
        )
        config = json.loads((package / "role.json").read_text())
        config["mcp"] = {
            "source": str(self.source),
            "path": ".",
            "ref": "main",
            "server": "agent-board-developer",
            "role": "developer",
        }
        reference_mcp(config, "agent-board-developer")
        (package / "role.json").write_text(json.dumps(config))
        (self.source / "scripts").mkdir(exist_ok=True)
        (self.source / "package.json").write_text(
            json.dumps({"name": "@ground-creative/agent-board-mcp", "version": "0.1.0"})
        )
        (self.source / "scripts/install.mjs").write_text("// adapter")
        role = installer.load_role_package(str(package))
        paths = installer.role_paths(role, self.home)

        def build(command: list[str], cwd: pathlib.Path, env: dict[str, str]) -> None:
            if command[1:] == ["run", "build"]:
                (cwd / "build").mkdir()
                (cwd / "build/index.js").write_text("// built")

        def adapter(*args: object, **kwargs: object) -> None:
            self.assertTrue(paths["mcp_launcher"].is_file())
            self.assertEqual(paths["mcp_launcher"].stat().st_mode & 0o777, 0o700)
            raise installer.InstallError("simulated registration failure")

        completed = subprocess.CompletedProcess(
            ["node", "--version"], 0, stdout="v22.12.0\n"
        )
        with mock.patch.object(
            installer, "process_executable", return_value="node"
        ), mock.patch.object(
            installer.subprocess, "run", return_value=completed
        ), mock.patch.object(
            installer, "run_process", side_effect=build
        ), mock.patch.object(
            installer, "mcp_adapter_at", side_effect=adapter
        ), mock.patch.object(
            installer.getpass, "getpass", return_value="synthetic-token"
        ):
            with self.assertRaises(installer.InstallError):
                installer.install_mcp(role, "copilot", None, None, self.home, False)
        self.assertFalse(paths["mcp"].exists())
        self.assertFalse(paths["mcp_manifest"].exists())
        self.assertFalse(paths["mcp_credential"].exists())
        self.assertFalse(paths["mcp_launcher"].exists())

    def test_install_never_prompts_and_credentials_command_writes_only_token(
        self,
    ) -> None:
        package = role_package(
            pathlib.Path(self.temporary.name) / "packages/tty-developer", "developer"
        )
        config = json.loads((package / "role.json").read_text())
        config["mcp"] = {
            "source": str(self.source),
            "path": ".",
            "ref": "main",
            "server": "agent-board-developer",
            "role": "developer",
        }
        reference_mcp(config, "agent-board-developer")
        (package / "role.json").write_text(json.dumps(config))
        role = installer.load_role_package(str(package))
        paths = installer.role_paths(role, self.home)
        shutil.copytree(package, paths["package"])
        installer.secure_file(
            paths["bin"], pathlib.Path(installer.__file__).read_text()
        )
        installer.secure_file(
            paths["package"] / "role.json", installer.package_payload(role)["role.json"]
        )
        installer.secure_file(
            paths["package"] / "installation.json",
            json.dumps({"version": "1.0.0", "digest": installer.package_digest(role)}),
        )
        with mock.patch.object(installer.getpass, "getpass") as prompt:
            installer.ensure_mcp_credentials(role, self.home)
        prompt.assert_not_called()
        self.assertFalse(paths["mcp_credential"].exists())
        self.assertTrue(paths["mcp_launcher"].is_file())
        self.assertEqual(paths["mcp_launcher"].stat().st_mode & 0o777, 0o700)

        with mock.patch.object(
            installer.getpass, "getpass", return_value="synthetic-token"
        ) as prompt, mock.patch.object(
            installer, "install_mcp"
        ) as mcp, mock.patch.object(
            installer, "install_agents"
        ) as agents:
            result = installer.main(
                ["--role", "developer", "--credentials", "--home", str(self.home)]
            )
        self.assertEqual(result, 0)
        prompt.assert_called_once()
        mcp.assert_not_called()
        agents.assert_not_called()
        installer.check_mcp_credentials(role, self.home)

    def _mcp_role_fixture(self, name: str) -> tuple[dict, dict[str, pathlib.Path]]:
        package = role_package(
            pathlib.Path(self.temporary.name) / "packages" / name, name
        )
        config = json.loads((package / "role.json").read_text())
        config["mcp"] = {
            "source": str(self.source),
            "path": ".",
            "ref": "main",
            "server": f"agent-board-{name}",
            "role": name,
        }
        reference_mcp(config, f"agent-board-{name}")
        (package / "role.json").write_text(json.dumps(config))
        role = installer.load_role_package(str(package))
        paths = installer.role_paths(role, self.home)
        paths["package"].mkdir(parents=True, exist_ok=True)
        shutil.copytree(package, paths["package"], dirs_exist_ok=True)
        installer.secure_file(
            paths["package"] / "role.json", installer.package_payload(role)["role.json"]
        )
        installer.secure_file(
            paths["package"] / "installation.json",
            json.dumps({"version": "1.0.0", "digest": installer.package_digest(role)}),
        )
        installer.secure_file(
            paths["bin"], pathlib.Path(installer.__file__).read_text()
        )
        installer.install_agents(role, "copilot", self.home, False)
        installer.ensure_mcp_credentials(role, self.home)
        return role, paths

    def test_check_reports_pending_credential_without_failing_startup(self) -> None:
        role, paths = self._mcp_role_fixture("pending-check")
        # A valid MCP manifest/entry exists, but the credential file is missing.
        paths["mcp"].mkdir(parents=True)
        (paths["mcp"] / "build").mkdir()
        (paths["mcp"] / "build/index.js").write_text("// runtime")
        (paths["mcp"] / "scripts").mkdir()
        (paths["mcp"] / "scripts/install.mjs").write_text("// adapter")
        manifest = {
            "format": 1,
            "role": role["id"],
            "mcp_role": role["mcp"]["role"],
            "path": ".",
            "source": role["mcp"]["source"],
            "ref": "main",
            "commit": "a" * 40,
            "version": "0.1.0",
            "entry": str(paths["mcp"] / "build/index.js"),
            "files": installer.runtime_files(paths["mcp"]),
        }
        installer.secure_file(paths["mcp_manifest"], json.dumps(manifest))
        paths["mcp_credential"].unlink(missing_ok=True)

        with mock.patch.object(
            installer, "check_mcp", return_value=manifest
        ), mock.patch.object(installer, "check_mcp_launcher"), mock.patch.object(
            installer, "mcp_adapter"
        ), mock.patch.object(
            installer, "mcp_smoke_test"
        ) as smoke:
            result = installer.main(
                [
                    "--role",
                    role["id"],
                    "--harness",
                    "copilot",
                    "--check",
                    "--home",
                    str(self.home),
                ]
            )
        self.assertEqual(result, 0)
        smoke.assert_not_called()

    def test_install_repairs_a_missing_mcp_registration(self) -> None:
        role, paths = self._mcp_role_fixture("repair-registration")
        paths["mcp"].mkdir(parents=True)
        (paths["mcp"] / "build").mkdir()
        (paths["mcp"] / "build/index.js").write_text("// runtime")
        (paths["mcp"] / "scripts").mkdir()
        (paths["mcp"] / "scripts/install.mjs").write_text("// adapter")
        manifest = {
            "format": 1,
            "role": role["id"],
            "mcp_role": role["mcp"]["role"],
            "path": ".",
            "source": role["mcp"]["source"],
            "ref": "main",
            "commit": "a" * 40,
            "version": "0.1.0",
            "entry": str(paths["mcp"] / "build/index.js"),
            "files": installer.runtime_files(paths["mcp"]),
        }
        installer.secure_file(paths["mcp_manifest"], json.dumps(manifest))

        # check fails (registration missing) -> install must be called to repair it.
        calls: list[str] = []

        def flaky(*a: object) -> None:
            calls.append(a[3])
            if a[3] == "check":
                raise installer.InstallError("MCP registration is missing")

        package = pathlib.Path(self.temporary.name) / "packages" / role["id"]
        with mock.patch.object(
            installer, "check_mcp", return_value=manifest
        ), mock.patch.object(installer, "mcp_adapter", side_effect=flaky):
            result = installer.main(
                [
                    "--package",
                    str(package),
                    "--harness",
                    "copilot",
                    "--home",
                    str(self.home),
                ]
            )
        self.assertEqual(result, 0)
        self.assertIn("install", calls)

    def test_bootstrap_executes_downloaded_installer(self) -> None:
        calls: list[list[str]] = []

        def fake_download(url: str, target: pathlib.Path) -> None:
            self.assertEqual(
                url,
                "https://raw.githubusercontent.com/ground-creative/agent-roles/main/install.py",
            )
            target.write_text("def role_command():\ndef main():\n")

        def run(command: list[str], check: bool) -> object:
            calls.append(command)
            return subprocess.CompletedProcess(command, 0)

        with mock.patch.object(
            installer, "download", side_effect=fake_download
        ), mock.patch.object(installer.subprocess, "run", side_effect=run):
            result = installer.main(
                [
                    "bootstrap",
                    "--repo",
                    "https://github.com/ground-creative/agent-roles",
                    "--role",
                    "developer",
                    "--harness",
                    "copilot",
                ]
            )
        self.assertEqual(result, 0)
        self.assertEqual(calls[0][1].endswith("install.py"), True)
        self.assertNotEqual(calls[0][1], str(pathlib.Path(installer.__file__)))
        self.assertEqual(calls[0][2:6], ["--role", "developer", "--harness", "copilot"])
        self.assertIn(
            "https://raw.githubusercontent.com/ground-creative/agent-roles/main/roles",
            calls[0],
        )
        for invalid in (
            "http://github.com/ground-creative/agent-roles",
            "https://example.com/ground-creative/agent-roles",
            "https://github.com/ground-creative/agent-roles?x=1",
        ):
            with self.assertRaises(SystemExit):
                installer.bootstrap_command(
                    ["--repo", invalid, "--role", "developer", "--harness", "copilot"]
                )

    def test_update_check_covers_installer_without_calling_it_current(self) -> None:
        package = role_package(
            pathlib.Path(self.temporary.name) / "packages/installer-check",
            "installer-check",
            "dev-rules",
        )
        role = installer.load_role_package(str(package))
        paths = installer.role_paths(role, self.home)
        paths["package"].mkdir(parents=True)
        installer.secure_file(paths["bin"], f'VERSION = "{installer.VERSION}"\n')
        with mock.patch.object(installer, "download") as download:
            result = installer.check_installer_update(paths, {})
        self.assertIn("source was not recorded", result)
        download.assert_not_called()
        source = "https://raw.githubusercontent.com/example/roles"

        def current(url: str, target: pathlib.Path) -> None:
            target.write_text(paths["bin"].read_text())

        with mock.patch.object(installer, "download", side_effect=current):
            result = installer.check_installer_update(
                paths, {"installer_source": source, "installer_ref": "main"}
            )
        self.assertEqual(result, f"installer: current: {installer.VERSION}")

    def test_update_role_restores_saved_package_when_installer_update_fails(
        self,
    ) -> None:
        package = role_package(
            pathlib.Path(self.temporary.name) / "packages/update-test", "update-test"
        )
        role = installer.load_role_package(str(package))
        paths = installer.role_paths(role, self.home)
        shutil.copytree(package, paths["package"])
        installer.secure_file(
            paths["package"] / "installation.json",
            json.dumps({"version": "1.0.0", "digest": installer.package_digest(role)}),
        )
        installer.install_agents(role, "copilot", self.home, False)
        installer.secure_file(
            installer.agent_manifest_path(role, "copilot", self.home),
            json.dumps(
                {
                    "format": 1,
                    "installer_version": installer.VERSION,
                    "role": role["id"],
                    "harness": "copilot",
                    "files": {
                        str(path): installer.file_digest(path)
                        for path in installer.expected_agents(
                            role, "copilot", self.home
                        )
                    },
                }
            ),
        )
        installer.secure_file(paths["bin"], f'VERSION = "{installer.VERSION}"\n')
        original = (paths["package"] / "prompt.md").read_text()
        candidate = dict(role)
        candidate["prompt"] = original + "\nUpdated instruction.\n"
        candidate["version"] = "1.1.0"
        installer.secure_file(
            paths["package"] / "role.json", installer.package_payload(role)["role.json"]
        )
        installer.secure_file(
            paths["package"] / "source.json",
            json.dumps(
                {
                    "catalog": "https://example.test/saved/roles",
                    "installer_source": "https://example.test/saved",
                    "installer_ref": "stable",
                }
            ),
        )
        with mock.patch.object(
            installer, "resolve_role", return_value=candidate
        ) as resolved, mock.patch.object(
            installer,
            "update_installer",
            side_effect=installer.InstallError("simulated installer failure"),
        ):
            with self.assertRaises(installer.InstallError):
                installer.update_role(
                    role, "copilot", installer.DEFAULT_CATALOG, self.home
                )
        self.assertEqual(resolved.call_args.args[2], "https://example.test/saved/roles")
        self.assertEqual((paths["package"] / "prompt.md").read_text(), original)
        self.assertTrue(paths["bin"].exists())
        self.assertIn(
            "You are the test update-test role.",
            (self.home / ".copilot/agents/Update-Test.agent.md").read_text(),
        )

    def test_documentation_starts_with_agent_led_repository_installation(self) -> None:
        root_text = (ROOT / "README.md").read_text()
        developer_text = (ROOT / "roles/developer/README.md").read_text()
        bootstrap = (ROOT / "INSTALL.md").read_text()
        request = "Install the Developer role from https://github.com/ground-creative/agent-roles"
        for text in (root_text, developer_text):
            self.assertIn(request, text)
            self.assertNotIn("read -rsp", text)
            self.assertNotIn("export AGENT_BOARD", text)
        self.assertIn("https://github.com/settings/tokens", bootstrap)
        self.assertIn("--credentials", bootstrap)
        self.assertIn("terminal they open", bootstrap)
        self.assertIn("never asks for a token", bootstrap)
        self.assertIn("user-only private credential file", bootstrap)
        self.assertIn("--check", bootstrap)
        self.assertIn("board_whoami", bootstrap)
        self.assertIn("**DevOps:** `repo`, `project`, `read:org`", bootstrap)
        self.assertIn("protocol/tool-list startup test", bootstrap)
        self.assertIn("one read-only board call", bootstrap)

    def test_credential_handoff_instructs_user_and_prohibits_agent_execution(
        self,
    ) -> None:
        role = installer.load_role_package(str(ROOT / "roles/developer"))
        handoff = installer.credential_operator_handoff(role, self.home)
        command = (
            f"python3 {installer.role_paths(role, self.home)['bin']} --credentials"
        )
        normalized_handoff = " ".join(handoff.split())
        self.assertIn("AGENT: DO NOT run this command", normalized_handoff)
        self.assertIn("Copy the handoff exactly as written", normalized_handoff)
        self.assertIn("Never use a relative path", normalized_handoff)
        self.assertIn("Reply only with this, then stop", normalized_handoff)
        self.assertIn("https://github.com/settings/tokens", normalized_handoff)
        self.assertIn("repo, project and read:org", normalized_handoff)
        self.assertIn("Never ask for the token in chat", normalized_handoff)
        self.assertNotIn("Credential pending: run python3", normalized_handoff)
        self.assertIn(f"```bash\n{command}\n```", handoff)
        reply = handoff.split("Reply only with this, then stop:", 1)[1]
        self.assertIn("https://github.com/settings/tokens", reply)
        self.assertIn("Generate new token", reply)
        self.assertIn("repo, project and read:org", reply)
        self.assertIn(f"```bash\n{command}\n```", reply)

        launcher = installer.mcp_launcher_text(role, self.home)
        self.assertIn("the agent must not run it", launcher)
        self.assertNotIn("run the Developer installer again", launcher)

        for name in ("developer", "devops"):
            role = installer.load_role_package(str(ROOT / "roles" / name))
            prompt = role["prompt"]
            self.assertIn("Never run `--credentials` yourself", prompt)
            self.assertIn("python3 {{HELPER}} --credentials", prompt)
            self.assertIn("relay the handoff exactly as written", prompt)
            self.assertNotIn("Before installation", prompt)
            normalized_whole = " ".join(prompt.split())
            self.assertIn("Copy it verbatim", normalized_whole)
            self.assertIn("never use a relative path", normalized_whole)
            self.assertIn("https://github.com/settings/tokens", prompt)
            normalized_prompt = " ".join(
                prompt.replace("`", "").replace(",", "").split()
            )
            expected_scopes = installer.credential_scopes(role).replace(",", "")
            self.assertIn(expected_scopes, normalized_prompt)
            self.assertNotIn("setup.md", prompt)
            guide = (ROOT / "roles" / name / "README.md").read_text()
            normalized_guide = " ".join(guide.replace("`", "").replace(",", "").split())
            self.assertIn(expected_scopes, normalized_guide)
            self.assertIn("one read-only board call", guide)

        devops = installer.load_role_package(str(ROOT / "roles/devops"))
        devops_handoff = installer.credential_operator_handoff(devops, self.home)
        self.assertIn("repo, project and read:org", devops_handoff)
        self.assertIn("devops-install.py --credentials", devops_handoff)

    def test_check_prints_the_same_credential_user_handoff(self) -> None:
        role, paths = self._mcp_role_fixture("pending-handoff")
        installer.secure_file(
            paths["mcp_manifest"],
            json.dumps({"role": role["id"], "files": {}}),
        )
        paths["mcp_credential"].unlink(missing_ok=True)
        with mock.patch.object(
            installer, "check_mcp", return_value={}
        ), mock.patch.object(installer, "mcp_adapter"), mock.patch.object(
            installer, "mcp_smoke_test"
        ) as smoke, mock.patch(
            "sys.stdout", new=io.StringIO()
        ) as output:
            result = installer.main(
                [
                    "--role",
                    role["id"],
                    "--harness",
                    "copilot",
                    "--check",
                    "--home",
                    str(self.home),
                ]
            )
        self.assertEqual(result, 0)
        smoke.assert_not_called()
        self.assertIn(
            installer.credential_operator_handoff(role, self.home), output.getvalue()
        )
        self.assertIn("AGENT: DO NOT run", output.getvalue())

    def test_actual_developer_role_exposes_mcp_for_both_harnesses(self) -> None:
        role = installer.load_role_package(str(ROOT / "roles/developer"))
        self.assertEqual(
            role["mcp"]["source"], "https://github.com/ground-creative/agent-board-mcp"
        )
        self.assertEqual(role["mcp"]["role"], "developer")
        self.assertEqual(role["mcp"]["ref"], "dev")
        self.assertIn("agent-board-developer/*", role["harnesses"]["copilot"]["tools"])
        self.assertIn(
            "mcp__agent-board-developer__*", role["harnesses"]["claude"]["tools"]
        )
        self.assertNotIn(
            "agent-board-developer/*", role["harnesses"]["copilot"]["plan_tools"]
        )
        self.assertIn(
            "agent-board-developer/board_draft_read",
            role["harnesses"]["copilot"]["plan_tools"],
        )
        claude = installer.render_claude(role, self.home)
        self.assertIn("mcpServers:\n  - agent-board-developer", claude)
        self.assertIn("card-formats.md", role["prompt"])

    def test_private_token_prompt_writes_protected_single_line_credential(self) -> None:
        package = role_package(
            pathlib.Path(self.temporary.name) / "packages/token-developer", "developer"
        )
        config = json.loads((package / "role.json").read_text())
        config["mcp"] = {
            "source": str(self.source),
            "path": ".",
            "ref": "main",
            "server": "agent-board-developer",
            "role": "developer",
        }
        reference_mcp(config, "agent-board-developer")
        (package / "role.json").write_text(json.dumps(config))
        role = installer.load_role_package(str(package))
        paths = installer.role_paths(role, self.home)
        with mock.patch.object(
            installer.getpass, "getpass", return_value="synthetic-token"
        ):
            installer.configure_mcp_credential(role, self.home)
            installer.ensure_mcp_credentials(role, self.home)
        self.assertEqual(paths["mcp_credential"].stat().st_mode & 0o777, 0o600)
        self.assertEqual(paths["mcp_launcher"].stat().st_mode & 0o777, 0o700)
        installer.check_mcp_credentials(role, self.home)
        launcher = paths["mcp_launcher"].read_text()
        self.assertNotIn("synthetic-token", launcher)
        self.assertNotIn("AGENT_BOARD_DEVELOPER_GITHUB_TOKEN", launcher)

        result = subprocess.run(
            [
                str(paths["mcp_launcher"]),
                sys.executable,
                "-c",
                "import os; print('present' if os.environ.get('GITHUB_TOKEN') == 'synthetic-token' else 'missing')",
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.stdout.strip(), "present")
        self.assertNotIn("synthetic-token", result.stdout + result.stderr)

        for invalid in ("", "first\nsecond", "carriage\rreturn"):
            with self.assertRaises(installer.InstallError):
                installer.write_private_credential(paths, invalid)

        paths["mcp_credential"].chmod(0o644)
        with self.assertRaises(installer.InstallError):
            installer.check_mcp_credentials(role, self.home)

    def test_archive_traversal_and_symlink_are_refused(self) -> None:
        for name, mode in (
            ("repo-main/skills/devops-rules/../../escape", 0o100644 << 16),
            ("repo-main/skills/devops-rules/link", (stat.S_IFLNK | 0o777) << 16),
        ):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                archive = pathlib.Path(temp) / "source.zip"
                with zipfile.ZipFile(archive, "w") as zf:
                    info = zipfile.ZipInfo(name)
                    info.external_attr = mode
                    zf.writestr(info, "bad")
                with self.assertRaises(installer.InstallError):
                    installer.extract_selected_skill(
                        archive, "skills/devops-rules", pathlib.Path(temp) / "out"
                    )

    def test_reference_closure_rejects_missing_or_escaping_links(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            skill = pathlib.Path(temp) / "devops-rules"
            skill.mkdir()
            (skill / "SKILL.md").write_text(
                "---\nname: devops-rules\nmetadata:\n  version: 1.0.0\n---\n[bad](references/missing.md)\n"
            )
            with self.assertRaises(installer.InstallError):
                installer.validate_skill(skill, "devops-rules")


if __name__ == "__main__":
    unittest.main()
