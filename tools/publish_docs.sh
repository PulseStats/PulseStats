#!/usr/bin/env bash
# Build the documentation site (mkdocs.yml, docs/) and publish it to https://dolly132.github.io/PulseStats-docs/.
#
# GitHub Pages is not available on this private repository, so the BUILT site is pushed to the public repository
# Dolly132/PulseStats-docs, whose Pages serves its main branch. Only the generated HTML goes there, never the source.
#   pip install -r docs/requirements.txt
#   tools/publish_docs.sh
set -euo pipefail
cd "$(dirname "$0")/.."

out="$(mktemp -d)"
NO_MKDOCS_2_WARNING=1 mkdocs build --strict -d "$out"
touch "$out/.nojekyll"                     # serve the files as they are (no Jekyll pass over them)

cd "$out"
git init -q -b main
git add -A
git -c core.autocrlf=false commit -q -m "docs: publish $(git -C "$OLDPWD" rev-parse --short HEAD)"
git push -q --force https://github.com/Dolly132/PulseStats-docs.git main
echo "Published: https://dolly132.github.io/PulseStats-docs/ (GitHub takes a minute to update it)"
