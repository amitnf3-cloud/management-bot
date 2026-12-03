#!/usr/bin/env bash
# One-time setup of automatic updates on the server. Run as ec2-user.
#
#   server-setup.sh prepare   install packages, copy .env, compare with the running code. Changes nothing that runs.
#   server-setup.sh switch    point the bot at this checkout and turn on automatic updates
#   server-setup.sh undo      go back to the old setup exactly as it was
#   server-setup.sh status    show what is running and the last updates

set -euo pipefail

main() {
  APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  STATE_DIR="$APP_DIR/.deploy"
  VENV="$APP_DIR/.venv"
  # shellcheck source=deploy/config.sh
  source "$APP_DIR/deploy/config.sh"
  BOT_SERVICE="${SERVICES%% *}"
  RUN_USER="$(id -un)"
  mkdir -p "$STATE_DIR"

  if [[ "$RUN_USER" == "root" ]]; then
    echo "Run this as ec2-user, not root:  sudo su - ec2-user" >&2
    exit 1
  fi

  case "${1:-}" in
    prepare) prepare ;;
    switch) switch ;;
    undo) undo ;;
    status) status ;;
    *) sed -n '2,8p' "${BASH_SOURCE[0]}"; exit 1 ;;
  esac
}

# Path of the python the bot runs with today, and its working directory.
old_python() {
  systemctl show -p ExecStart --value "$BOT_SERVICE" | sed -n 's/.*path=\([^ ;]*\).*/\1/p' | head -n1
}
# The folder that holds bot/ and .env today: two levels above main.py in ExecStart.
old_dir() {
  local main_py
  main_py="$(systemctl show -p ExecStart --value "$BOT_SERVICE" | grep -o '[^ ;]*main\.py' | head -n1)"
  if [[ -n "$main_py" && "$main_py" == /* ]]; then
    dirname "$(dirname "$main_py")"
  else
    echo "$HOME"
  fi
}

prepare() {
  echo "== Current service"
  systemctl cat "$BOT_SERVICE" || { echo "Service $BOT_SERVICE not found" >&2; exit 1; }

  local py dir
  py="$(old_python)"
  dir="$(old_dir)"
  [[ -z "$dir" || "$dir" == "$APP_DIR" ]] && dir="$HOME"
  [[ -z "$py" || "$py" == "$VENV/bin/python" ]] && py="$(command -v python3)"
  echo
  echo "== Old code folder: $dir"
  echo "== Python: $py ($("$py" --version 2>&1))"

  if [[ ! -f "$APP_DIR/.env" ]]; then
    if [[ -f "$dir/.env" ]]; then
      cp "$dir/.env" "$APP_DIR/.env"
      echo "== Copied .env from $dir"
    else
      echo "!! No .env found in $dir. Copy it to $APP_DIR/.env and run prepare again." >&2
      exit 1
    fi
  fi
  chmod 600 "$APP_DIR/.env"

  if [[ ! -x "$VENV/bin/python" ]]; then
    echo "== Creating virtual environment"
    "$py" -m venv "$VENV"
  fi
  echo "== Installing requirements"
  "$VENV/bin/pip" install --quiet --disable-pip-version-check --upgrade pip
  "$VENV/bin/pip" install --quiet --disable-pip-version-check -r "$APP_DIR/requirements.txt"
  "$VENV/bin/python" -m compileall -q -x '/\.venv/' "$APP_DIR" >/dev/null
  echo "== Requirements installed and code compiles"

  echo
  echo "== Differences between the running code and GitHub (empty means identical):"
  local d
  for d in bot db scripts; do
    [[ -d "$dir/$d" ]] && diff -rq -x __pycache__ -x '*.db' "$dir/$d" "$APP_DIR/$d" || true
  done
  echo "== End of differences"
  echo
  echo "If the list above is empty, or every difference is expected, run:"
  echo "  $APP_DIR/deploy/server-setup.sh switch"
}

render() {
  sed -e "s|@APP_DIR@|$APP_DIR|g" -e "s|@USER@|$RUN_USER|g" "$1"
}

switch() {
  [[ -x "$VENV/bin/python" && -f "$APP_DIR/.env" ]] || { echo "Run prepare first." >&2; exit 1; }

  local svc
  for svc in $SERVICES; do
    sudo mkdir -p "/etc/systemd/system/$svc.service.d"
    render "$APP_DIR/deploy/systemd/bot-override.conf" | sudo tee "/etc/systemd/system/$svc.service.d/10-auto-deploy.conf" >/dev/null
  done
  render "$APP_DIR/deploy/systemd/management-bot-deploy.service" | sudo tee /etc/systemd/system/management-bot-deploy.service >/dev/null
  render "$APP_DIR/deploy/systemd/management-bot-deploy.timer" | sudo tee /etc/systemd/system/management-bot-deploy.timer >/dev/null
  sudo systemctl daemon-reload

  echo "== Restarting the bot from the new folder"
  for svc in $SERVICES; do
    sudo systemctl restart "$svc"
  done
  sleep "$HEALTH_WAIT"
  for svc in $SERVICES; do
    if ! systemctl is-active --quiet "$svc"; then
      echo "!! $svc did not start from the new folder. Going back to the old setup." >&2
      sudo journalctl -u "$svc" -n 30 --no-pager || true
      undo
      exit 1
    fi
  done

  git -C "$APP_DIR" rev-parse HEAD >"$STATE_DIR/previous"
  sudo systemctl enable --now management-bot-deploy.timer
  echo
  echo "Done. The bot runs from $APP_DIR and updates itself within a minute of every merge to $BRANCH."
  echo "The old code files were not touched, so undo is always possible."
}

undo() {
  local svc
  sudo systemctl disable --now management-bot-deploy.timer 2>/dev/null || true
  sudo rm -f /etc/systemd/system/management-bot-deploy.service /etc/systemd/system/management-bot-deploy.timer
  for svc in $SERVICES; do
    sudo rm -f "/etc/systemd/system/$svc.service.d/10-auto-deploy.conf"
  done
  sudo systemctl daemon-reload
  for svc in $SERVICES; do
    sudo systemctl restart "$svc"
  done
  echo "Old setup restored. Automatic updates are off."
}

status() {
  local svc
  for svc in $SERVICES; do
    systemctl --no-pager --lines=0 status "$svc" || true
  done
  echo
  systemctl --no-pager list-timers management-bot-deploy.timer || true
  echo
  echo "Running version: $(git -C "$APP_DIR" log -1 --format='%h %s')"
  [[ -f "$STATE_DIR/paused" ]] && echo "Automatic updates are PAUSED (rollback.sh --resume to turn them on)."
  echo
  echo "Last updates:"
  tail -n 10 "$STATE_DIR/history.log" 2>/dev/null || echo "(none yet)"
}

main "$@"
exit
