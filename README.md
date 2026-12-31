# Agent Roles

A generic installer for portable agent roles, plus the catalog of the roles we
build. Each role is an **independent package**: install one by ID, and nothing
else is installed or implied. The catalog is the reason this repository exists
and it grows freely — adding a role never changes the installer.

## Catalog

The roles in this repository. The catalog grows as new roles are created; install
each on its own and see its README for what it does.

| ID          | Role                                                        | Optional capability |
| ----------- | ----------------------------------------------------------- | ------------------- |
| `developer` | [Developer](roles/developer/README.md): writes the code     | `dev-rules`         |
| `devops`    | [Devops](roles/devops/README.md): ships and checks the work | `devops-rules`      |

These two roles form one team. They work from one GitHub Projects board, which
both need. Devops sets that board up with its operator; the procedure is in the
[Devops README](roles/devops/README.md).

To add a role, create `roles/<id>/` and add one line to `roles/index.json`. The
installer does not change.

## What a role is

A role package is a directory of up to three files:

```text
roles/<id>/
├── role.json    identity, per-harness tools, planning mode, optional capability
├── prompt.md    the role's full instructions, including how to use its capability
└── plan.md      how the role plans; only for a role that plans
```

`install.py` knows nothing about individual roles. It reads a package, fills the
few path placeholders in its text with the installed locations, renders the agent
file for the chosen harness, and installs the result. It adds no instructions of
its own. Roles are selected from this repository's catalog (`roles/index.json`) or
taken directly from any other directory or URL with `--package`.

A role needs no capability. When `role.json` declares an optional `skill`, the
installer also fetches that one configured directory from its source repository
and keeps it private to the role. See [roles/README.md](roles/README.md) for the
package format.

## Install one role from its repository URL

Ask your existing Copilot or Claude agent:

```text
Install the Developer role from https://github.com/ground-creative/agent-roles
```

The agent reads [INSTALL.md](INSTALL.md), validates the repository and requested
role, checks prerequisites, drives the installer, and explains any required local
action. You do not need to write shell commands, export environment variables or
edit MCP JSON. For a role with an MCP server (Developer or Devops), installation
creates all components without a token and then gives you one `--credentials`
command to run in your own terminal. That
command stores your classic GitHub PAT privately and installs nothing else.

Read [INSTALL.md](INSTALL.md) before installing or changing the bootstrap process.
It is the canonical operator/agent workflow and includes token creation and
verification steps. The commands below are the agent's implementation reference,
not instructions the Operator must construct.

## Installer reference

No clone is needed. The agent downloads the installer once, then selects one role
and the current harness:

```bash
curl -fL https://raw.githubusercontent.com/ground-creative/agent-roles/main/install.py -o /tmp/agent-role-install.py
python3 /tmp/agent-role-install.py --role <id> --harness copilot
python3 /tmp/agent-role-install.py --role <id> --harness claude
```

Install a role that is not in this catalog by giving its package location:

```bash
python3 /tmp/agent-role-install.py --package https://example.com/roles/<id> --harness copilot
python3 /tmp/agent-role-install.py --package ./path/to/role --harness claude
```

Python 3.10+ and network access to GitHub are required. No Git client or
third-party Python package is needed. Installing a role does not create
credentials, boards, host records or keys.

## Use the installed role

| Harness     | Execution                           | Planning                                             |
| ----------- | ----------------------------------- | ---------------------------------------------------- |
| Copilot     | Select the role in the agent picker | Select its `-Plan` entry, if the package defines one |
| Claude Code | `claude --agent <id>`               | `claude --agent <id> --permission-mode plan`         |

Planning is a property of the package. On Copilot a package may define a separate
read-only planning view that hands off to the execution role through
`request_agent_handoff`; that requires `chat.agentHost.handoffs.enabled` and a new
chat, and is an experimental harness capability. Without it, select the execution
role yourself and ask it to follow the approved plan. Claude Code uses its native
plan mode on the same role, which can run exploratory shell commands under its own
permission rules.

## Optional capability recovery

If a role declares a `skill` and that private copy is missing, the role explains
the download and asks approval before running:

```bash
python3 <private-bin>/<id>-install.py --skill-only
```

The helper uses the role package saved at install time, so recovery needs neither
this catalog nor a checkout. It fetches only the configured directory. What the
capability's own procedures say, including any setup step, is the capability's
business and is followed when it says so.

### Keeping an installed role current

At the start of every session the role checks whether newer components exist:

```bash
python3 <private-bin>/<id>-install.py --update-check
```

For a role with MCP this reports role, skill, MCP and installer separately. It
resolves remote source refs and downloads no component update. Each result is
independent: `current`, `update available`, `unknown`, or an integrity `error`.

When an update is available, the role names the component and asks for approval.
If the Operator approves, the role runs the coordinated update for the current
harness:

```bash
python3 <private-bin>/<id>-install.py --update --harness copilot
```

This is not a fresh installation or a `--reset`. It updates the saved role,
private skill, managed MCP runtime, current agent files and private helper as one
operation, preserving credentials/configuration and restoring the previous
components on failure. Afterwards, re-read the changed role/skill instructions.

For the complete Developer or Devops role/skill/MCP installation and local token
setup, see [Developer](roles/developer/README.md) or
[Devops](roles/devops/README.md).

## Check, update and remove

```bash
python3 /tmp/agent-role-install.py --role <id> --harness copilot --check
python3 /tmp/agent-role-install.py --role <id> --harness copilot --uninstall
python3 /tmp/agent-role-install.py --role <id> --skill-only --check
```

Re-running an install command updates that role. Modified or unmanaged files are
never overwritten silently; `--reset` is an explicit choice to replace them.
Uninstall removes only files this installer owns for that role and harness, and
removes the role's private capability when no installed harness still uses it.

## Where files live

By default, below `${XDG_DATA_HOME:-$HOME/.local/share}/agent-ops` (override with
`AGENT_OPS_HOME`):

```text
private-skills/<capability>/   one optional capability per role that declares one
packages/<id>/                 the saved role package, used for recovery
mcp/<id>/                     optional managed MCP runtime (source, dependencies, build)
manifests/                    source, version and digests of what is installed
bin/<id>-install.py            the role's recovery helper
```

Agents go to the harness's user agent folder: `~/.copilot/agents` or
`~/.claude/agents`. Capabilities are not linked into any skill-discovery folder.
That keeps them out of other agents' skill lists; it is not an access-control
boundary.

## Development

```bash
python3 -m unittest discover -s tests -v
python3 -m compileall -q install.py tests
```

Tests build temporary role packages, skill sources and homes; they never touch
real agent folders, boards, hosts or credentials.

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE).
