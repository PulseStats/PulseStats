# Contributing to PulseStats

Thanks for helping! This file is the short version; the docs have the rest:
[Community and support](https://pulsestats.github.io/PulseStats-docs/help/community/) and [Development](https://pulsestats.github.io/PulseStats-docs/contributing/development/).

## Questions and ideas

- **Questions, setups, packs to share**: [Discussions](https://github.com/PulseStats/PulseStats/discussions).
- **Bugs and feature requests**: [issues](https://github.com/PulseStats/PulseStats/issues/new/choose), with the templates.
- **Security problems**: never in public, see [SECURITY.md](SECURITY.md).

## Making a change

1. For anything bigger than a small fix, open an issue or a discussion first.
2. Fork, branch from `main`, keep the change focused on one thing.
3. Run the checks for what you touched:

   ```bash
   pip install -r requirements.txt -r requirements-dev.txt
   ruff check .
   python -m pytest tests/test_<what you changed>.py     # the whole suite is slow: run the files you touched
   cd web && npm ci && npm run build                     # the website
   mkdocs build --strict                                 # the docs (pip install -r docs/requirements.txt)
   ```

   SourceMod plugins: compile them with `spcomp -E` (a warning is an error), see
   [Building the plugins](https://pulsestats.github.io/PulseStats-docs/contributing/building-plugins/).
4. Open a pull request: what it changes, why, how you tested it. Link the issue.

## Conventions

- **Commits**: [Conventional Commits](https://www.conventionalcommits.org/) style, as in the history:
  `fix(ze): ...`, `feat(panel): ...`, `docs: ...`.
- **Database changes**: never edit an existing table in `schema.sql`; add a numbered file in `migrations/`.
- **Game packs**: every `games/*.json` must pass `python tools/import_pack_to_defaults.py --pack <file> --dry-run`.
- **Forked plugins** (BossHP, TopDefenders, TopInfectors): mark every line you add with `// PulseStats`, see
  [Plugin forks](https://pulsestats.github.io/PulseStats-docs/contributing/plugin-forks/).
- **Docs**: the sources are in `docs/`. Add new pages to `nav:` in `mkdocs.yml`.

By contributing you agree that your contribution is published under the project's licence, and you follow the
[Code of Conduct](CODE_OF_CONDUCT.md).
