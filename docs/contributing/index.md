# Contributing

| Page | |
|---|---|
| [Development](development.md) | Running the tests, linting, CI, the repository layout. |
| [Building the plugins](building-plugins.md) | Compiling the SourceMod plugins and their includes. |
| [Writing a game plugin](writing-a-game-plugin.md) | Supporting another game. |
| [The website's code](https://github.com/Dolly132/PulseStats-Dev/blob/main/web/README.md) | How the panel is organised (React + TypeScript + Vite). |
| [Plugin forks](https://github.com/Dolly132/PulseStats-Dev/blob/main/sourcemod/scripting/FORKS.md) | BossHP, TopDefenders, TopInfectors: what we changed and from which commits. |

## The documentation

This site is built from the `docs/` folder with [MkDocs](https://www.mkdocs.org/) and
[Material for MkDocs](https://squidfunk.github.io/mkdocs-material/). To preview your changes:

```bash
pip install -r docs/requirements.txt
mkdocs serve                 # http://127.0.0.1:8000, reloads on save
mkdocs build --strict        # what CI runs: a broken link fails it
```

Every page is plain Markdown, so it also reads fine on GitHub. Add a new page to `nav:` in `mkdocs.yml`.
