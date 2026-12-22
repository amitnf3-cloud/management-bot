#!/usr/bin/env bash
# Move the database from RDS to PostgreSQL on this server, to save the RDS cost.
# Run as ec2-user, from the git checkout (~/management-bot).
#
#   local-db.sh install   install PostgreSQL here, local only, plus swap and daily backups. The app keeps using RDS.
#   local-db.sh copy      stop the app, copy RDS into the local database, check every table, point the app at it, start the app
#   local-db.sh undo      point the app back at RDS (changes made after "copy" stay only in the local database)
#   local-db.sh backup    take one backup now (the daily timer runs this). With BACKUP_S3_BUCKET=<name> in .env
#                         it also copies the backup to that S3 bucket, so it survives losing this server.
#   local-db.sh status    show where the app points, database size and the last backups
#   local-db.sh excel-timer   turn on the Excel backup: every 20 minutes, when the data changed, the three
#                             app reports are saved in ~/excel-backups and copied to S3 (deploy/excel_backup.py)
#   local-db.sh excel     save the three Excel reports now, even if nothing changed
#
# Nothing here deletes RDS. Delete it in the AWS console only after a few days on the local database.

set -euo pipefail

main() {
  APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
  STATE_DIR="$APP_DIR/.deploy"
  ENV_FILE="$APP_DIR/.env"
  RDS_ENV="$APP_DIR/.env.rds"
  LOCAL_ENV="$APP_DIR/.env.localdb"
  BACKUP_DIR="$HOME/db-backups"
  KEEP_BACKUPS=14
  LOCAL_DB="management"
  LOCAL_USER="management_app"
  # shellcheck source=deploy/config.sh
  source "$APP_DIR/deploy/config.sh"
  RUN_USER="$(id -un)"
  mkdir -p "$STATE_DIR"

  if [[ "$RUN_USER" == "root" ]]; then
    echo "Run this as ec2-user, not root:  sudo su - ec2-user" >&2
    exit 1
  fi
  [[ -f "$ENV_FILE" ]] || { echo "No $ENV_FILE" >&2; exit 1; }

  case "${1:-}" in
    install) install ;;
    copy) copy ;;
    undo) undo ;;
    backup) backup ;;
    status) status ;;
    excel-timer) excel_timer ;;
    excel) excel ;;
    *) sed -n '2,14p' "${BASH_SOURCE[0]}"; exit 1 ;;
  esac
}

# Value of KEY in an env file, without quotes.
env_get() {
  local file="$1" key="$2"
  sed -n "s/^${key}=//p" "$file" | tail -n1 | sed -e 's/^["'\'']//' -e 's/["'\'']$//'
}

# Writes a copy of .env with the DB_ lines replaced.
write_env() {
  local src="$1" dst="$2" host="$3" port="$4" name="$5" user="$6" pass="$7"
  local tmp
  tmp="$(mktemp "$APP_DIR/.env.tmp.XXXXXX")"
  grep -vE '^(DB_HOST|DB_PORT|DB_NAME|DB_USER|DB_PASSWORD)=' "$src" >"$tmp" || true
  printf 'DB_HOST=%s\nDB_PORT=%s\nDB_NAME=%s\nDB_USER=%s\nDB_PASSWORD=%s\n' \
    "$host" "$port" "$name" "$user" "$pass" >>"$tmp"
  chmod 600 "$tmp"
  mv "$tmp" "$dst"
}

points_at_local() {
  [[ "$(env_get "$ENV_FILE" DB_HOST)" == "127.0.0.1" ]]
}

# psql against RDS, with the credentials from the RDS env file.
rds() {
  local tool="$1"; shift
  PGPASSWORD="$(env_get "$RDS_ENV" DB_PASSWORD)" PGSSLMODE=require "$tool" \
    -h "$(env_get "$RDS_ENV" DB_HOST)" -p "$(env_get "$RDS_ENV" DB_PORT)" \
    -U "$(env_get "$RDS_ENV" DB_USER)" -d "$(env_get "$RDS_ENV" DB_NAME)" "$@"
}

# Major version of the RDS server, asked through the app's own Python driver (no psql needed yet).
rds_version() {
  PGHOST="$(env_get "$RDS_ENV" DB_HOST)" PGPORT="$(env_get "$RDS_ENV" DB_PORT)" \
  PGUSER="$(env_get "$RDS_ENV" DB_USER)" PGDATABASE="$(env_get "$RDS_ENV" DB_NAME)" \
  PGPASSWORD="$(env_get "$RDS_ENV" DB_PASSWORD)" PGSSLMODE=require \
    "$APP_DIR/.venv/bin/python" -c 'import psycopg2; print(psycopg2.connect("").server_version // 10000)'
}

