#!/usr/bin/env bash
# Push to the GitHub origin using a token read from a file.
#
# Why a file: this machine's git defaults to GitLab, and putting a GitHub PAT
# into the keychain or the remote URL would leak it into config/history. The
# token stays in one file outside the repository; this script feeds it to git
# through a throwaway GIT_ASKPASS helper and removes that helper afterwards.
#
# Setup (once):
#   mkdir -p ~/.config/xclip-deck
#   printf '%s' 'github_pat_xxx' > ~/.config/xclip-deck/github-token
#   chmod 600 ~/.config/xclip-deck/github-token
#
# The token needs "Contents: Read and write" (and "Workflows: Read and write"
# when the push touches .github/workflows/).
#
# Usage:
#   tools/push_github.sh                 # push main
#   tools/push_github.sh main v1.0.1     # push main and a tag
#   GITHUB_TOKEN_FILE=/path/to/token tools/push_github.sh

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TOKEN_FILE="${GITHUB_TOKEN_FILE:-$HOME/.config/xclip-deck/github-token}"

if [ ! -r "$TOKEN_FILE" ]; then
    echo "error: token file not readable: $TOKEN_FILE" >&2
    echo "create it with:" >&2
    echo "  mkdir -p \"$(dirname "$TOKEN_FILE")\"" >&2
    echo "  printf '%s' 'github_pat_xxx' > \"$TOKEN_FILE\" && chmod 600 \"$TOKEN_FILE\"" >&2
    exit 1
fi
if [ -z "$(tr -d '[:space:]' < "$TOKEN_FILE")" ]; then
    echo "error: token file is empty: $TOKEN_FILE" >&2
    exit 1
fi

askpass="$(mktemp "${TMPDIR:-/tmp}/xclip-deck-askpass.XXXXXX")"
cleanup() { rm -f "$askpass"; }
trap cleanup EXIT INT TERM

cat > "$askpass" <<'ASKPASS'
#!/bin/sh
case "$1" in
    *sername*) printf '%s\n' "x-access-token" ;;
    *assword*) cat "$XCLIP_DECK_TOKEN_FILE" ;;
    *) printf '\n' ;;
esac
ASKPASS
chmod 700 "$askpass"

export XCLIP_DECK_TOKEN_FILE="$TOKEN_FILE"
export GIT_ASKPASS="$askpass"
export GIT_TERMINAL_PROMPT=0

cd "$ROOT"
if [ "$#" -eq 0 ]; then
    set -- main
fi
echo "pushing to origin: $*"
git push origin "$@"
