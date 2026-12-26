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

It declares one optional capability, `devops-rules` from
[ground-creative/agent-skills](https://github.com/ground-creative/agent-skills),
which holds the role's working procedures. Installing this role installs that
directory and nothing else.

## The team and its board

Developer and Devops are two roles of one team. They work from one GitHub
Projects board and are installed separately:

| Role | Does | On the board |
| --- | --- | --- |
| Developer | Writes the code: proposes the approach on a card, implements after the reviewer's reply, tests the change | Writes the card and moves it from `Todo` to `In review` or `Waiting` |
| Devops | Ships and checks the work: reviews, deploys, verifies, audits | Reviews the card and moves it to `Requires followup`, `Production` or `Done` |

Both roles need that board. It is where work is assigned, discussed and approved,
so without it a role has no shared record and stops at its first question.

Devops owns the board, with its operator. The operator decides that a board is
needed and approves its creation. Devops creates it, checks it and records where
it is.

### Create a board

Set the board up before the first card.

1. **Ask the operator first.** Creating a board is a change outside the
   repository, so say what will be created and wait for a yes.
2. **Create the board** in GitHub Projects, in the organisation the work belongs
   to.
3. **Add three single-select fields**, with exactly these option names. The roles
   find cards by these names, so a different name hides a card from them.

   | Field | Options |
   | --- | --- |
   | `Status` | `Todo`, `In progress`, `Requires followup`, `Waiting`, `In review`, `Production`, `Done`, `Paused` |
   | `Priority` | `High`, `Medium`, `Low` |
   | `Project` | One option per repository or client, plus `New Project` and `Miscellaneous` |

   `New Project` holds work that has no repository yet. `Miscellaneous` holds
   notes and questions that belong to no project.
4. **Add the views**, with these names and filters. A view is a saved filter over
   the board, and each role uses its own to see the cards that concern it.

   | View | Filter | Shows |
   | --- | --- | --- |
   | `Developer` | not `Production`, not `Done`, assigned to the developer account | The cards the developer is working on |
   | `Devops` | `Done` | The finished work devops has not shipped yet |
   | `Production` | `Production` | What is live |
   | `Done` | `Done` | What is finished |

   Use the developer account of this team in the `Developer` filter.
5. **Record where the board is.** In each repository's `AGENTS.md`, write the
   board's URL and that repository's `Project` option. Each role finds the board
   through the `AGENTS.md` of the repository it works in. Neither role reads a
   template.
6. **Check it works.** Put one card on the board and confirm that both roles can
   see it, move its status and write on it. A board one role cannot write to stops
   that role's work.

[board/board.template.json](board/board.template.json) records the fields,
options and views of one board set up this way. To record another board:

```bash
python3 install.py board --url https://github.com/orgs/<org>/projects/<number> --out board.template.json
```

It reads the board and writes a file. It changes nothing on the board.

See the repository [README](../README.md) for usage, recovery and removal.
