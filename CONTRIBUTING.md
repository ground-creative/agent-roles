# Contributing

## Installation model

One role is one independent installation. Never make installing Developer imply
installing Devops, or make either role install unrelated skills from the source
catalog. The source repository's generic all-skill installer is not used.

Keep operational policy in the selected skill. Role wrappers own private loading,
selective recovery, host tools, planning and reporting integration. A role has one
canonical prompt; Copilot planning is a generated view, while Claude uses the same
role with native plan mode.

## Changes

Run before committing:

```bash
python3 -m unittest discover -s tests -v
python3 -m compileall -q install.py tests
python3 install.py --help
```

Tests must use temporary directories and synthetic/local fixtures. Never test
against real boards, production hosts, private credentials or the developer's
actual agent installation. Never add downloaded skills to this repository.

When adding a role, prove selective installation and removal for that role alone,
correct skill reference closure, host frontmatter, no discovery-path leakage and
the documented planning boundary. Do not introduce blanket permission bypasses.
