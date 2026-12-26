# Agent Roles

Install one portable role on Copilot or Claude Code. The first two roles are
Developer and Devops. They are **independent installations**, not a mandatory
bundle. A future catalog can add roles without changing their installation model.

Each role loads its private runtime skill from
[ground-creative/agent-skills](https://github.com/ground-creative/agent-skills):

| Role | Only skill installed | Copilot | Claude Code |
| --- | --- | --- | --- |
| `developer` | `skills/dev-rules` | Developer and Developer-Plan | `developer` |
| `devops` | `skills/devops-rules` | Devops and Devops-Plan | `devops` |

The source skill repository is not changed, cloned or installed wholesale. A
snapshot may be downloaded temporarily, but only the selected role's complete
skill subtree is extracted. The other role and unrelated skills are not installed.

## Install one role

No clone of either repository is needed. Download the standalone installer once,
then choose **one** role and **one** harness:

```bash
curl -fL https://raw.githubusercontent.com/ground-creative/agent-roles/main/install.py -o /tmp/agent-role-install.py
python3 /tmp/agent-role-install.py --role devops --harness copilot
python3 /tmp/agent-role-install.py --role devops --harness claude
python3 /tmp/agent-role-install.py --role developer --harness copilot
python3 /tmp/agent-role-install.py --role developer --harness claude
```

To install both harnesses for the same role, run that role once per harness. To
install Developer as well, run its command separately. No bundle is implied.

For development from this checkout, the equivalent is `python3 install.py ...`.
Python 3.10+ and network access to GitHub are required for normal installation.
No Git client or third-party Python package is needed. Installation does not
create credentials, boards, host records or SSH keys.

Existing unmanaged agents, modified managed agents or modified skill installations
are not silently overwritten. Use `--check` to inspect an installation without
changing it. `--reset` is an explicit replacement choice, not a default update path.

## Use the installed role

| Role | Harness | Execution | Planning |
| --- | --- | --- | --- |
| Devops | Copilot | Select **Devops** | Select **Devops-Plan**, then hand off to Devops |
| Developer | Copilot | Select **Developer** | Select **Developer-Plan**, then hand off to Developer |
| Devops | Claude Code | `claude --agent devops` | `claude --agent devops --permission-mode plan` |
| Developer | Claude Code | `claude --agent developer` | `claude --agent developer --permission-mode plan` |

Copilot's four possible entries are generated views of only two role prompts.
Planning uses read/search/web/question tools, not execution or file-writing tools.
The planning-to-execution button uses `request_agent_handoff`: enable
`chat.agentHost.handoffs.enabled` in VS Code User settings, then start a new chat.
This Agent Host handoff capability is experimental and must be available in your
Copilot version. Without it, select the matching execution role yourself and ask
it to follow the approved plan; the plan remains in the same chat.

Claude uses the same selected role in native plan mode. Native Claude planning can
run exploratory shell commands under its permission rules; it is not the same
no-process boundary as the Copilot planning view.

## Recover a missing skill

The installed agent checks its configured private skill first. If present, it loads
it without downloading anything. If missing, it offers the exact recovery command
and asks before writing to the machine. For example, Devops runs only:

```bash
python3 <private-bin>/devops-install.py --role devops --skill-only --ref main
```

Developer substitutes `--role developer` and its helper is `developer-install.py`.
The strict Copilot planning view cannot recover a skill itself; it reports the
command for the execution role instead.

After a skill loads, its instructions govern the work. Both skills' setup
references are followed before board work or when their authentication/tooling
conditions apply. Package installation does not itself run credential setup.

## Private paths and source provenance

By default, files live below `${XDG_DATA_HOME:-$HOME/.local/share}/agent-ops`:

```text
private-skills/dev-rules/
private-skills/devops-rules/
manifests/
bin/developer-install.py
bin/devops-install.py
```

Set `AGENT_OPS_HOME` before installation/recovery to use a different private root.
The generated agent contains the expanded absolute path. The private skill is not
linked into `~/.agents/skills`, `~/.copilot/skills`, `~/.claude/skills` or project
skill-discovery folders. Non-discovery is not an OS security boundary.

Each manifest records the source repository, requested ref, resolved commit where
available, skill version and per-file/content digests. Updates use staging and
restore the prior installation on failure. No credentials or environment records
belong in the manifests.

## Check, update and remove one role

```bash
python3 install.py --role devops --harness copilot --check
python3 install.py --role devops --harness copilot --ref main
python3 install.py --role devops --harness copilot --uninstall
python3 install.py --role devops --skill-only --check
```

Uninstall refuses to delete modified files and removes only files owned by the
selected role/harness. Removing one role does not remove the other.

## Development and tests

```bash
python3 -m unittest discover -s tests -v
python3 -m compileall -q install.py tests
```

Tests use temporary home directories and a local skill-source fixture; they never
install into the developer's actual agent directories. `install.py` is a single downloadable file; it embeds
the role definitions so a runtime checkout is not required.

## Role behavior

The loaded skills remain authoritative. Devops supports board-first activity and
repository-first work. Developer normally triages assigned cards from the project
repository declaration and supports the skill's no-repository draft flow. The
current skills also contain explicit boardless exceptions; this package does not
secretly rewrite those policies. Board URLs, project names and account identities
come from the selected work context, never from these portable role definitions.

## Future roles

A future role needs an ID, description, harness tools, canonical role prompt and
exactly one skill mapping. It should be possible to install it by ID without
installing Developer, Devops or unrelated catalog skills. Role-specific operational
procedures belong in their skills, not in the shared installer.