# psql against the local database as the app user.
loc() {
  local tool="$1"; shift
  PGPASSWORD="$(env_get "$LOCAL_ENV" DB_PASSWORD)" "$tool" \
    -h 127.0.0.1 -p 5432 -U "$LOCAL_USER" -d "$LOCAL_DB" "$@"
}

install() {
  if points_at_local; then
    echo "The app already uses the local database."
  elif [[ ! -f "$RDS_ENV" ]]; then
    cp "$ENV_FILE" "$RDS_ENV"
    chmod 600 "$RDS_ENV"
    echo "== Saved the RDS settings in $RDS_ENV"
  fi

  echo "== Swap (the server has 1 GB of memory, swap keeps it safe)"
  if [[ -z "$(swapon --show --noheadings)" ]]; then
    sudo dd if=/dev/zero of=/swapfile bs=1M count=1024 status=none
    sudo chmod 600 /swapfile
    sudo mkswap /swapfile >/dev/null
    sudo swapon /swapfile
    grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap defaults 0 0' | sudo tee -a /etc/fstab >/dev/null
    echo "   added 1 GB swap"
  else
    echo "   swap already on"
  fi

  echo "== PostgreSQL"
  local rds_major installed ver="" v
  rds_major="$(rds_version)"
  echo "   RDS runs PostgreSQL $rds_major"

  # The local server must be the same version as RDS or newer, otherwise the copy fails.
  installed="$(rpm -qa --qf '%{NAME}\n' 'postgresql*-server' | sed -n 's/^postgresql\([0-9]*\)-server$/\1/p' | head -n1)"
  if [[ -n "$installed" ]] && (( installed < rds_major )); then
    if sudo test -f /var/lib/pgsql/data/PG_VERSION; then
      echo "!! PostgreSQL $installed is already set up here and is older than RDS. Stop." >&2
      exit 1
    fi
    echo "   removing PostgreSQL $installed, it is older than RDS"
    sudo dnf remove -y -q "postgresql${installed}*" >/dev/null
    installed=""
  fi
  ver="$installed"
  if [[ -z "$ver" ]]; then
    for v in 18 17 16 15; do
      (( v >= rds_major )) || continue
      # --releasever=latest: newer PostgreSQL versions are only in newer Amazon Linux repositories.
      if sudo dnf install -y -q "postgresql${v}-server" >/dev/null 2>&1 ||
         sudo dnf install -y -q --releasever=latest "postgresql${v}-server" >/dev/null; then
        ver="$v"
        break
      fi
    done
  fi
  [[ -n "$ver" ]] || { echo "!! Could not install PostgreSQL $rds_major or newer from dnf" >&2; exit 1; }
  echo "   PostgreSQL $ver installed"

  local data=/var/lib/pgsql/data
  if ! sudo test -f "$data/PG_VERSION"; then
    sudo postgresql-setup --initdb >/dev/null
  fi

  # Listen only on this machine, password login only, small memory.
  sudo tee "$data/conf.d-management.conf" >/dev/null <<'EOF'
listen_addresses = '127.0.0.1'
max_connections = 40
shared_buffers = 128MB
work_mem = 4MB
maintenance_work_mem = 32MB
effective_cache_size = 384MB
timezone = 'UTC'
EOF
  sudo grep -q "conf.d-management.conf" "$data/postgresql.conf" ||
    echo "include_if_exists = 'conf.d-management.conf'" | sudo tee -a "$data/postgresql.conf" >/dev/null
  sudo tee "$data/pg_hba.conf" >/dev/null <<'EOF'
# local-db.sh: local only. postgres user over the socket, the app with a password over 127.0.0.1.
local   all   postgres                 peer
host    all   all       127.0.0.1/32   scram-sha-256
EOF
  sudo chown postgres:postgres "$data/conf.d-management.conf" "$data/pg_hba.conf"
  sudo systemctl enable --now postgresql >/dev/null 2>&1
  sudo systemctl restart postgresql

  # App user and database. The password is made here and kept only in .env files.
  local pass
  if [[ -f "$LOCAL_ENV" ]]; then
    pass="$(env_get "$LOCAL_ENV" DB_PASSWORD)"
  else
    pass="$(openssl rand -hex 24)"
  fi
  sudo -u postgres psql -q -v ON_ERROR_STOP=1 <<EOF
DO \$\$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$LOCAL_USER') THEN
    CREATE ROLE $LOCAL_USER LOGIN;
  END IF;
END \$\$;
ALTER ROLE $LOCAL_USER PASSWORD '$pass';
EOF
  if [[ "$(sudo -u postgres psql -tAc "SELECT 1 FROM pg_database WHERE datname = '$LOCAL_DB'")" != "1" ]]; then
    sudo -u postgres createdb -O "$LOCAL_USER" "$LOCAL_DB"
  fi
  write_env "$RDS_ENV" "$LOCAL_ENV" 127.0.0.1 5432 "$LOCAL_DB" "$LOCAL_USER" "$pass"
  loc psql -tAc 'SELECT 1' >/dev/null
  echo "   local database ready, the app does not use it yet"

  echo "== Daily backup at 03:30 server time, keeping $KEEP_BACKUPS days in $BACKUP_DIR"
  render "$APP_DIR/deploy/systemd/management-db-backup.service" | sudo tee /etc/systemd/system/management-db-backup.service >/dev/null
  render "$APP_DIR/deploy/systemd/management-db-backup.timer" | sudo tee /etc/systemd/system/management-db-backup.timer >/dev/null
  sudo systemctl daemon-reload
  sudo systemctl enable --now management-db-backup.timer >/dev/null 2>&1
  excel_timer

  echo
  echo "Done. Nothing changed for the app. Next: $0 copy"
}

