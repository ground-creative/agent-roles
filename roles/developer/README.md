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

## Help the agent obtain your GitHub token

Before the agent starts the installer, it should help you create the token:

1. Sign in to GitHub with the account Developer will use.
2. Open [GitHub's classic-token page](https://github.com/settings/tokens), or go to
   **Settings → Developer settings → Personal access tokens → Tokens (classic)**.
3. Choose **Generate new token → Generate new token (classic)**.
4. Give it a recognizable name such as `Developer board access` and a limited expiry.
5. Select `repo`, `project`, and `read:org`. Do not select `admin:org` or `workflow`.
6. Create the token and leave it available for the next local step.
7. Make sure the account can access the required repositories and the organization's
   Projects board. The board owner may need to grant access; a token alone is not enough.

When the agent opens a terminal showing:

```text
Developer GitHub token:
```

paste the new token into **that terminal** and press **Enter**. Nothing appearing
while you paste is intentional. Never paste it into chat, a question form, JSON or
a command. No environment variable is needed.

The private installer stores it in a user-only credential file and a protected
launcher supplies it to MCP. After installation, reload/restart the harness and
open a fresh Developer session. The agent can verify `board_whoami` and perform a
read-only board check without writing a card.

## Installer reference for the agent

The role installer delivers three versioned pieces: the role package, the private
`dev-rules` skill, and the Developer agent-board MCP server. It does not install
DevOps or expose the private skill to unrelated agents.

Prerequisites: Python 3, Node 22.12+, npm, and the selected harness. Copilot uses
its native user MCP configuration; Claude must provide its `claude` CLI.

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
