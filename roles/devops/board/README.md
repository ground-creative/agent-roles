# Board template

`board.template.json` records the layout of one GitHub Projects board set up for
the Developer and Devops roles:

- its `Status`, `Priority` and `Project` fields, each option with its colour and
  description;
- its views, each with its name and filter.

Two things are replaced by slots, because they belong to one team:

- The `Project` options are numbered slots, `<project 1>` and so on. Those options
  name a team's clients.
- The account named in a view filter is `<the account that created the board>`.

## What it is for

It is a reference for the person who sets up a board. Neither role reads it. The
steps for creating a board are in the [Devops README](../README.md).

## Record another board

```bash
python3 install.py board --url https://github.com/orgs/<org>/projects/<number> --out board.template.json
```

This reads a board's fields and views and writes a file like this one. It changes
nothing on the board.
