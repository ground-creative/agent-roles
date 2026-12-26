# Developer

One of the two roles of the development team in this repository, with
[Devops](../devops/README.md). The board both roles work from is described below.

Developer writes the product code. On a board card it proposes the technical
approach, waits for the reviewer's reply, implements the change, and tests and
documents it before handing the card back.

Install it on its own:

```bash
python3 install.py --role developer --harness copilot
python3 install.py --role developer --harness claude
```

It declares one optional capability, `dev-rules` from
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

Developer needs that board. It is where work is assigned, discussed and approved,
so without it the role has no shared record and stops at its first question.
The board needs a `Status`, a `Priority` and a `Project` field with fixed option
names.

Devops sets the board up, with its operator. The procedure is in the
[Devops README](../devops/README.md).

See the repository [README](../README.md) for usage, recovery and removal.
