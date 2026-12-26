# Developer

A software development role. Works through the project board: reads the repository,
proposes an approach on the card, implements after the reviewer's reply, and
verifies its own work before handing over.

Install it on its own:

```bash
python3 install.py --role developer --harness copilot
python3 install.py --role developer --harness claude
```

It declares one optional capability, `dev-rules` from
[ground-creative/agent-skills](https://github.com/ground-creative/agent-skills),
which holds the role's working procedures. Installing this role installs that
directory and nothing else.

See the repository [README](../README.md) for usage, recovery and removal.
