# Management Bot – Military Equipment Sign-Out System

A system that tracks equipment signed out to soldiers in a paratroopers company (about 100 soldiers, 6 platoons). At any moment it answers three questions: who is signed for what, what is in the warehouse, and what is missing.

It has three parts:

- A **Telegram bot** used every day for sign-out, return, shortages and reports.
- A **PostgreSQL database on AWS** that is the single source of truth, with a full history of every action.
- A **sign-off web app** (in progress) that installs to the phone home screen, signs in with a one-time code from the bot and keeps working without network.

Every merge to `main` is deployed to the server automatically, with a health check and automatic rollback.

The project does a real job for the company quartermaster, and it is also a hands-on project for learning cloud work on AWS.

> This repository is public. It contains **no** real names, rosters, tokens, passwords or server addresses. See [Security](#security).

## Tech stack

- **Backend:** Python, python-telegram-bot, FastAPI, Uvicorn
- **Database:** PostgreSQL on AWS RDS (psycopg2), Excel reports with openpyxl
- **Cloud:** AWS EC2 (Amazon Linux 2023), RDS, Systems Manager Session Manager, security groups, budget alarm
- **Web app:** HTML, CSS and plain JavaScript, Hebrew right-to-left, service worker, IndexedDB, web app manifest
- **Operations:** systemd services and timers, Caddy (HTTPS), Bash deploy scripts
- **CI/CD:** GitHub Actions (secret-file scan, compile, import check, shellcheck), pull-based auto deploy with rollback

## Architecture

```
                    Telegram  -->  Bot (systemd service)  --\
                                                             >-->  PostgreSQL (AWS RDS)
Phone home-screen app  -->  Caddy (HTTPS)  -->  Web app server --/
                                                (FastAPI, local port only)

GitHub main  -->  deploy timer on the server pulls, checks, restarts or rolls back
```

- **EC2** (Amazon Linux 2023, t3.micro) runs the bot as a systemd service with `Restart=always`, so it survives crashes and reboots.
- **RDS PostgreSQL** stores all data. Only the EC2 security group can reach port 5432; the database is not public.
  To cut the monthly cost, `deploy/local-db.sh` moves the data to PostgreSQL on the EC2 machine itself (listening only on 127.0.0.1), checks every table and sequence against RDS before switching, and keeps a daily backup for 14 days. `deploy/local-db.sh excel-timer` adds an Excel backup: every 20 minutes, when the data changed, `deploy/excel_backup.py` saves the three app reports in `~/excel-backups` (14 days) and copies them to S3 under `db-backups/excel/`. RDS is left untouched until it is deleted by hand.
- **Systems Manager Session Manager** is used for server access, so no permanently open SSH is needed.
- **Web app server** listens only on the machine itself. Caddy faces the internet and handles the HTTPS certificate.
- Secrets live in a `.env` file on the server and are never committed.

## Features

**Daily actions**
- 📤 Sign-out and 📥 return of equipment to a soldier
- Ready-made kits (full rifleman kit, Negev/Mag kit) in one tap
- Quantity question only for items that need it (magazines, thigh pouches, drums); everything else is quantity 1
- "Add another item to the same soldier" button
- Specific undo button after every action, with a clear message of what was cancelled
- Recently used soldiers appear first; the return screen shows only what the soldier actually holds

**Reports**
- 📊 Platoon report (one line per soldier)
- 📦 Warehouse status (total, issued, missing, available)
- 📥 Excel export: one sheet per platoon
- Reports are sent privately and replace the previous one

**Shortages**
- 🆘 Report a missing item, with undo
- 📊 Shortage report and 📥 Excel export
- Missing items do not return to warehouse stock

**Soldier management**
- ➕ Add soldier, 🗑️ remove soldier (soft delete)
- Removing a soldier automatically returns his gear to the warehouse and logs it

**Battalion layer**
- 🎖️ Track what the company is signed for versus the battalion
- Sign, return, inventory and Excel export
- Intended for the battalion logistics (mefaleg) staff

**Permissions**
- `full`: everything
- `mefaleg`: battalion layer
- `view_only`: platoon report only
- Checked on every action; unregistered users get nothing

## Sign-off web app (in progress)

A standalone app, saved to the phone home screen, that will replace the bot menus. The plan and designs were approved in December 2026. Phase 1 is merged:

- **Sign-in with phone number and password.** Users are added in the app (side menu, "users and permissions", full access only) with a name, phone, access level and first password. Phones are stored only in the database, never in the repo; passwords are stored only as salted PBKDF2 hashes. Each user can change their own password from the side menu; a new password signs out their other devices. Failed attempts are limited per address and per phone.
- **Bot access by phone.** A user added in the app sends `/start` to the bot and taps "share my phone number". Telegram verifies the number, and the bot links that Telegram account to the user, so the same permissions apply in the bot.
- **Sign-in with a one-time code from the bot (still works).** The 🔑 button or `/login` in the bot sends a 6-digit code, valid for 5 minutes. A new code cancels the previous one.
- **Device stays signed in for 60 days** through a secure, HttpOnly cookie.
- **Only hashes are stored.** The database keeps a hash of each code and each device key, never the value itself.
- **Brute-force limits:** at most 10 wrong codes per address in 10 minutes, and 30 for the whole server in 5 minutes.
- **Works offline.** A service worker keeps the app pages on the phone, so the app opens without network.
- **Offline queue.** Actions made without network wait in an IndexedDB outbox and are sent in order when the network returns. Each action carries a unique ID, so a retry never creates a duplicate.
- Hebrew, right-to-left, with its own icon and app manifest.

Phases 2 and 3 add issuing equipment to soldiers:

- **Flow:** find a soldier (search works offline), open the soldier card, build a basket (kits in one tap, quantities with + and −), then the soldier confirms on the screen.
- **Soldier confirmation:** a finger signature, or the last 4 digits of the personal number as a fast path. When a personal number is on file, the phone checks the digits before saving.
- **One form per signing** (`signoffs` table, `db/signoffs.py`). All items are written in one database transaction, and `transactions.signoff_id` links each history row to its form.
- **Undo** of a whole form adds return rows and marks the form voided. Nothing is deleted.
- **Offline data:** `/api/snapshot` gives the phone soldiers, items, kits and holdings. The phone shows its own queued actions on top of that data until the server confirms them.
- **Permissions:** only `full` users can sign soldiers in the app. Other levels can search and view.
- Kits and the items that ask for a quantity live in `db/catalog.py`, shared with the bot.

Reports (part of phase 5, built early):

- **Screens:** a reports hub, platoon report (who holds what, filter for soldiers who haven't signed), warehouse status (issued, missing, in stock, low-stock first) and shortage report. All work offline from the saved data.
- **Excel:** `/api/export/full|shortage|battalion` downloads the same files the bot sends.
- **Permissions match the bot:** everyone sees the platoon report; warehouse, shortages and Excel are for `full` and `mefaleg`.

Battalion layer ("מול הגדוד"):

- **Inventory:** what the company has signed for with the battalion, by item or by holder (`mefaleg` person), with totals.
- **Fast bulk entry:** one record holds many lines (existing item or a new name, typed quantity), one holder (existing or new), and an optional form number. No signature, since this layer is for tracking.
- **Return and undo:** a return removes items from the holder and the total; undo writes reverse rows and marks the record voided.
- **Storage:** `battalion_ops` table, `db/battalion.py`; `transactions.battalion_op_id` links history rows. Works offline through the same queue.
- **Permissions:** `full` and `mefaleg`.

Side menu and soldier management:

- **Side menu** (☰ on every main screen): home, issue, all reports, battalion, soldier management, sign out.
- **Soldier management** (`full` and `mefaleg`, like the bot): add a soldier, edit the name or personal number, move to another platoon (equipment stays on the soldier), and remove. Removing returns the soldier's equipment to the warehouse and records it in the history, the same as the bot. These actions need network. `db/soldiers_admin.py`, `/api/soldiers`.

Manual stock updates (`full` and `mefaleg`): tap an item in the warehouse screen to add a donation ("קיבלנו עוד"), set the counted total, or add a new item. Every change is logged in `stock_adjustments` with who, when and a note (`db/stock.py`, `/api/stock`).

Return and shortage for soldiers (phase 4), from the soldier card, `full` only, works offline:

- **Return ("זיכוי"):** pick items and quantities, and they go back from the soldier to the warehouse.
- **Report shortage ("דיווח חוסר"):** the item comes off the soldier and opens a shortage.
- **Shortage found ("נמצא? סגירת חוסר"):** closes the open shortage, and the item counts as back in the warehouse.
- **Undo** of any of these writes reverse rows and marks the action voided. `soldier_ops` table, `db/soldier_ops.py`; `transactions.soldier_op_id` links history rows.

Signing station for a computer ("עמדת החתמה", for mobilization day): on a screen 900px or wider, the home "issue" tile opens one screen with three columns: soldier list, basket, and the soldier's confirmation. Everything works from the keyboard: type a name or personal-number digits, arrows and Enter; type an item with an optional quantity ("מחסניות 6") and Enter; Enter on an empty item field jumps to confirmation; the soldier types 4 digits and Enter, or signs with the mouse. After saving, focus returns to the search for the next soldier, and the last signing stays in the header with an undo link. F2 jumps to search, Ctrl+Enter confirms. Same offline queue as the phone (`webapp/static/desk.js`). Other screens get a wider layout on a computer.

Migrations: `scripts/run_app_migrations.py` runs all app migrations in order. They only add tables and columns and are safe to run again. `deploy/deploy.sh` runs it on every update and `deploy/webapp-setup.sh service` runs it on setup.

Server side: `webapp/server.py` (FastAPI) behind Caddy. One-time setup on the server: `deploy/webapp-setup.sh`.

## Project structure

```
bot/
  main.py            Telegram bot: menus, conversations, buttons, login code
  access.py          Permission levels and user registration
db/
  operations.py      All database functions (psycopg2)
  app_auth.py        Web app sign-in: one-time codes and device sessions
  excel_export.py    Excel report builders (openpyxl)
  schema_postgres.sql  PostgreSQL schema and seed data
  schema.sql         Old SQLite schema (kept for history)
webapp/
  server.py          Web app server: sign-in, data API, serves the app pages
  static/            The app itself (Hebrew, works offline after the first visit)
deploy/
  deploy.sh          Pull, check, restart, roll back on failure (run by a systemd timer)
  rollback.sh        Emergency rollback and pause of updates
  server-setup.sh    One-time switch of the server to auto deploy, and status
  webapp-setup.sh    One-time install of the web app service and Caddy
  local-db.sh        Move the database from RDS to PostgreSQL on the server (saves the RDS cost), daily backups
  excel_backup.py    Excel copy of the three app reports, every 20 minutes when the data changed
  config.sh          Branch, services to restart, health wait
  systemd/           Service and timer unit files
scripts/
  import_soldiers.py       Import soldiers from an Excel file
  migrate_*.py             One-time, idempotent migrations
.github/workflows/check.yml  Checks that run on every pull request
cleanup_test_data.py       Remove test data (names starting with "בדיקה")
requirements.txt
```

## Data model

`platoons`, `soldiers` (soft delete), `equipment_types` (layer: personal / company / battalion), `holders` (soldier / platoon sergeant / battalion), `current_holdings`, `transactions` (issue / return / missing), `shortages`, `bot_users` (full / mefaleg / view_only).

Web app tables: `app_login_codes`, `app_sessions`, `app_test_ops`. `bot_users` also holds `phone` and `password_hash` for app sign-in.

Warehouse math: `available = total - issued - missing`. Shortages do not return to stock. Nothing is deleted; every action is a logged transaction.

## Setup

Requires Python 3.9+.

```bash
pip install -r requirements.txt
```

Create a `.env` file (never commit it):

```
BOT_TOKEN=your_telegram_bot_token
DB_HOST=your-rds-endpoint
DB_PORT=5432
DB_NAME=postgres
DB_USER=postgres
DB_PASSWORD=your_password
```

Prepare the database:

```bash
psql -h $DB_HOST -U $DB_USER -d $DB_NAME -f db/schema_postgres.sql
python scripts/migrate_2026_07_31.py
python scripts/migrate_2026_08_09.py
python scripts/migrate_2026_08_09_merge.py
python scripts/migrate_2026_09_08.py
python scripts/migrate_2026_12_03_webapp.py
```

Import soldiers from a local Excel file (keep it out of git):

```bash
python scripts/import_soldiers.py "path/to/roster.xlsx"
```

Run the bot:

```bash
python bot/main.py
```

Run the web app locally (without HTTPS, so the secure cookie flag is turned off):

```bash
WEBAPP_INSECURE_COOKIE=1 python webapp/server.py
```

## Automatic deploy

The server follows the `main` branch:

1. Open a pull request. GitHub Actions runs the checks in `.github/workflows/check.yml`: no secret or roster files in the repo, all Python compiles, the main modules import, and the deploy scripts pass shellcheck.
2. Merge it. Within a minute, a systemd timer on the server (`management-bot-deploy.timer`) pulls the new commit, installs requirements if they changed, compiles the code and restarts the bot.
3. If the bot does not stay up for 20 seconds, the server goes back to the previous commit by itself and skips the bad one until a newer commit arrives.

Nothing needs to be opened to the internet for this and no key is stored on GitHub: the server pulls from the public repo.

On the server (as `ec2-user`):

```bash
~/management-bot/deploy/server-setup.sh status   # what runs now, last updates
~/management-bot/deploy/rollback.sh              # emergency: go back one version, pause updates
~/management-bot/deploy/rollback.sh --resume     # turn updates back on
sudo journalctl -u management-bot-deploy -n 50   # deploy log
sudo journalctl -u tzanchanim-bot -f             # bot log
```

The clean way to undo a change is the "Revert" button on the merged pull request; the server deploys the revert like any other change.

Optional: add `DEPLOY_NOTIFY_CHAT_ID=<your Telegram user id>` to `.env` on the server to get a Telegram message after every deploy or rollback.

Settings (branch, services to restart, health wait) are in `deploy/config.sh`. The web app service is not in the restart list yet; it is added after its one-time setup is done on the server.

First-time setup on the server:

```bash
sudo dnf install -y git
git clone https://github.com/amitnf3-cloud/management-bot.git ~/management-bot
~/management-bot/deploy/server-setup.sh prepare
~/management-bot/deploy/server-setup.sh switch
```

`server-setup.sh undo` returns the service to the old setup. Database migrations are still run by hand.

## Security

- The repository is public, so `.gitignore` blocks `.env`, `*.db`, `*.xlsx`, `*.csv`, `*.pem`, and a check on every pull request fails if such a file is added.
- Before every push, run `git status` and check that no secret or roster file is listed.
- The database is reachable only from the bot's server.
- Only registered Telegram users can use the bot or sign in to the web app, with three permission levels.
- Web app codes and device keys are stored only as hashes, wrong codes are rate limited, and the app is served only over HTTPS.
- Rotate the bot token (BotFather `/revoke`) and the database password if they were ever exposed.

## Roadmap

- Web app: real sign-out and return screens on top of the offline queue
- Button to see what one soldier is signed for
- UI for company gear signed to sergeants
- Block sign-out above warehouse stock
- Low-stock alerts and a "close shortage" button
- Elastic IP, CloudWatch logs and alarms, AWS Secrets Manager
