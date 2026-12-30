# Developer

One of the two roles of the development team in this repository, with
[Devops](../devops/README.md). The board both roles work from is described below.

Developer writes the product code. On a board card it proposes the technical
approach, waits for the reviewer's reply, implements the change, and tests and
documents it before handing the card back.

## Ask an agent to install Developer

Give your existing Copilot or Claude agent this request:

```text
Install the Developer role from https://github.com/ground-creative/agent-roles
```

The agent drives installation using [the bootstrap guide](../INSTALL.md). It checks
prerequisites, explains what will be installed, runs the installer and verifies the
result. Do not construct shell commands, export environment variables or edit MCP
configuration yourself.

## Store your GitHub token yourself

Create a limited-expiry classic GitHub token:

1. Sign in to GitHub with the account Developer will use.
2. Open [GitHub's classic-token page](https://github.com/settings/tokens).
3. Choose **Generate new token → Generate new token (classic)**.
4. Select exactly `repo`, `project`, and `read:org`. Do not select `admin:org` or
   `workflow`.
5. Make sure the account has access to the required repositories and Projects board.

The agent installs all components **without asking for a token**. When installation
reports `Credential pending`, open your own terminal and run:

```bash
python3 ~/.local/share/agent-ops/bin/developer-install.py --credentials
```

Paste the token at `Developer GitHub token:` and press Enter. Typing is hidden.
This command writes **only the private credential file**: no downloads, builds,
agent files, MCP registration or other installation. Closing an agent-created
terminal cannot interfere with it. Never paste the token into chat or JSON.

Afterward, ask the agent to run the installed helper's `--check` for your harness.
That verifies managed files, registration, MCP startup and its tool list. In a fresh
Developer session, the agent must confirm `board_whoami` and one read-only board call.
Then reload/restart the harness if required and report any failed check honestly.

## Installer reference for the agent

The role installer delivers three versioned pieces: the role package, the private
`dev-rules` skill, and the Developer agent-board MCP server. It does not install
DevOps or expose the private skill to unrelated agents.

Prerequisites: Python 3, Node 22.12+, npm, and the selected harness. Copilot writes
both native `${COPILOT_HOME:-~/.copilot}/mcp-config.json` and VS Code's
`${XDG_CONFIG_HOME:-~/.config}/Code/User/mcp.json`. Claude must provide its
`claude` CLI and stores its registration in the default `$HOME/.claude.json`; the
installer never sets `CLAUDE_CONFIG_DIR`. If an older install left a stale entry
in `~/.claude/.claude.json`, remove that `agent-board-developer` entry and re-run
the Claude install — a missing registration is repaired automatically.

From the role repository, using its published sources:

```bash
python3 install.py --role developer --harness copilot
python3 install.py --role developer --harness claude
```

Run one command per harness you use. Both share the same pinned MCP runtime but
have separate host registrations and manifests. For a source checkout instead of
published sources:

```bash
python3 install.py --role developer --harness copilot \
  --source /path/to/agent-skills --mcp-source /path/to/agent-board-mcp
```

Local sources are marked `local`; update checks correctly report `unknown` for
those unpinned components.

## Check versions and recover

```bash
python3 install.py --role developer --harness copilot --check
python3 install.py --role developer --update-check
```

The read-only update report covers the role, skill, MCP server, and installer
separately. `current`, `update available`, `unknown`, and integrity errors are
component-specific; network failure or an unpinned local source never means
current. When an update is available, the role asks once before changing anything.
After approval, use the private helper's coordinated update, not a new install:

```bash
python3 <private-bin>/developer-install.py --update --harness copilot
```

This updates the role, private skill, MCP runtime, agent files and helper with
rollback on failure. Existing credentials and unrelated host configuration stay
unchanged. Do not use `--reset` for ordinary approved updates.

The private helper supports recovery without the source role catalog:

```bash
python3 <private-bin>/developer-install.py --skill-only
python3 <private-bin>/developer-install.py --mcp-only --harness copilot --reset
python3 <private-bin>/developer-install.py --mcp-only --harness copilot --check
```

Use `--reset` only for an intentional MCP replacement/recovery. Locally modified
runtime/configuration files fail closed rather than being silently overwritten.

## The team and its board

Developer and Devops are two roles of one team. They work from one GitHub
Projects board and are installed separately:

| Role      | Does                                                                                                                                                    | On the board                                                                                                                             |
| --------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| Developer | Writes code or answers the assigned question, reads the complete card conversation, verifies applicable changes, reports with the skill's fixed formats | Starts `Todo`/`Requires followup` at `In progress`; hands off to DevOps at `Waiting`                                                     |
| Devops    | Reviews and, where applicable, ships and verifies the work                                                                                              | Owns `In review`, `Requires followup`, `Done` (including non-deployment work) and `Production` (only after applicable live verification) |

Developer needs that board. It is where work is assigned, discussed and approved,
so without it the role has no shared record and stops at its first question.
The board needs a `Status`, a `Priority` and a `Project` field with fixed option
names.

Devops sets the board up, with its operator. The procedure is in the
[Devops README](../devops/README.md).

See the repository [README](../README.md) for usage, recovery and removal.
