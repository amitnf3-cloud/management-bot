#!/usr/bin/env bash
# Pull-based auto deploy. Runs on the server every minute from a systemd timer.
#
# If origin/$BRANCH has a new commit:
#   1. check it out, install requirements if they changed, compile all Python
#   2. restart the services and check they stay up
#   3. if anything fails, go back to the previous commit automatically
#
# Everything sits inside main() so bash reads the whole file before running.
# That matters because this script updates its own file during the checkout.

set -euo pipefail

main() {
  APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  STATE_DIR="$APP_DIR/.deploy"
  VENV="$APP_DIR/.venv"
  # shellcheck source=deploy/config.sh
  source "$APP_DIR/deploy/config.sh"
  mkdir -p "$STATE_DIR"

  # Only one run at a time.
  exec 9>"$STATE_DIR/lock"
  flock -n 9 || exit 0

  cd "$APP_DIR"

  if [[ -f "$STATE_DIR/paused" ]]; then
    exit 0
  fi

  git fetch --quiet origin "$BRANCH"
  local current target
  current="$(git rev-parse HEAD)"
  target="$(git rev-parse FETCH_HEAD)"

  [[ "$current" == "$target" ]] && exit 0

  # A commit that already failed is skipped until a newer one arrives.
  if [[ -f "$STATE_DIR/failed" ]] && [[ "$(cat "$STATE_DIR/failed")" == "$target" ]]; then
    exit 0
  fi

  log "deploying ${target:0:7} (was ${current:0:7})"
  echo "$current" >"$STATE_DIR/previous"

  if switch_to "$target" "$current"; then
    rm -f "$STATE_DIR/failed"
    record "ok" "$target"
    notify "✅ הבוט עודכן לגרסה ${target:0:7}: $(git log -1 --format=%s "$target")"
  else
    log "deploy of ${target:0:7} failed, rolling back to ${current:0:7}"
    echo "$target" >"$STATE_DIR/failed"
    record "failed" "$target"
    if switch_to "$current" "$target"; then
      record "rolled-back" "$current"
      notify "⚠️ העדכון לגרסה ${target:0:7} נכשל. הבוט חזר אוטומטית לגרסה ${current:0:7}."
    else
      record "rollback-failed" "$current"
      notify "🛑 העדכון נכשל וגם החזרה לגרסה הקודמת נכשלה. צריך להיכנס לשרת."
      exit 1
    fi
  fi
}

# switch_to <commit> <commit we are leaving>
switch_to() {
  local to="$1" from="$2"
  git checkout --quiet --force --detach "$to" || return 1

  if ! git diff --quiet "$from" "$to" -- requirements.txt || [[ ! -x "$VENV/bin/python" ]]; then
    log "installing requirements"
    "$VENV/bin/pip" install --quiet --disable-pip-version-check -r requirements.txt || return 1
  fi

  log "compiling"
  "$VENV/bin/python" -m compileall -q -x '/\.venv/' . >/dev/null || return 1

  # מיגרציות האפליקציה: מוסיפות בלבד ובטוחות להרצה חוזרת, אז מריצים בכל עדכון
  if [[ -f scripts/run_app_migrations.py && " ${SERVICES} " == *" management-webapp "* ]]; then
    log "running app migrations"
    "$VENV/bin/python" scripts/run_app_migrations.py >/dev/null || return 1
  fi

  restart_and_check
}

restart_and_check() {
  local svc before after
  declare -A restarts
  for svc in $SERVICES; do
    sudo systemctl restart "$svc" || return 1
  done

  # Count taken right after the restart. With RestartSec=5 a crash cannot be
  # counted this early, and a manual restart may reset the counter.
  for svc in $SERVICES; do
    restarts[$svc]="$(systemctl show -p NRestarts --value "$svc" 2>/dev/null || echo 0)"
  done

  sleep "$HEALTH_WAIT"

  for svc in $SERVICES; do
    if ! systemctl is-active --quiet "$svc"; then
      log "$svc is not running"
      return 1
    fi
    # Restart=always hides crashes, so also check that it did not restart by itself.
    before="${restarts[$svc]}"
    after="$(systemctl show -p NRestarts --value "$svc" 2>/dev/null || echo 0)"
    if [[ "$after" != "$before" ]]; then
      log "$svc restarted by itself after the update ($before -> $after)"
      return 1
    fi
  done
  return 0
}

log() {
  echo "[deploy] $*"
}

record() {
  echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) $1 $2 $(git log -1 --format=%s "$2" 2>/dev/null)" >>"$STATE_DIR/history.log"
}

# Optional Telegram message. Set DEPLOY_NOTIFY_CHAT_ID in .env to turn it on.
notify() {
  local token chat
  token="$(env_value BOT_TOKEN)"
  chat="$(env_value DEPLOY_NOTIFY_CHAT_ID)"
  [[ -z "$token" || -z "$chat" ]] && return 0
  curl -s -o /dev/null --max-time 10 \
    "https://api.telegram.org/bot${token}/sendMessage" \
    --data-urlencode "chat_id=${chat}" \
    --data-urlencode "text=$1" || true
}

env_value() {
  [[ -f "$APP_DIR/.env" ]] || return 0
  grep -E "^$1=" "$APP_DIR/.env" | tail -n1 | cut -d= -f2- | tr -d '"'"'"'\r' || true
}

main "$@"
exit
