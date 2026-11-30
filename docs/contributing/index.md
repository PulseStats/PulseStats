# Contributing

| Page | |
|---|---|
| [Development](development.md) | Running the tests, linting, CI, the repository layout. |
| [Building the plugins](building-plugins.md) | Compiling the SourceMod plugins and their includes. |
| [Writing a game plugin](writing-a-game-plugin.md) | Supporting another game. |
| [The website's code](website-code.md) | How the panel is organised (React + TypeScript + Vite). |
| [Plugin API (includes)](plugin-api.md) | `pulsestats.inc` and `pulsestats_game.inc`, the natives and helpers a plugin uses. |
| [Plugin forks](plugin-forks.md) | BossHP, TopDefenders, TopInfectors: what we changed and from which commits. |

## The documentation

This site is built from the `docs/` folder with [MkDocs](https://www.mkdocs.org/) and
[Material for MkDocs](https://squidfunk.github.io/mkdocs-material/). To preview your changes:

```bash
pip install -r docs/requirements.txt
mkdocs serve                 # http://127.0.0.1:8000, reloads on save
mkdocs build --strict        # what CI runs: a broken link fails it
```

Every page is plain Markdown, so it also reads fine on GitHub. Add a new page to `nav:` in `mkdocs.yml`.

The site is published from its own repository, [PulseStats-docs](https://github.com/PulseStats/PulseStats-docs),
which GitHub Pages serves at <https://pulsestats.github.io/PulseStats-docs/>. `tools/publish_docs.sh` builds the site
and pushes the generated HTML there: run it after changing `docs/`.
