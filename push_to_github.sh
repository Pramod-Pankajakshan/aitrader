#!/usr/bin/env bash
# push_to_github.sh -- safety-check, commit and push this folder to a NEW GitHub repo.
#
# Usage (from this folder):
#   bash push_to_github.sh                 # creates PRIVATE repo "aitrader"
#   bash push_to_github.sh aitrader public # creates PUBLIC repo
#
# Recommended: run it private first, look at the repo on github.com, then make it
# public in Settings -> General -> Danger Zone.
#
# This script NEVER puts a token in a URL. Authenticate with `gh auth login`
# (or your Mac keychain / SSH). It does not touch any other repo.
set -euo pipefail

REPO_NAME="${1:-aitrader}"
VISIBILITY="${2:-private}"          # private | public
cd "$(dirname "${BASH_SOURCE[0]}")"

red()   { printf '\033[31m%s\033[0m\n' "$*"; }
green() { printf '\033[32m%s\033[0m\n' "$*"; }
FAIL=0

echo "== 1. Cleaning junk"
find . -name ".DS_Store" -not -path "./.git/*" -delete 2>/dev/null || true
find . -name "__pycache__" -type d -not -path "./.git/*" -prune -exec rm -rf {} + 2>/dev/null || true

echo "== 2. Secret scan (must be clean)"
PATTERN='ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AIza[A-Za-z0-9_-]{30,}|AQ\.Ab[A-Za-z0-9_-]{20,}|AKIA[A-Z0-9]{16}|sk-[A-Za-z0-9]{20,}|xox[bp]-[A-Za-z0-9-]{10,}|-----BEGIN [A-Z ]*PRIVATE KEY-----'
if grep -rIlE "$PATTERN" . --exclude-dir=.git --exclude=push_to_github.sh 2>/dev/null; then
  red "FOUND secret-looking strings in the files listed above. Fix them and re-run."; FAIL=1
else
  green "   no key/token patterns found"
fi

echo "== 3. Files that must be empty or absent"
for f in trading.keystore keystore/trading.keystore config.json rag/rag_config.json \
         llm/rag_config.json llm/rag/rag_config.json analyze/github_setup.py; do
  if [ -s "$f" ]; then red "   NOT EMPTY: $f"; FAIL=1; fi
done
if find . -name "*.keystore" -size +0 -not -path "./.git/*" | grep -q .; then
  red "   non-empty *.keystore file found"; FAIL=1
fi
[ "$FAIL" -eq 0 ] && green "   ok"

echo "== 4. Large files (>50 MB would be rejected by GitHub)"
BIG=$(find . -type f -size +50M -not -path "./.git/*" || true)
if [ -n "$BIG" ]; then red "$BIG"; FAIL=1; else green "   none"; fi

if [ "$FAIL" -ne 0 ]; then
  red "Safety checks failed -- nothing was committed or pushed."; exit 1
fi

echo "== 5. Git commit"
if [ -d .git ]; then
  echo "   .git already exists -- using it (check 'git log' for old history before pushing!)"
else
  git init -b main >/dev/null
fi
git add -A
echo "   files to commit: $(git diff --cached --name-only | wc -l | tr -d ' ')"
echo "   commit author : $(git config user.name || echo '(unset)') <$(git config user.email || echo '(unset)')>"
echo "   (change with: git config user.email 'ID+USERNAME@users.noreply.github.com')"
git commit -m "Initial public release: AI Trader (SimpleBot v5.5.0)" >/dev/null || echo "   nothing new to commit"

echo "== 6. Create repo and push ($VISIBILITY)"
if command -v gh >/dev/null 2>&1; then
  gh auth status >/dev/null 2>&1 || { red "Run 'gh auth login' first, then re-run this script."; exit 1; }
  gh repo create "$REPO_NAME" "--$VISIBILITY" --source=. --remote=origin --push
  green "Done. Open: $(gh repo view --json url -q .url)"
else
  red "GitHub CLI (gh) not installed. Either: brew install gh && gh auth login, then re-run,"
  echo "or create an EMPTY repo named '$REPO_NAME' on github.com, then run:"
  echo "   git remote add origin https://github.com/<your-username>/$REPO_NAME.git"
  echo "   git push -u origin main      # sign in via browser/keychain; never paste a token into the URL"
fi
