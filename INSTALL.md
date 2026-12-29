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
   Verify Python 3.10+, the selected harness, and network access. For Developer,
   also verify Node 22.12+ and npm; Claude requires its `claude` CLI. Check existing
   managed files and report conflicts. Never overwrite modified files, remove a
   sibling role, or use a destructive reset merely to make an error disappear.
4. **Bootstrap the installer safely.**
   After validating the repository URL, the agent downloads the catalog's installer
   once to a fresh temporary file through its canonical GitHub `main` raw URL. It
   inspects that installer before execution. It then runs this bootstrap command in
   a **visible interactive terminal**, substituting only the validated source and
   requested harness:

   ```bash
   python3 <downloaded-install.py> bootstrap \
     --repo https://github.com/ground-creative/agent-roles \
     --role developer --harness copilot
   ```

   The bootstrap downloads the selected catalog's current installer and hands off
   in the same terminal, preserving the hidden token prompt. Do not ask the Operator
   to construct this command; the agent runs it. If the Operator explicitly supplied
   a local checkout, use its local installer/source paths instead of replacing them
   with a remote installation.

5. **Handle credentials through the installer.**
   For Developer, read [the Developer guide](roles/developer/README.md). Explain
   token creation in plain language before starting the installer. A real terminal
   already controlled by the Operator is mandatory. Agent-created background
   terminals may not be visible: do not claim that one exists from its terminal ID
   or process ID. If no terminal is visible, stop before installation and tell the
   Operator that they must run the installer themselves in a visible terminal.
   Never request or accept a token through chat, a question form, a command
   argument or a file edit. Do not ask for an environment variable or shell export.
   Only when the Operator can see `Developer GitHub token:` in their own terminal
   should they paste the token there and press Enter. Typing is hidden; nothing
   appearing on screen is normal.
6. **Finish and verify.**
   Run the installer's `--check` command and its read-only `--update-check`. Report
   installed role/skill/MCP versions and `unknown` for unpinned local sources rather
   than claiming an update result. Ask the Operator to reload/restart the harness and
   open a new session with the installed role. Verify `board_whoami` and one read-only
   board call when credentials/project declarations are available. Do not write to a
   board merely to test installation.
7. **Recover or stop honestly.**
   A missing prerequisite, unauthorized source, changed managed file, invalid token,
   missing permission or failed check is a blocker. Name the exact redacted error and
   one required Operator action. Never print a credential or claim successful setup
   without an observed result.

## One-time GitHub token creation

The agent should guide the Operator through this, not delegate unexplained technical
choices to them:

1. Sign in to GitHub using the account the role will use. A dedicated Developer
   account is preferable to sharing a personal account's broad credentials.
2. Open **Settings → Developer settings → Personal access tokens → Tokens (classic)**,
   or [GitHub's classic-token page](https://github.com/settings/tokens).
3. Choose **Generate new token → Generate new token (classic)**.
4. Name it clearly, for example `Developer board access`, and choose a limited expiry.
5. Select exactly `repo`, `project`, and `read:org`. Do not select `admin:org` or
   `workflow` for this MCP server.
6. Create the token. Keep it on that page until the installer's local prompt asks
   for it. Paste it only there, then close the token page.
7. Ensure the account has access to the required repositories and the organization
   Projects board. A token alone does not grant that access; the board owner must
   grant membership/permissions where needed.

The installer stores the supplied token in a user-only private credential file and
uses a protected launcher when MCP starts. The MCP configuration contains neither
the token nor an environment-variable reference. The Operator does not need to know
those paths to complete installation.

## If the Operator has already started the installer

If the Operator has already started the installer in a terminal they can see and
it asks for the token, they may paste it there and press Enter. The agent must not
ask for the value through its chat or tools. If no such terminal is visible, stop;
do not invent a terminal location, ask the Operator to search for one, restart
installation in the background, or fall back to shell exports.
