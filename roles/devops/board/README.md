# Board template

`board.template.json` records the fields and options of one GitHub Projects board
set up for the Developer and Devops roles: its `Status`, `Priority` and `Project`
fields, each option with its colour and description.

The `Project` options are numbered slots, `<project 1>` and so on, because those
options name a team's clients. The real names stay on the board they came from.

## What it is for

It is a reference for the person who sets up a board. Neither role reads it. The
steps for creating a board are in the [Devops README](../README.md).

## Record another board

```bash
python3 install.py board --url https://github.com/orgs/<org>/projects/<number> --out board.template.json
```

This reads a board's fields and views and writes a file like this one. It changes
nothing on the board.
