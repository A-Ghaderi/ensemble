#!/bin/sh
# Install the `ensemble` command (with the local server and the MCP server):
#
#   curl -fsSL https://raw.githubusercontent.com/A-Ghaderi/ensemble/main/install.sh | sh
#
# Uses uv or pipx when you have one; otherwise Python 3.10+ and a private virtualenv in
# ~/.local/share/ensemble. Nothing is installed system-wide and nothing else is downloaded.
# Settings (environment variables):
#   ENSEMBLE_SOURCE   where from: "github" (default: the latest release), "pypi", or a pip requirement
#                     path/URL, such as git+https://github.com/A-Ghaderi/ensemble@dev
#   ENSEMBLE_EXTRAS   extras to install (default "server,mcp"; add ",semantic" for the Claude API judge)
set -eu

REPO="https://github.com/A-Ghaderi/ensemble"
SOURCE="${ENSEMBLE_SOURCE:-github}"
EXTRAS="${ENSEMBLE_EXTRAS:-server,mcp}"
DATA="${XDG_DATA_HOME:-$HOME/.local/share}/ensemble"
BIN="${ENSEMBLE_BIN_DIR:-$HOME/.local/bin}"

say() { printf '%s\n' "$*"; }
fail() { printf 'ensemble install: %s\n' "$*" >&2; exit 1; }

command -v git >/dev/null 2>&1 || fail "git is required (Ensemble coordinates git repositories)"

case "$SOURCE" in
  pypi) SPEC="ensemble-agents[$EXTRAS]" ;;
  github)
    # the newest vX.Y.Z tag, never the main branch: main may hold work that isn't released
    TAG="$(git ls-remote --tags --refs --sort=-v:refname "$REPO" 'v*' </dev/null |
      grep -oE 'v[0-9]+[.][0-9]+[.][0-9]+$' | head -n 1)" || TAG=""
    [ -n "$TAG" ] || fail "could not read the latest release from $REPO (is it reachable from here?)"
    SPEC="ensemble-agents[$EXTRAS] @ git+$REPO@$TAG"
    ;;
  *) SPEC="ensemble-agents[$EXTRAS] @ $SOURCE" ;;
esac

if command -v uv >/dev/null 2>&1; then
  say "Installing with uv: $SPEC"
  uv tool install --force --quiet "$SPEC"
  how="uv"
elif command -v pipx >/dev/null 2>&1; then
  say "Installing with pipx: $SPEC"
  # pipx won't change an existing install whose Python is in a group-writable folder (python.org's on a Mac)
  pipx install --force "$SPEC" >/dev/null ||
    { pipx uninstall ensemble-agents >/dev/null && pipx install "$SPEC" >/dev/null; } ||
    fail "pipx could not install $SPEC"
  how="pipx"
else
  PY=""
  for candidate in python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$candidate" >/dev/null 2>&1 &&
      "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
      PY="$candidate"
      break
    fi
  done
  [ -n "$PY" ] || fail "needs Python 3.10 or newer, or uv (https://docs.astral.sh/uv/) which brings its own"
  say "Installing into $DATA/venv with $PY: $SPEC"
  "$PY" -m venv --clear "$DATA/venv" || fail "could not create a virtualenv (Debian/Ubuntu: apt install python3-venv)"
  "$DATA/venv/bin/python" -m pip install --quiet --upgrade pip
  "$DATA/venv/bin/python" -m pip install --quiet "$SPEC"
  mkdir -p "$BIN"
  ln -sf "$DATA/venv/bin/ensemble" "$BIN/ensemble"
  how="venv"
fi

if command -v ensemble >/dev/null 2>&1; then
  say "Installed: $(ensemble --version)"
  say "Next, in your repository:  ensemble up"
else
  say "Installed, but the ensemble command is not on your PATH yet."
  case "$how" in
    uv) say "Run: uv tool update-shell   (then open a new terminal)" ;;
    pipx) say "Run: pipx ensurepath   (then open a new terminal)" ;;
    *)
      case "${SHELL:-}" in
        */zsh) rc="~/.zshrc" ;;
        */bash) rc="~/.bashrc" ;;
        *) rc="~/.profile" ;;
      esac
      say "Add it to your PATH:  echo 'export PATH=\"$BIN:\$PATH\"' >> $rc   (then open a new terminal)" ;;
  esac
  say "Then, in your repository:  ensemble up"
fi
