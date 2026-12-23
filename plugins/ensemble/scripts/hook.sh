#!/bin/sh
# Runs `ensemble hook <event> --plugin` for the Ensemble Claude Code plugin, and
# `ensemble hook --agent codex <Event> --plugin` for the Codex one (`hook.sh codex <Event>`).
#
# The plugin's hooks fire in every project, so this stays out of the way where Ensemble isn't set up:
# no `.ensemble/` folder in the repository means exit at once, without starting Python. It never
# fails: a hook that errors would get in the agent's way, and coordination is never worth that.

agent=""
if [ "$1" = "codex" ]; then agent="$1"; shift; fi
event="$1"
start="session-start"
[ -n "$agent" ] && start="SessionStart"
args="$event --plugin"
[ -n "$agent" ] && args="--agent $agent $event --plugin"
dir="${CLAUDE_PROJECT_DIR:-$PWD}"

# The repository root: the nearest folder up from here with .ensemble/ or .git
root=""
while :; do
  if [ -d "$dir/.ensemble" ] || [ -e "$dir/.git" ]; then root="$dir"; break; fi
  parent="$(dirname "$dir")"
  [ "$parent" = "$dir" ] && break
  dir="$parent"
done
[ -n "$root" ] || exit 0

say() {  # a line for the person (not the agent), at session start only
  [ "$event" = "$start" ] && printf '{"systemMessage": "%s"}\n' "$1"
  exit 0
}

if [ ! -f "$root/.ensemble/config.json" ] && [ -z "$ENSEMBLE_SERVER" ]; then
  # A team that shares its work through git (.ensemble/team.json), which this clone hasn't joined
  [ -f "$root/.ensemble/team.json" ] && say "Ensemble: this repository's team coordinates its coding agents, and you haven't joined yet. Run /ensemble:setup (Claude Code) or ensemble join to join."
  exit 0
fi

# The install this clone recorded (ensemble up / join / install), else `ensemble` on PATH
python="$(git -C "$root" config --get ensemble.python 2>/dev/null)"
if [ -n "$python" ] && [ -x "$python" ]; then exec "$python" -m ensemble hook $args; fi
if command -v ensemble >/dev/null 2>&1; then exec ensemble hook $args; fi
say "Ensemble is set up in this repository but not installed on this machine. Run /ensemble:setup (Claude Code) or ask Codex to set up Ensemble."
