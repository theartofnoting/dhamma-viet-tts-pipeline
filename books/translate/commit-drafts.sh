#!/usr/bin/env bash
# Commits whatever translate-drafts.ts changed under books/drafts.
set -euo pipefail
git config user.name "dhamma-pipeline-bot"
git config user.email "dhamma-pipeline-bot@users.noreply.github.com"
git add books/drafts
git diff --cached --quiet && exit 0
git commit -m "chore(book): update Vietnamese translation drafts"
git pull --rebase
git push
