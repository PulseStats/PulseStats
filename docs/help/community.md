# Community and support

PulseStats is built in the open. Here is where to go for what.

| I want to... | Go to |
|---|---|
| ask a question, share a setup, show a pack I made | [**Discussions**](https://github.com/PulseStats/PulseStats/discussions) |
| report a bug | [**New issue → Bug report**](https://github.com/PulseStats/PulseStats/issues/new/choose) |
| suggest a feature | [**New issue → Feature request**](https://github.com/PulseStats/PulseStats/issues/new/choose) |
| report a security problem | **privately**, see [Security](#security) (never in a public issue) |
| fix something or add a feature | [Contributing](#contributing) |
| improve these docs | the **edit** pencil at the top of any page |

Before opening an issue, check the [FAQ](faq.md) and [Troubleshooting](troubleshooting.md): most problems with a first
install are answered there.

## A good bug report

- **What you did**, step by step, and **what you expected**.
- **What happened instead**: the exact error, and the log lines around it (`docker compose logs --tail 100 pulsestats`).
- **Versions**: PulseStats (the website's footer, or `/api/health`), SourceMod, the game, and how you installed it
  (Docker, manual, Windows).
- **Remove secrets** first: server tokens, passwords, API keys, players' IPs.

## Contributing

Contributions are welcome: code, game packs, plugins for other games, translations of the docs, and bug reports.

1. For anything bigger than a small fix, open an issue or a discussion first so we can agree on the approach.
2. Fork the repository, make a branch, and keep the change focused on one thing.
3. Run the checks: see [Development](../contributing/development.md).
4. Open a pull request that says what it changes and why. Link the issue it fixes.

The repository's [CONTRIBUTING.md](https://github.com/PulseStats/PulseStats/blob/main/CONTRIBUTING.md) has the details.

## Security

If you find a vulnerability (a way into the website, the daemon or a game server, a leak of tokens or player data),
**do not open a public issue**. Use GitHub's private reporting: the repository's **Security → Report a
vulnerability**. You get an answer as soon as possible, and credit in the fix if you want it.

## Code of conduct

Everybody taking part in the project's spaces (issues, discussions, pull requests) is expected to follow the
[Code of Conduct](https://github.com/PulseStats/PulseStats/blob/main/CODE_OF_CONDUCT.md): be respectful, assume good faith, no harassment.

## The repositories

| Repository | What is in it |
|---|---|
| [PulseStats](https://github.com/PulseStats/PulseStats) | the daemon, the website, the SourceMod plugins, the game packs and the sources of these docs (`docs/`) |
| [PulseStats-docs](https://github.com/PulseStats/PulseStats-docs) | the built documentation website, published from `docs/` (do not edit it directly) |
