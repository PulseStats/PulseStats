# Development

Everything about working **on** PulseStats: the code, the plugins, the website, the tests and these docs. To install
and run PulseStats you do not need any of it.

## Start here

<div class="grid cards" markdown>

-   **Set up your environment**

    ---

    Run the daemon, the website and the tests on your own machine.

    [:octicons-arrow-right-24: Development setup](development.md)

-   **Find your way in the code**

    ---

    What each folder holds and where to make a change.

    [:octicons-arrow-right-24: Project layout](layout.md)

-   **Test your change**

    ---

    Which tests cover what, and what CI checks on a pull request.

    [:octicons-arrow-right-24: Tests and CI](testing.md)

-   **Send it**

    ---

    How a contribution goes from an idea to a merged pull request.

    [:octicons-arrow-right-24: Contributing](#how-to-contribute)

</div>

## How to contribute

1. For anything bigger than a small fix, open an issue or a discussion first so the approach is agreed before you
   write it.
2. Fork the repository and branch from `main`. Keep the change about one thing.
3. Run the checks for what you touched ([Tests and CI](testing.md)).
4. Open a pull request: what it changes, why, and how you tested it. Link the issue it fixes.

Commit messages follow [Conventional Commits](https://www.conventionalcommits.org/): `fix(ze): ...`,
`feat(panel): ...`, `docs: ...`. Everybody follows the [Code of Conduct](https://github.com/PulseStats/PulseStats/blob/main/CODE_OF_CONDUCT.md).

## By area

| Area | Pages |
|---|---|
| **Game server plugins** | [Writing a game plugin](writing-a-game-plugin.md) · [Plugin API (includes)](plugin-api.md) · [Chat, hits and shots](../game-servers/chat-hits-and-shots.md) · [Plugin forks](plugin-forks.md) · [Build the plugins](building-plugins.md) |
| **Daemon** | [Game server protocol](../reference/protocol.md) · [Rules and expressions](../guides/rules.md) · [Project layout](layout.md) |
| **Website** | [The website's code](website-code.md) · [Web API](../reference/web-api.md) |
| **Documentation** | [Writing the docs](docs.md) |
