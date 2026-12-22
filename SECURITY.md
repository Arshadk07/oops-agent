# Security

`oops` runs inside your coding agent's hooks and writes copies of your project to `~/.local/state/oops-agent/`. If you find a way to make it lose or overwrite your work, write outside the project, copy secrets it should skip, or break the agent, please report it privately through GitHub's **Report a vulnerability** button on the repository's Security tab rather than in a public issue.

There is no bug bounty. You'll get a reply within a week.

Copies made by `oops protect` are stored unencrypted by design, and `oops guard` is a short list, not a sandbox: a command it does not ask about is a bug report, not a vulnerability. On Windows the store is `%LOCALAPPDATA%\oops-agent`.
