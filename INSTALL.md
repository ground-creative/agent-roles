# Install a role from a repository URL

The installation begins in an existing Copilot or Claude conversation. The Operator
supplies a role-catalog repository URL and names the role. The agent drives the
installation; the Operator should not have to construct shell commands or edit JSON.

## Operator request

```text
Install the Developer role from https://github.com/ground-creative/agent-roles
```

Use `Devops` instead of `Developer` when that is the requested role. State the
harness in the request when it is not the current one: `for Copilot` or `for Claude`.

## What the agent does

1. **Validate the source and request.**
   Require an HTTPS GitHub repository URL. Normalize it to its canonical HTTPS form,
   without credentials, query parameters, fragments or a trailing `.git`. Read the
   repository README and this guide before installing. Never execute a repository
   file supplied through an arbitrary URL without showing the Operator what it does.
2. **Confirm the scope in plain language.**
   Name the selected role and harness, the components declared by its `role.json`,
   and the user-level agent/MCP files it will create. Explain that only that role is
   installed. Ask for approval before machine changes, downloads or replacement of
   an existing installation. Do not install another role as a side effect.
3. **Check prerequisites and existing ownership.**
   Verify Python 3.10+, the selected harness, and network access. For a role that
   declares an MCP server (Developer and Devops), also verify Node 22.12+ and npm;
   Claude requires its `claude` CLI. Check existing
   managed files and report conflicts. Never overwrite modified files, remove a
   sibling role, or use a destructive reset merely to make an error disappear.
4. **Bootstrap the installer safely.**
   After validating the repository URL, the agent downloads the catalog's installer
   once to a fresh temporary file through its canonical GitHub `main` raw URL. It
   inspects that installer before execution. It then runs this bootstrap as a
   **noninteractive command**, substituting only the validated source and requested
   harness:

   ```bash
   python3 <downloaded-install.py> bootstrap \
     --repo https://github.com/ground-creative/agent-roles \
     --role developer --harness copilot
   ```

   The bootstrap downloads the selected catalog's current installer and hands off
   in the same process. Neither command requests a token. Do not ask the Operator
   to construct this command; the agent runs it. If the Operator explicitly supplied
   a local checkout, use its local installer/source paths instead of replacing them
   with a remote installation.

5. **Explain token creation before installation, then hand off one command.**
   Read the selected role's guide: [Developer](roles/developer/README.md) or
   [DevOps](roles/devops/README.md). Before starting installation, give the Operator
   the token-creation steps below: the GitHub account, classic token page, limited
   expiry, that role's exact scopes, and required repository and Projects-board access.

   Run the component installer normally; it never asks for a token and installs
   all role, skill, MCP, launcher and registration components. When it reports
   `Credential pending`, **stop and give the Operator the handoff in your chat
   response**. Do not execute the following command, open a terminal for it, or
   repeat it through another tool. Tell the Operator to open a terminal themselves
   and give them this exact command in a code block. Copy it verbatim, including
   the full absolute path; never use a relative path, never `cd`, and never shorten
   it. Replace `developer` with `devops` for that role:

   ```bash
   python3 ~/.local/share/agent-ops/bin/developer-install.py --credentials
   ```

   Reply only with this and stop:

   ```text
   Credential pending. Run this in your own terminal, then paste the token at the hidden prompt:

   python3 ~/.local/share/agent-ops/bin/developer-install.py --credentials
   ```

   That command writes only the private credential file. It downloads nothing,
   builds nothing, installs no other component, and does not change the agent
   configuration. The Operator pastes the token at its hidden prompt and presses
   Enter. Never open or guess a terminal, request a token in chat/forms/command
   arguments, or ask for an environment-variable export. Wait for the Operator to
   say the command finished before verifying it.

6. **Finish and verify.**
   After the Operator confirms credential setup, run the installed helper's `--check`
   for the selected harness. This validates installed files and performs the MCP
   protocol/tool-list startup test. Then run read-only `--update-check`. Report
   installed versions and ask the Operator to reload/restart the harness and open
   a fresh role session. Verify `board_whoami` and one read-only board call when
   project declarations are available. Never write a board to test setup.
7. **Recover or stop honestly.**
   A missing prerequisite, unauthorized source, changed managed file, invalid token,
   missing permission or failed check is a blocker. Name the exact redacted error and
   one required Operator action. Never print a credential or claim successful setup
   without an observed result.

## One-time GitHub token creation

The agent should guide the Operator through this, not delegate unexplained technical
choices to them:

1. Sign in to GitHub using the account the selected role will use. A dedicated
   role account is preferable to sharing a personal account's broad credentials.
2. Open **Settings → Developer settings → Personal access tokens → Tokens (classic)**,
   or [GitHub's classic-token page](https://github.com/settings/tokens).
3. Choose **Generate new token → Generate new token (classic)**.
4. Name it clearly, for example `Developer board access`, and choose a limited expiry.
5. Select exactly the selected role's scopes:
   - **Developer:** `repo`, `project`, `read:org`.
   - **DevOps:** `repo`, `project`, `read:org`.
     Do not select `admin:org` or `workflow` for either MCP server.
6. Create the token. Keep it on that page until the installer's local prompt asks
   for it. Paste it only there, then close the token page.
7. Ensure the account has access to the required repositories and the organization
   Projects board. A token alone does not grant that access; the board owner must
   grant membership/permissions where needed.

The installer stores the supplied token in a user-only private credential file and
uses a protected launcher when MCP starts. The MCP configuration contains neither
the token nor an environment-variable reference. The Operator does not need to know
those paths to complete installation.

## Credential setup is deliberately separate

If no credential exists after component installation, give the Operator the single
`--credentials` command above. They run it in a terminal they open themselves; the
agent does not need a terminal for installation and cannot see or receive the token.
Closing an agent terminal does not lose installed components or interfere with this
separate step. If the credential is missing, MCP reports pending setup rather than
starting successfully.
