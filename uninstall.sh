#!/usr/bin/env bash
set -euo pipefail
package=$(cd -- "$(dirname -- "$0")" && pwd -P)
bin=${PREFIX:-$HOME/.local/bin}
skill=$HOME/.claude/skills/claude-as-codex-harness
state=${CODEX_HARNESS_HOME:-$HOME/.claude-as-codex-harness}
case "$#:${1:-}" in 0:|1:--purge) ;; *) echo 'Usage: uninstall.sh [--purge]' >&2; exit 2 ;; esac

unlink_ours() {
    if [[ -L $2 && $2 -ef $1 ]]; then rm -- "$2"; fi
}
for source in "$package"/bin/*; do unlink_ours "$source" "$bin/${source##*/}"; done
unlink_ours "$package/skill/SKILL.md" "$skill/SKILL.md"

if [[ ${1:-} == --purge && -d $state ]]; then
    resolved=$(cd -- "$state" && pwd -P)
    if [[ $resolved == / || $resolved == /tmp || $resolved == /private/tmp || $HOME/ == "$resolved/"* || $package/ == "$resolved/"* ]]; then
        echo "Refusing to purge $resolved" >&2; exit 1
    fi
    rm -rf -- "$state"
fi