render() {
  sed -e "s|@APP_DIR@|$APP_DIR|g" -e "s|@USER@|$RUN_USER|g" "$1"
}

tables() {
  "$@" -tAc "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY 1"
}

copy() {
  [[ -f "$LOCAL_ENV" && -f "$RDS_ENV" ]] || { echo "Run $0 install first" >&2; exit 1; }
  if points_at_local; then
    echo "The app already uses the local database. Nothing to do." >&2
    exit 1
  fi

  local dump
  dump="$STATE_DIR/rds-$(date +%Y%m%d-%H%M%S).dump"

  echo "== Stopping automatic updates and the app (sign-offs wait in the phone queue meanwhile)"
  touch "$STATE_DIR/paused"
  # shellcheck disable=SC2086
  sudo systemctl stop $SERVICES

  # If anything below fails, the app goes back to RDS as it was.
  trap 'copy_failed $?' EXIT

  echo "== Copying from RDS"
  rds pg_dump -Fc --no-owner --no-acl -f "$dump"
  chmod 600 "$dump"
  echo "   $(du -h "$dump" | cut -f1) copied"

  echo "== Loading into the local database"
  sudo -u postgres psql -q -v ON_ERROR_STOP=1 \
    -c "DROP DATABASE IF EXISTS $LOCAL_DB" \
    -c "CREATE DATABASE $LOCAL_DB OWNER $LOCAL_USER"
  # Errors here are often harmless (a comment on a built-in object); the row check below decides.
  PGPASSWORD="$(env_get "$LOCAL_ENV" DB_PASSWORD)" pg_restore --no-owner --no-acl \
    -h 127.0.0.1 -U "$LOCAL_USER" -d "$LOCAL_DB" "$dump" || echo "   (pg_restore reported the errors above)"
  sudo -u postgres psql -q -d "$LOCAL_DB" -c 'ANALYZE'

  echo "== Comparing every table"
  local t a b bad=0
  if [[ "$(tables rds psql)" != "$(tables loc psql)" ]]; then
    echo "!! The list of tables differs" >&2
    false
  fi
  while read -r t; do
    a="$(rds psql -tAc "SELECT count(*) FROM \"$t\"")"
    b="$(loc psql -tAc "SELECT count(*) FROM \"$t\"")"
    if [[ "$a" == "$b" ]]; then
      printf '   %-32s %s rows\n' "$t" "$a"
    else
      printf '!! %-32s RDS %s, local %s\n' "$t" "$a" "$b" >&2
      bad=1
    fi
  done < <(tables rds psql)
  while read -r t; do
    a="$(rds psql -tAc "SELECT last_value FROM pg_sequences WHERE schemaname = 'public' AND sequencename = '$t'")"
    b="$(loc psql -tAc "SELECT last_value FROM pg_sequences WHERE schemaname = 'public' AND sequencename = '$t'")"
    if [[ "$a" != "$b" ]]; then
      printf '!! sequence %-23s RDS %s, local %s\n' "$t" "$a" "$b" >&2
      bad=1
    fi
  done < <(rds psql -tAc "SELECT sequencename FROM pg_sequences WHERE schemaname = 'public' ORDER BY 1")
  (( bad == 0 )) || false

  echo "== Pointing the app at the local database"
  cp "$LOCAL_ENV" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  # shellcheck disable=SC2086
  sudo systemctl start $SERVICES
  trap - EXIT
  sleep "$HEALTH_WAIT"
  local s
  for s in $SERVICES; do
    if ! systemctl is-active --quiet "$s"; then
      echo "!! $s did not stay up. Going back to RDS." >&2
      cp "$RDS_ENV" "$ENV_FILE"
      # shellcheck disable=SC2086
      sudo systemctl restart $SERVICES
      rm -f "$STATE_DIR/paused"
      exit 1
    fi
  done
  rm -f "$STATE_DIR/paused"
  date -u +%FT%TZ >"$STATE_DIR/localdb-since"
  backup

  echo
  echo "Done. The app now uses the database on this server. RDS is untouched."
  echo "Open the app and check it. To go back:  $0 undo"
}

