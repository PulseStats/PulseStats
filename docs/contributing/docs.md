# Writing the docs

This site is built from the `docs/` folder with [MkDocs](https://www.mkdocs.org/) and
[Material for MkDocs](https://squidfunk.github.io/mkdocs-material/).

## Preview

```bash
pip install -r docs/requirements.txt
mkdocs serve                 # http://127.0.0.1:8000, reloads on save
```

## Rules of thumb

- **Say what to click, then explain.** A page about doing something starts with the steps.
- **Plain words first.** Put the technical detail on a Reference page and link to it.
- **One page, one topic.** Add a new page to `nav:` in `mkdocs.yml`; its `# Title` should match its menu name.
- **Only what is true today.** Do not document a download, a button or a command that does not exist yet.
- **Check links**: `mkdocs build --strict` fails on a broken link or anchor.

Some pages are pulled from files elsewhere in the repository when the site is built: *The website's code* is
`web/README.md`, and *Plugin API* shows the two include files.
Edit those files, not the pages.

**The pages of the game packs** (`docs/packs/<pack>.md`) are written by `python tools/pack_docs.py` from `games/*.json`: every
config key, formula, stat, event and award, with the descriptions the pack gives them. Run it after changing a pack and commit
the pages with it; `tests/test_pack_docs.py` fails when one is out of date. The three pages that explain them (`index.md`,
`configuration.md`, `formulas.md`) are written by hand.

The look is `docs/stylesheets/extra.css`, and the home page is `docs/overrides/home.html`.

## Publish

The site lives in its own repository, [PulseStats-docs](https://github.com/PulseStats/PulseStats-docs), served by
GitHub Pages at <https://pulsestats.github.io/PulseStats-docs/>. After a change is merged:

```bash
tools/publish_docs.sh
```

builds the site and pushes the generated HTML there; GitHub updates it within a minute.
