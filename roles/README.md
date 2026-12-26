# Role packages

Each immediate child directory is one independently installable role. There is no
bundle installation and no relationship between packages beyond sharing the
directory.

## Format

```text
<id>/
├── role.json
├── prompt.md
└── plan.md      only when the role plans
```

`role.json`:

| Field           | Required                     | Meaning                                                                       |
| --------------- | ---------------------------- | ----------------------------------------------------------------------------- |
| `schema`        | yes                          | `1`                                                                           |
| `id`            | yes                          | Lowercase letters, digits and hyphens; used for paths and Claude's agent name |
| `name`          | yes                          | Display name; the Copilot agent file name                                     |
| `description`   | yes                          | What the role is for                                                          |
| `argument_hint` | yes                          | Shown in the Copilot agent picker                                             |
| `harnesses`     | yes                          | One entry per supported harness; see below                                    |
| `plan_name`     | with a Copilot planning view | Name of the planning entry                                                    |
| `skill`         | no                           | An optional private capability; see below                                     |

Harness entries are keyed `copilot` or `claude` and hold the tool names that
harness understands. Copilot may set `planning` to `separate-view` and provide
`plan_tools`; Claude uses its native plan mode and needs no extra field.

`skill` has `source` (a GitHub repository URL or a local directory), `path` (a
directory inside that source) and `ref` (branch, tag or commit). Only `path` is
fetched, and it must contain a `SKILL.md`. A role without `skill` installs without
any download beyond its own package.

`prompt.md` is the role's instruction: what it is for, how it works, and how it
should load and follow its capability if it declares one. The installer adds
nothing to it. It only replaces these placeholders with the installed paths:

| Placeholder | Replaced with | Available when |
| --- | --- | --- |
| `{{ROLE_ID}}` | The role's `id` | always |
| `{{SKILL_DIR}}` | The private directory of the declared capability | the role declares `skill` |
| `{{HELPER}}` | The role's installed helper, which recovers or updates the capability and checks whether it is current | the role declares `skill` |

`plan.md` holds the instructions for planning: what the role may and may not do
while planning, and the plan it should return. On Copilot it becomes the role's
`<plan_name>` entry, as the full prompt plus this text. On Claude Code the same
agent carries it, because that agent is the one the user puts into plan mode. A
role with `planning` set to `separate-view` must have `plan.md`.

## Catalog

`index.json` maps IDs to directory names. It is a lookup for `--role <id>` only.
`--package` installs a role from any location without an entry here.
