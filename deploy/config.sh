# shellcheck shell=bash disable=SC2034
# Deploy settings, read by deploy.sh, rollback.sh and server-setup.sh.
# Changing this file in the repo changes the server after the next merge.

# Branch that the server follows.
BRANCH="main"

# systemd services to restart after each update, separated by spaces.
# When a second process is added (for example a web server for a Telegram
# mini app), add its service name here and add its unit file to deploy/systemd/.
SERVICES="tzanchanim-bot"

# Seconds to wait after a restart before checking that the services stayed up.
HEALTH_WAIT=20
