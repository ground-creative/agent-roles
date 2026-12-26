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


class InstallerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.home = pathlib.Path(self.temporary.name) / "home"
        self.home.mkdir()
        self.source = pathlib.Path(self.temporary.name) / "source"
        for role, config in installer.ROLES.items():
            skill = self.source / "skills" / config["skill"]
            (skill / "references" / "languages").mkdir(parents=True)
            (skill / "SKILL.md").write_text(f"---\nname: {config['skill']}\ndescription: Test skill\nmetadata:\n  version: 1.0.0\n---\n# Test role\n[setup](references/setup.md)\n")
            (skill / "references" / "setup.md").write_text("# Setup\n")
            (skill / "references" / "languages" / "python.md").write_text("# Python\n")
        unrelated = self.source / "skills" / "web-access"
        unrelated.mkdir(parents=True)
        (unrelated / "SKILL.md").write_text("---\nname: web-access\n---\n")
        self.paths = installer.role_paths("devops", self.home)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def install(self, role: str = "devops", harness: str = "copilot") -> None:
        result = installer.main(["--role", role, "--harness", harness, "--source", str(self.source), "--home", str(self.home)])
        self.assertEqual(result, 0)

    def test_devops_installs_only_devops_skill_and_copilot_planner(self) -> None:
        self.install()
        self.assertTrue((self.paths["skill"] / "references/setup.md").is_file())
        self.assertFalse(installer.role_paths("developer", self.home)["skill"].exists())
        self.assertFalse((self.paths["skill"].parent / "web-access").exists())
        self.assertEqual(installer.main(["--role", "devops", "--harness", "copilot", "--check", "--home", str(self.home)]), 0)
        planner = self.home / ".copilot/agents/Devops-Plan.agent.md"
        text = planner.read_text()
        self.assertIn("request_agent_handoff", text)
        self.assertIn("agent \"Devops\"", text)
        self.assertNotIn("agents: ['Explore']", text)
        self.assertNotIn("handoffs:", (self.home / ".copilot/agents/Devops.agent.md").read_text())
        self.assertNotIn(str(self.source), text)
        self.assertNotIn("/home/irony", text)
        self.assertNotIn("ms-python.python", text)
        self.assertIn("references/setup.md", text)
        self.assertIn("--skill-only", text)
        tools = json.loads(next(line for line in text.splitlines() if line.startswith("tools: "))[7:])
        self.assertNotIn("execute", tools)
        self.assertNotIn("edit", tools)

    def test_developer_installs_only_developer_and_claude_agent(self) -> None:
        self.install("developer", "claude")
        paths = installer.role_paths("developer", self.home)
        self.assertTrue((paths["skill"] / "references/languages/python.md").is_file())
        self.assertFalse(installer.role_paths("devops", self.home)["skill"].exists())
        text = (self.home / ".claude/agents/developer.md").read_text()
        self.assertIn("name: developer", text)
        self.assertIn("permissionMode: default", text)
        self.assertIn("dev-rules", text)
        self.assertNotIn("devops-rules", text)
        self.assertNotIn("bypassPermissions", text)
        self.assertNotIn("Agent,", text)
        self.assertFalse((self.home / ".claude/agents/developer-plan.md").exists())
        self.assertFalse((self.home / ".claude/agents/devops.md").exists())

    def test_local_recovery_installs_only_selected_skill(self) -> None:
        result = installer.main(["--role", "devops", "--skill-only", "--source", str(self.source), "--home", str(self.home)])
        self.assertEqual(result, 0)
        self.assertTrue((self.paths["skill"] / "SKILL.md").is_file())
        self.assertFalse((self.paths["skill"].parent / "dev-rules").exists())
        self.assertEqual(installer.main(["--role", "devops", "--skill-only", "--check", "--home", str(self.home)]), 0)

    def test_existing_valid_skill_needs_no_fetch_for_check(self) -> None:
        self.install()
        with mock.patch.object(installer, "fetch_selected_skill", side_effect=AssertionError("unexpected fetch")):
            self.assertEqual(installer.main(["--role", "devops", "--harness", "copilot", "--check", "--home", str(self.home)]), 0)

    def test_failed_update_restores_previous_skill(self) -> None:
        self.install()
        original = installer.file_digest(self.paths["skill"] / "SKILL.md")
        source_file = self.source / "skills/devops-rules/SKILL.md"
        source_file.write_text(source_file.read_text() + "\nChanged upstream\n")
        with mock.patch.object(installer, "check_private_skill", side_effect=[{}, installer.InstallError("simulated post-swap failure")]):
            with self.assertRaises(installer.InstallError):
                installer.install_private_skill("devops", str(self.source), "main", self.home)
        self.assertEqual(installer.file_digest(self.paths["skill"] / "SKILL.md"), original)
        self.assertFalse(self.paths["skill"].with_name(self.paths["skill"].name + ".previous").exists())
        self.assertEqual(installer.main(["--role", "devops", "--skill-only", "--check", "--home", str(self.home)]), 0)

    def test_both_harnesses_have_independent_manifests_and_removal(self) -> None:
        self.install("devops", "copilot")
        self.install("devops", "claude")
        self.assertEqual(installer.main(["--role", "devops", "--harness", "copilot", "--check", "--home", str(self.home)]), 0)
        self.assertEqual(installer.main(["--role", "devops", "--harness", "claude", "--check", "--home", str(self.home)]), 0)
        self.assertEqual(installer.main(["--role", "devops", "--harness", "claude", "--uninstall", "--home", str(self.home)]), 0)
        self.assertFalse((self.home / ".claude/agents/devops.md").exists())
        self.assertTrue((self.home / ".copilot/agents/Devops.agent.md").exists())
        self.assertTrue(self.paths["skill"].exists())

    def test_installed_helper_can_restore_missing_skill(self) -> None:
        self.install()
        shutil.rmtree(self.paths["skill"])
        command = [sys.executable, str(self.paths["bin"]), "--role", "devops", "--skill-only", "--source", str(self.source), "--home", str(self.home)]
        environment = dict(__import__("os").environ)
        environment.pop("AGENT_OPS_HOME", None)
        environment.pop("XDG_DATA_HOME", None)
        result = subprocess.run(command, env=environment, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(installer.main(["--role", "devops", "--harness", "copilot", "--check", "--home", str(self.home)]), 0)
        self.assertNotIn("role_install.py", (self.home / ".copilot/agents/Devops.agent.md").read_text())

    def test_drift_is_detected_and_not_uninstalled(self) -> None:
        self.install()
        file = self.paths["skill"] / "SKILL.md"
        file.write_text(file.read_text() + "\nlocal change\n")
        self.assertEqual(installer.main(["--role", "devops", "--skill-only", "--check", "--home", str(self.home)]), 1)
        self.assertEqual(installer.main(["--role", "devops", "--skill-only", "--uninstall", "--home", str(self.home)]), 1)
        self.assertTrue(file.exists())
        self.assertEqual(installer.main(["--role", "devops", "--skill-only", "--source", str(self.source), "--home", str(self.home)]), 1)
        self.assertIn("local change", file.read_text())

    def test_unmanaged_destination_is_not_overwritten(self) -> None:
        self.paths["skill"].mkdir(parents=True)
        (self.paths["skill"] / "SKILL.md").write_text("not mine")
        self.assertEqual(installer.main(["--role", "devops", "--skill-only", "--source", str(self.source), "--home", str(self.home)]), 1)
        self.assertEqual((self.paths["skill"] / "SKILL.md").read_text(), "not mine")

    def test_uninstall_removes_only_selected_role(self) -> None:
        self.install("devops", "copilot")
        self.install("developer", "claude")
        self.assertEqual(installer.main(["--role", "devops", "--harness", "copilot", "--uninstall", "--home", str(self.home)]), 0)
        self.assertFalse(self.paths["skill"].exists())
        self.assertFalse((self.home / ".copilot/agents/Devops.agent.md").exists())
        self.assertTrue(installer.role_paths("developer", self.home)["skill"].exists())
        self.assertTrue((self.home / ".claude/agents/developer.md").exists())

    def test_discovery_path_leak_is_refused(self) -> None:
        link = self.home / ".claude/skills/devops-rules"
        link.parent.mkdir(parents=True)
        link.symlink_to(self.paths["skill"])
        self.assertEqual(installer.main(["--role", "devops", "--skill-only", "--source", str(self.source), "--home", str(self.home)]), 1)

    def test_manifest_cannot_delete_an_unrelated_path(self) -> None:
        self.install()
        manifest = self.home / ".local/share/agent-ops/manifests/devops-copilot-agent.json"
        content = json.loads(manifest.read_text())
        first = next(iter(content["files"]))
        content["files"]["/tmp/not-owned-by-agent-roles"] = content["files"].pop(first)
        manifest.write_text(json.dumps(content))
        with self.assertRaises(installer.InstallError):
            installer.uninstall_agents("devops", "copilot", self.home)
        self.assertTrue((self.home / ".copilot/agents/Devops.agent.md").exists())

    def test_download_writes_the_opened_file(self) -> None:
        response = mock.MagicMock()
        response.__enter__.return_value = response
        response.read.side_effect = [b"zip bytes", b""]
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(installer.urllib.request, "urlopen", return_value=response):
            target = pathlib.Path(temp) / "source.zip"
            installer.download("https://example.invalid/source.zip", target)
            self.assertEqual(target.read_bytes(), b"zip bytes")

    def test_archive_extracts_only_selected_directory(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            archive = pathlib.Path(temp) / "source.zip"
            output = pathlib.Path(temp) / "out"
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("repo-main/skills/devops-rules/", "")
                zf.writestr("repo-main/skills/dev-rules/SKILL.md", "developer")
                zf.writestr("repo-main/skills/devops-rules/SKILL.md", "devops")
                zf.writestr("repo-main/skills/web-access/SKILL.md", "web")
            installer.extract_selected_skill(archive, "devops-rules", output)
            self.assertEqual((output / "SKILL.md").read_text(), "devops")
            self.assertEqual([p.name for p in output.iterdir()], ["SKILL.md"])

    def test_archive_traversal_and_symlink_are_refused(self) -> None:
        for name, mode in (("repo-main/skills/devops-rules/../../escape", 0o100644 << 16), ("repo-main/skills/devops-rules/link", (stat.S_IFLNK | 0o777) << 16)):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as temp:
                archive = pathlib.Path(temp) / "source.zip"
                with zipfile.ZipFile(archive, "w") as zf:
                    info = zipfile.ZipInfo(name)
                    info.external_attr = mode
                    zf.writestr(info, "bad")
                with self.assertRaises(installer.InstallError):
                    installer.extract_selected_skill(archive, "devops-rules", pathlib.Path(temp) / "out")

    def test_reference_closure_rejects_missing_or_escaping_links(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            skill = pathlib.Path(temp) / "devops-rules"
            skill.mkdir()
            (skill / "SKILL.md").write_text("---\nname: devops-rules\nmetadata:\n  version: 1.0.0\n---\n[bad](references/missing.md)\n")
            with self.assertRaises(installer.InstallError):
                installer.validate_skill(skill, "devops-rules")


if __name__ == "__main__":
    unittest.main()
