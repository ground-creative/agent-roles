# Devops

An operations role. Deploys, verifies, reviews and audits what the team ships, and
reports on the board. It does not write product code.

Install it on its own:

```bash
python3 install.py --role devops --harness copilot
python3 install.py --role devops --harness claude
```

It declares one optional capability, `devops-rules` from
[ground-creative/agent-skills](https://github.com/ground-creative/agent-skills),
which holds the role's working procedures. Installing this role installs that
directory and nothing else.

See the repository [README](../README.md) for usage, recovery and removal.
