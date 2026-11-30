#!/usr/bin/env bash
# Build the documentation site (mkdocs.yml, docs/) and publish it to https://pulsestats.github.io/PulseStats-docs/.
#
# The BUILT site lives in its own repository, PulseStats/PulseStats-docs, whose GitHub Pages serves its main branch.
# Only the generated HTML goes there: the Markdown sources stay in docs/ here.
#   pip install -r docs/requirements.txt
#   tools/publish_docs.sh
set -euo pipefail
cd "$(dirname "$0")/.."

out="$(mktemp -d)"
NO_MKDOCS_2_WARNING=1 mkdocs build --strict -d "$out"
touch "$out/.nojekyll"                     # serve the files as they are (no Jekyll pass over them)
cat > "$out/README.md" <<'EOF'
# PulseStats documentation (built site)

This repository is the **generated** documentation website of [PulseStats](https://github.com/PulseStats/PulseStats),
served by GitHub Pages at **https://pulsestats.github.io/PulseStats-docs/**.

Do not edit it here: every publish replaces it. The sources are the Markdown files in the
[`docs/` folder of PulseStats](https://github.com/PulseStats/PulseStats/tree/main/docs); edit them there (or use
the pencil at the top of any page), and `tools/publish_docs.sh` publishes the result.
EOF

cd "$out"
git init -q -b main
git add -A
git -c core.autocrlf=false commit -q -m "docs: publish $(git -C "$OLDPWD" rev-parse --short HEAD)"
git push -q --force https://github.com/PulseStats/PulseStats-docs.git main
echo "Published: https://pulsestats.github.io/PulseStats-docs/ (GitHub takes a minute to update it)"
