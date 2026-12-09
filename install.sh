#!/usr/bin/env bash
set -euo pipefail
umask 077
package=$(cd -- "$(dirname -- "$0")" && pwd -P)
bin=${PREFIX:-$HOME/.local/bin}
skill=$HOME/.claude/skills/claude-as-codex-harness
state=${CODEX_HARNESS_HOME:-$HOME/.claude-as-codex-harness}
case "$#:${1:-}" in 0:|1:--dry-run) ;; *) echo 'Usage: install.sh [--dry-run]' >&2; exit 2 ;; esac

dry=${1:-}
run() {
    if [[ $dry ]]; then printf '%q ' "$@"; printf '\n'; else "$@"; fi
}
sources=() links=()
plan_link() {
    if [[ -L $2 && $2 -ef $1 ]]; then return; fi
    if [[ -e $2 || -L $2 ]]; then echo "Already in use: $2" >&2; exit 1; fi
    sources+=("$1")
    links+=("$2")
}
for source in "$package"/bin/*; do plan_link "$source" "$bin/${source##*/}"; done
plan_link "$package/skill/SKILL.md" "$skill/SKILL.md"
run mkdir -p -- "$bin" "$skill" "$state"/{runs,mailbox,autopilot}
for i in "${!links[@]}"; do run ln -sT -- "${sources[i]}" "${links[i]}"; done
printf 'Optional user crontab entry:\n@reboot env CODEX_HARNESS_HOME=%q AUTOPILOT_HOME=%q %q start\n' \
    "$state" "${AUTOPILOT_HOME:-$state/autopilot}" "$bin/autopilot"
