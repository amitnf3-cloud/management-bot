# shellcheck shell=bash disable=SC2034
# Deploy settings, read by deploy.sh, rollback.sh and server-setup.sh.
# Changing this file in the repo changes the server after the next merge.

# Branch that the server follows.
BRANCH="main"

# systemd services to restart after each update, separated by spaces.
# A service listed here must already be installed on the server, otherwise
# every update rolls back. management-webapp is installed once with
# "deploy/webapp-setup.sh service". Caddy is not listed: it needs no restart.
SERVICES="tzanchanim-bot management-webapp"

# Seconds to wait after a restart before checking that the services stayed up.
HEALTH_WAIT=20
