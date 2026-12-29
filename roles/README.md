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
| `version`       | for versioned packages       | Semantic `major.minor.patch` version used by update reports                   |
| `skill`         | no                           | An optional private capability; see below                                     |
| `mcp`           | no                           | An optional managed MCP server dependency; see below                          |

Harness entries are keyed `copilot` or `claude` and hold the tool names that
harness understands. Copilot may set `planning` to `separate-view` and provide
`plan_tools`; Claude uses its native plan mode and needs no extra field.

`skill` has `source` (a GitHub repository URL or a local directory), `path` (a
directory inside that source) and `ref` (branch, tag or commit). Only `path` is
fetched, and it must contain a `SKILL.md`. A role without `skill` installs without
any download beyond its own package.

`mcp` declares a managed server dependency: `source` (GitHub repository URL or
local directory), `path` (`.` for the agent-board repository root), `ref`,
`server` (harness registration name), and `role` (matching the role id). The MCP
package's own version is read at installation, not duplicated in this manifest.
The role installer stages and builds an immutable snapshot in private storage,
then registers only the selected role server for the selected harness.

Copilot uses native `${COPILOT_HOME:-~/.copilot}/mcp-config.json`; Claude uses
its agent frontmatter. Component installation never requests a token: it creates a
protected launcher and reports credential setup as pending. The Operator runs the
installed helper's `--credentials` command in their own terminal to write only the
user-only credential file; a protected launcher supplies it to MCP when it starts.
Tokens are never installer arguments, chat answers or configuration values.
`--mcp-source`, `--mcp-ref`, and `--mcp-only` are separate from the skill
source/recovery flags.

`prompt.md` is the role's instruction: what it is for, how it works, and how it
should load and follow its capability if it declares one. The installer adds
nothing to it. It only replaces these placeholders with the installed paths:

| Placeholder     | Replaced with                                                                                          | Available when            |
| --------------- | ------------------------------------------------------------------------------------------------------ | ------------------------- |
| `{{ROLE_ID}}`   | The role's `id`                                                                                        | always                    |
| `{{SKILL_DIR}}` | The private directory of the declared capability                                                       | the role declares `skill` |
| `{{HELPER}}`    | The role's installed helper, which recovers or updates the capability and checks whether it is current | the role declares `skill` |

`plan.md` holds the instructions for planning: what the role may and may not do
while planning, and the plan it should return. On Copilot it becomes the role's
`<plan_name>` entry, as the full prompt plus this text. On Claude Code the same
agent carries it, because that agent is the one the user puts into plan mode. A
role with `planning` set to `separate-view` must have `plan.md`.

## Catalog

`index.json` maps IDs to directory names. It is a lookup for `--role <id>` only.
`--package` installs a role from any location without an entry here.
