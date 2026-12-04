#!/usr/bin/env bash
# One-time setup of the sign-off web app on the server. Run as ec2-user.
#
#   webapp-setup.sh service          install and start the web app service (port 8080, local only)
#   webapp-setup.sh caddy <domain>   install Caddy, get an HTTPS certificate for <domain>, start it
#   webapp-setup.sh status           show both services and test the app locally and through the domain
#
# Before "caddy": the domain must point to this server, and ports 80 and 443 must be open.

set -euo pipefail

CADDY_VERSION="2.10.2"

main() {
  APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  RUN_USER="$(id -un)"
  if [[ "$RUN_USER" == "root" ]]; then
    echo "Run this as ec2-user, not root:  sudo su - ec2-user" >&2
    exit 1
  fi
  case "${1:-}" in
    service) install_service ;;
    caddy) install_caddy "${2:-}" ;;
    status) status ;;
    *) sed -n '2,8p' "${BASH_SOURCE[0]}"; exit 1 ;;
  esac
}

render() {
  sed -e "s|@APP_DIR@|$APP_DIR|g" -e "s|@USER@|$RUN_USER|g" "$1"
}

install_service() {
  [[ -x "$APP_DIR/.venv/bin/python" ]] || { echo "Missing $APP_DIR/.venv. Run server-setup.sh first." >&2; exit 1; }
  echo "== Installing Python packages"
  "$APP_DIR/.venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"
  echo "== Creating the app tables (safe to run again)"
  "$APP_DIR/.venv/bin/python" "$APP_DIR/scripts/migrate_2026_12_03_webapp.py"
  "$APP_DIR/.venv/bin/python" "$APP_DIR/scripts/migrate_2026_12_04_signoffs.py"
  "$APP_DIR/.venv/bin/python" "$APP_DIR/scripts/migrate_2026_12_04_battalion.py"
  "$APP_DIR/.venv/bin/python" "$APP_DIR/scripts/migrate_2026_12_05_stock_log.py"
  echo "== Installing management-webapp.service"
  render "$APP_DIR/deploy/systemd/management-webapp.service" | sudo tee /etc/systemd/system/management-webapp.service >/dev/null
  sudo systemctl daemon-reload
  sudo systemctl enable --now management-webapp
  sleep 3
  if curl -fsS --max-time 10 http://127.0.0.1:8080/api/health >/dev/null; then
    echo "OK: the web app answers on this server."
  else
    echo "The web app did not answer. Logs:" >&2
    sudo journalctl -u management-webapp -n 30 --no-pager >&2
    exit 1
  fi
}

install_caddy() {
  local domain="$1"
  [[ -n "$domain" ]] || { echo "Usage: webapp-setup.sh caddy <domain>" >&2; exit 1; }
  [[ "$domain" =~ ^[A-Za-z0-9.-]+$ ]] || { echo "Not a domain name: $domain" >&2; exit 1; }

  local arch
  case "$(uname -m)" in
    x86_64) arch=amd64 ;;
    aarch64) arch=arm64 ;;
    *) echo "Unsupported CPU: $(uname -m)" >&2; exit 1 ;;
  esac

  if [[ "$(/usr/local/bin/caddy version 2>/dev/null | awk '{print $1}')" != "v$CADDY_VERSION" ]]; then
    echo "== Downloading Caddy $CADDY_VERSION"
    local tmp
    tmp="$(mktemp -d)"
    curl -fsSL -o "$tmp/caddy.tar.gz" \
      "https://github.com/caddyserver/caddy/releases/download/v${CADDY_VERSION}/caddy_${CADDY_VERSION}_linux_${arch}.tar.gz"
    tar -xzf "$tmp/caddy.tar.gz" -C "$tmp" caddy
    sudo install -m 0755 "$tmp/caddy" /usr/local/bin/caddy
    rm -rf "$tmp"
  fi

  if ! id caddy >/dev/null 2>&1; then
    sudo useradd --system --home /var/lib/caddy --shell /sbin/nologin caddy
  fi
  sudo mkdir -p /etc/caddy /var/lib/caddy
  sudo chown caddy:caddy /var/lib/caddy

  echo "== Writing /etc/caddy/Caddyfile for $domain"
  printf '%s {\n\tencode gzip\n\treverse_proxy 127.0.0.1:8080\n}\n' "$domain" | sudo tee /etc/caddy/Caddyfile >/dev/null

  sudo cp "$APP_DIR/deploy/systemd/caddy.service" /etc/systemd/system/caddy.service
  sudo systemctl daemon-reload
  sudo systemctl enable caddy
  sudo systemctl restart caddy
  echo "== Waiting for the HTTPS certificate"
  for _ in $(seq 1 20); do
    if curl -fsS --connect-timeout 5 --max-time 10 "https://$domain/api/health" >/dev/null 2>&1; then
      echo "OK: https://$domain is up."
      return 0
    fi
    sleep 3
  done
  echo "No answer from https://$domain yet. Caddy keeps trying in the background." >&2
  diagnose "$domain"
  echo "Last Caddy log lines:" >&2
  sudo journalctl -u caddy -n 15 --no-pager >&2
  exit 1
}

# Explains the usual reasons the HTTPS address does not answer.
diagnose() {
  local domain="$1" token public resolved
  token="$(curl -fsS --max-time 3 -X PUT http://169.254.169.254/latest/api/token \
    -H "X-aws-ec2-metadata-token-ttl-seconds: 60" 2>/dev/null || true)"
  public="$(curl -fsS --max-time 3 -H "X-aws-ec2-metadata-token: $token" \
    http://169.254.169.254/latest/meta-data/public-ipv4 2>/dev/null || true)"
  resolved="$(getent ahostsv4 "$domain" 2>/dev/null | awk 'NR==1{print $1}')"
  echo "  This server's public address: ${public:-unknown}" >&2
  echo "  $domain points to: ${resolved:-nothing}" >&2
  if [[ -n "$public" && "$resolved" != "$public" ]]; then
    echo "  PROBLEM: the name does not point to this server (check the Elastic IP / DNS record)." >&2
  elif ! curl -sS --connect-timeout 5 --max-time 8 -o /dev/null "http://$domain/" 2>/dev/null; then
    echo "  PROBLEM: port 80 does not answer from outside. Open ports 80 and 443 in the EC2 security group." >&2
  fi
}

status() {
  systemctl --no-pager status management-webapp caddy 2>/dev/null | grep -E '●|Active:' || true
  echo
  curl -fsS --max-time 10 http://127.0.0.1:8080/api/health && echo "  <- local"
  local domain
  domain="$(sudo awk 'NR==1{print $1}' /etc/caddy/Caddyfile 2>/dev/null || true)"
  if [[ -n "$domain" ]]; then
    if curl -fsS --connect-timeout 5 --max-time 10 "https://$domain/api/health"; then
      echo "  <- https://$domain"
    else
      diagnose "$domain"
    fi
  fi
}

main "$@"
