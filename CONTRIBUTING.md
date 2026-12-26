# Contributing

## Model

`install.py` is a generic runtime. It must not name a role, a capability, a board
or a repository other than this one's own catalog. Role specifics belong in a
package under `roles/`, or in whatever external package is passed with
`--package`.

One role is one independent installation. Installing one role never installs
another role, or any capability beyond the one directory it declares.

## Adding a role

Create `roles/<id>/role.json` and `roles/<id>/prompt.md` as described in
[roles/README.md](roles/README.md), add a line to `roles/index.json`, and give the
package its own README. Do not add a test that depends on your role unless it
checks something the generic tests do not already cover.

## Before committing

```bash
python3 -m unittest discover -s tests -v
python3 -m compileall -q install.py tests
```

Tests use temporary packages, sources and homes. Never test against real agent
folders, boards, hosts or credentials, and never add downloaded capabilities to
this repository.