copy_failed() {
  (( $1 == 0 )) && return
  echo "!! Copy failed. The app goes back to RDS, nothing was lost." >&2
  cp "$RDS_ENV" "$ENV_FILE"
  # shellcheck disable=SC2086
  sudo systemctl start $SERVICES
  rm -f "$STATE_DIR/paused"
}

undo() {
  [[ -f "$RDS_ENV" ]] || { echo "No $RDS_ENV, nothing to go back to" >&2; exit 1; }
  if ! points_at_local; then
    echo "The app already uses RDS."
    exit 0
  fi
  echo "Sign-offs made since $(cat "$STATE_DIR/localdb-since" 2>/dev/null || echo 'the copy') are only in the local database."
  echo "Going back to RDS means they will not show in the app. Type yes to go back:"
  local answer
  read -r answer
  [[ "$answer" == "yes" ]] || { echo "Nothing changed."; exit 1; }
  cp "$RDS_ENV" "$ENV_FILE"
  chmod 600 "$ENV_FILE"
  # shellcheck disable=SC2086
  sudo systemctl restart $SERVICES
  echo "The app uses RDS again. The local database is kept as it was."
}

backup() {
  [[ -f "$LOCAL_ENV" ]] || { echo "No local database yet" >&2; exit 1; }
  mkdir -p "$BACKUP_DIR"
  chmod 700 "$BACKUP_DIR"
  local file tmp
  file="$BACKUP_DIR/$LOCAL_DB-$(date +%Y-%m-%d).dump"
  tmp="$file.part"
  loc pg_dump -Fc --no-owner --no-acl -f "$tmp"
  mv "$tmp" "$file"
  chmod 600 "$file"
  find "$BACKUP_DIR" -name "$LOCAL_DB-*.dump" -mtime +"$KEEP_BACKUPS" -delete
  echo "Backup: $file ($(du -h "$file" | cut -f1))"

  local bucket
  bucket="$(env_get "$ENV_FILE" BACKUP_S3_BUCKET)"
  if [[ -z "$bucket" ]]; then
    echo "Not copied off the server: BACKUP_S3_BUCKET is not set in .env"
    return
  fi
  if aws s3 cp --only-show-errors "$file" "s3://$bucket/db-backups/$(basename "$file")"; then
    echo "Copied to s3://$bucket/db-backups/"
  else
    echo "!! The local backup is fine, but copying it to S3 failed" >&2
    exit 1
  fi
}

excel_timer() {
  echo "== Excel backup every 20 minutes when the data changed, in $HOME/excel-backups"
  render "$APP_DIR/deploy/systemd/management-excel-backup.service" | sudo tee /etc/systemd/system/management-excel-backup.service >/dev/null
  render "$APP_DIR/deploy/systemd/management-excel-backup.timer" | sudo tee /etc/systemd/system/management-excel-backup.timer >/dev/null
  sudo systemctl daemon-reload
  sudo systemctl enable --now management-excel-backup.timer >/dev/null 2>&1
  excel
}

excel() {
  "$APP_DIR/.venv/bin/python" "$APP_DIR/deploy/excel_backup.py" --force
}

status() {
  if points_at_local; then
    echo "The app uses: the local database (since $(cat "$STATE_DIR/localdb-since" 2>/dev/null || echo '?'))"
  else
    echo "The app uses: RDS"
  fi
  if [[ -f "$LOCAL_ENV" ]] && systemctl is-active --quiet postgresql; then
    echo "Local database size: $(loc psql -tAc "SELECT pg_size_pretty(pg_database_size('$LOCAL_DB'))")"
  else
    echo "Local database: not running"
  fi
  free -h | sed -n '1,3p'
  echo "Last backups:"
  find "$BACKUP_DIR" -name "$LOCAL_DB-*.dump" -printf '  %TY-%Tm-%Td %k KB  %f\n' 2>/dev/null | sort | tail -n 5
  local bucket
  bucket="$(env_get "$ENV_FILE" BACKUP_S3_BUCKET)"
  if [[ -n "$bucket" ]]; then
    echo "Last backups in s3://$bucket:"
    aws s3 ls "s3://$bucket/db-backups/" 2>&1 | tail -n 3 || true
  else
    echo "Backups are NOT copied off the server (BACKUP_S3_BUCKET not set)"
  fi
  echo "Last Excel backups:"
  find "$HOME/excel-backups" -name '*.xlsx' -printf '  %TY-%Tm-%Td %TH:%TM  %f\n' 2>/dev/null | sort | tail -n 3
  systemctl --no-pager list-timers management-db-backup.timer management-excel-backup.timer 2>/dev/null | sed -n '1,3p' || true
}

main "$@"
