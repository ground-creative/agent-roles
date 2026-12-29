# Board template

`board.template.json` describes the GitHub Projects board that the Developer and
Devops roles work from. Both roles need such a board. It records the parts a new
board does not come with:

| Field      | Options                                                                                            | Used for                        |
| ---------- | -------------------------------------------------------------------------------------------------- | ------------------------------- |
| `Status`   | `Todo`, `In progress`, `Requires followup`, `Waiting`, `In review`, `Production`, `Done`, `Paused` | Whose turn a card is            |
| `Priority` | `High`, `Medium`, `Low`                                                                            | Which card comes first          |
| `Project`  | One option per repository or client, plus `New Project` and `Miscellaneous`                        | Which project a card belongs to |

GitHub gives every new board its built-in fields, so the template does not list
them.

## Set up a new board from the template

1. Create a GitHub Projects board.
2. Add the three fields above as single-select fields, with exactly the option
   names the template lists. The roles find cards by these names.
3. For `Project`, create one option per repository or client in place of the
   numbered slots. Keep `New Project` and `Miscellaneous`.
4. Create one view per role, named `Developer` and `Devops`.
5. In each repository's `AGENTS.md`, write the board's URL and that repository's
   `Project` option name.

The existing example is [the DevOps board template](../roles/devops/board/board.template.json).
A role finds its board through the `AGENTS.md` of the repository it works in. It
does not read this template. The template is for the person who sets up the board.

## Export another board

```bash
python3 install.py board --url https://github.com/orgs/<org>/projects/<number> --out board.template.json
```

This reads a board's fields and views and writes a file like this one. It changes
nothing on the board. The `Project` options are replaced by numbered slots, so the
names of a team's clients stay off the board they came from.
