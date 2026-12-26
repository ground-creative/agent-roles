# Role packages

Each immediate child directory is one independently installable role. There is no
bundle installation and no relationship between packages beyond sharing the
directory.

## Format

```text
<id>/
├── role.json
└── prompt.md
```

`role.json`:

| Field | Required | Meaning |
| --- | --- | --- |
| `schema` | yes | `1` |
| `id` | yes | Lowercase letters, digits and hyphens; used for paths and Claude's agent name |
| `name` | yes | Display name; the Copilot agent file name |
| `description` | yes | What the role is for |
| `argument_hint` | yes | Shown in the Copilot agent picker |
| `harnesses` | yes | One entry per supported harness; see below |
| `plan_name` | with a Copilot planning view | Name of the planning entry |
| `skill` | no | An optional private capability; see below |

Harness entries are keyed `copilot` or `claude` and hold the tool names that
harness understands. Copilot may set `planning` to `separate-view` and provide
`plan_tools`; Claude uses its native plan mode and needs no extra field.

`skill` has `source` (a GitHub repository URL or a local directory), `path` (a
directory inside that source) and `ref` (branch, tag or commit). Only `path` is
fetched, and it must contain a `SKILL.md`. A role without `skill` installs without
any download beyond its own package.

`prompt.md` is the role's own instruction text. The installer adds harness
planning text and, when a `skill` is declared, the capability-loading and recovery
instructions. Keep role-specific procedure in the prompt or the capability; the
installer stays generic.

## Catalog

`index.json` maps IDs to directory names. It is a lookup for `--role <id>` only.
`--package` installs a role from any location without an entry here.
