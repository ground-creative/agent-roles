# Devops

One of the two roles of the development team in this repository, with
[Developer](../developer/README.md). The board both roles work from is described
below.

Devops ships and checks the team's work. It reviews a developer's change,
deploys it, verifies that it is live, audits code against the project standard,
and reports on the board. It does not write product code.

Install it on its own:

```bash
python3 install.py --role devops --harness copilot
python3 install.py --role devops --harness claude
```

It declares `devops-rules` from
[ground-creative/agent-skills](https://github.com/ground-creative/agent-skills)
and its role-scoped board MCP from the `dev` branch of
[ground-creative/agent-board-mcp](https://github.com/ground-creative/agent-board-mcp).

## Store your GitHub token yourself

The installer never asks for a token. When it reports `Credential pending`, the
agent relays the handoff, which includes the token steps below and the exact
command. Create a limited-expiry classic GitHub token:

1. Sign in to GitHub with the account DevOps will use.
2. Open [GitHub's classic-token page](https://github.com/settings/tokens).
3. Choose **Generate new token → Generate new token (classic)**.
4. Select exactly `repo`, `project`, and `read:org`. Do not select `admin:org` or
   `workflow`.
5. Make sure the account has access to the required repositories and Projects board.

When installation reports `Credential pending`, the agent must not run the credential
command or open a terminal for it. Open your own terminal and run:

```bash
python3 ~/.local/share/agent-ops/bin/devops-install.py --credentials
```

Paste the token at `Devops GitHub token:` and press Enter. Typing is hidden. This
writes only the private credential file. Never paste the token into chat or JSON.

Afterward, ask the agent to run the installed helper's `--check` for your harness.
That verifies managed files, registration, MCP startup and its tool list. In a fresh
DevOps session, the agent must confirm `board_whoami` and one read-only board call.
Then reload/restart the harness if required and report any failed check honestly.

## The team and its board

Developer and Devops are two roles of one team. They work from one GitHub
Projects board and are installed separately:

| Role      | Does                                                                                                      | On the board                                                                 |
| --------- | --------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------- |
| Developer | Writes the code: proposes the approach on a card, implements after the reviewer's reply, tests the change | Writes the card and moves it from `Todo` to `In review` or `Waiting`         |
| Devops    | Ships and checks the work: reviews, deploys, verifies, audits                                             | Reviews the card and moves it to `Requires followup`, `Production` or `Done` |

Both roles need that board. It is where work is assigned, discussed and approved,
so without it a role has no shared record and stops at its first question.

Devops owns the board, with its operator. The operator decides that a board is
needed and approves its creation. Devops creates it, checks it and records where
it is.

### Create a board

Set the board up before the first card. Devops creates it with a script from its
skill; the operator supplies what the script cannot know.

| Who      | Does                                                                     |
| -------- | ------------------------------------------------------------------------ |
| Operator | Says yes to creating the board. Names the organisation and the projects. |
| Devops   | Asks, runs the script, checks the result and records where the board is. |

The organisation must exist before this, and the operator's account must be a
member of it. Creating an organisation is not part of this procedure.

1. **Ask the operator.** Devops says what will be created and asks for:
   - the organisation that will own the board;
   - the projects: one `Project` option per repository or client;
   - the developer account, if devops is not sure which account created the
     board.
2. **Show the plan and wait for a yes.** Devops runs the script with `--dry-run`,
   which prints the plan and creates nothing, and shows it to the operator.
3. **Create the board.** The script creates the board in the organisation, sets
   the `Status`, `Priority` and `Project` fields with their options and colours,
   adds the `Developer`, `Devops`, `Production` and `Done` views with their
   filters, and checks the board with one card.

   ```bash
   python3 create_board.py --org <org> --title <title> \
     --project "<project>" --developer <developer account> [--dry-run]
   ```

   The script ships with the `devops-rules` skill, in its `scripts/` folder.

   The `Developer` view shows every card that is not assigned to the developer
   account, which is the account that created the board.

4. **Give the team access.** The script cannot do this: GitHub has no API for
   adding people to a board. Devops links the board to a team in the organisation,
   which gives that team's members access. If the organisation has no team yet,
   the operator creates one and says which people belong to it.

   ```bash
   gh project link <number> --owner <org> --team <team-slug>
   ```

5. **Record where the board is.** In each repository's `AGENTS.md`, write the
   board's URL and that repository's `Project` option. Each role finds the board
   through the `AGENTS.md` of the repository it works in.

6. **Check it again.** Devops puts one card on the board and confirms that the
   developer account can see it, move its status and write on it.

Never change the options of a board that already holds cards without the
operator's yes: a renamed option removes that status from every card that had it.

[board/board.template.json](board/board.template.json) records the fields,
options and views of one board set up this way. To record another board:

```bash
python3 install.py board --url https://github.com/orgs/<org>/projects/<number> --out board.template.json
```

It reads the board and writes a file. It changes nothing on the board.

See the repository [README](../README.md) for usage, recovery and removal.
