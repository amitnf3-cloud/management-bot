#!/usr/bin/env bash
# Emergency rollback on the server.
#
#   rollback.sh            go back to the commit that ran before the last update
#   rollback.sh <commit>   go to a specific commit
#   rollback.sh --resume   turn automatic updates back on
#
# A rollback pauses automatic updates, otherwise the server would pull the
# bad commit again a minute later. The clean fix is to revert the change on
# GitHub and then run "rollback.sh --resume".

set -euo pipefail

main() {
  APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  STATE_DIR="$APP_DIR/.deploy"
  VENV="$APP_DIR/.venv"
  # shellcheck source=deploy/config.sh
  source "$APP_DIR/deploy/config.sh"
  mkdir -p "$STATE_DIR"
  cd "$APP_DIR"

  if [[ "${1:-}" == "--resume" ]]; then
    rm -f "$STATE_DIR/paused"
    echo "Automatic updates are on again. The server will move to the latest $BRANCH within a minute."
    exit 0
  fi

  exec 9>"$STATE_DIR/lock"
  flock 9

  local target="${1:-}"
  if [[ -z "$target" ]]; then
    if [[ ! -f "$STATE_DIR/previous" ]]; then
      echo "No previous version recorded. Pass a commit: rollback.sh <commit>" >&2
      exit 1
    fi
    target="$(cat "$STATE_DIR/previous")"
  fi
  target="$(git rev-parse --verify "$target^{commit}")"

  local current
  current="$(git rev-parse HEAD)"
  touch "$STATE_DIR/paused"
  echo "Rolling back from ${current:0:7} to ${target:0:7}. Automatic updates are paused."

  git checkout --quiet --force --detach "$target"
  if ! git diff --quiet "$current" "$target" -- requirements.txt; then
    "$VENV/bin/pip" install --quiet --disable-pip-version-check -r requirements.txt
  fi
  for svc in $SERVICES; do
    sudo systemctl restart "$svc"
  done
  echo "$current" >"$STATE_DIR/previous"
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) manual-rollback $target $(git log -1 --format=%s "$target")" >>"$STATE_DIR/history.log"

  sleep 5
  for svc in $SERVICES; do
    systemctl --no-pager --lines=0 status "$svc" || true
  done
  echo
  echo "When the fix is on GitHub, turn updates back on with:"
  echo "  $APP_DIR/deploy/rollback.sh --resume"
}

main "$@"
exit
