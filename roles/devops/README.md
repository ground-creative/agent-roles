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

| Role | Does | Works on the board as |
| --- | --- | --- |
| Developer | Writes the code: proposes the approach on a card, implements after the reviewer's reply, tests and documents the change. | The card's author. Moves a card from `Todo` through `In progress` to `In review` or `Waiting`. |
| Devops | Ships and checks the work: reviews, deploys, verifies, audits. Does not write product code. | The card's reviewer and operator. Answers on the card, moves it to `Requires followup`, `Production` or `Done`. |

Both roles need that board. It is where work is assigned, discussed and
approved. Without it the roles have no shared record and stop at their first
question.

The board needs three single-select fields for this workflow: `Status`,
`Priority` and `Project`. One project option per repository or client, plus
`New Project` and `Miscellaneous` for work that has no repository yet. The
status options are `Todo`, `In progress`, `Requires followup`, `Waiting`,
`In review`, `Production`, `Done` and `Paused`.

[board/board.template.json](../board/board.template.json) is a template of that
layout. To copy the layout of another board:

```bash
python3 install.py board --url https://github.com/orgs/<org>/projects/<number> --out board.template.json
```

It reads the board's fields and writes a template. It changes nothing on the
board, and leaves out the names of the board's projects.

See the repository [README](../README.md) for usage, recovery and removal.
