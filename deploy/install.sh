#!/bin/sh
# Targeted install/update of the share service on selfshare-host.
# Run as the deploy user from the repository root: sh deploy/install.sh
# Changes only: this compose project, its data volume, and its own Caddy site
# file. It never edits the shared Caddyfile or other sites/*.caddy.
set -eu

ROOT=$(CDPATH='' cd -- "$(dirname "$0")/.." && pwd)
cd "$ROOT"

if [ ! -f .env ]; then
  echo "missing $ROOT/.env (copy .env.example and fill secrets)" >&2
  exit 1
fi

echo "== compose up =="
# Covers web, worker (deadline/upload cleanup) and mcp in one project.
docker compose up -d --build

echo "== install caddy route =="
CADDY_DIR=${CADDY_DIR:-/srv/proxy/edge/sites}
CADDY_COMPOSE=${CADDY_COMPOSE:-/srv/proxy/edge/docker-compose.yml}
CADDY_FILE="$CADDY_DIR/share.caddy"
BACKUP=""

validate_caddy() {
  docker compose -f "$CADDY_COMPOSE" exec -T caddy \
    caddy validate --config /etc/caddy/Caddyfile
}

reload_caddy() {
  docker compose -f "$CADDY_COMPOSE" exec -T caddy \
    caddy reload --config /etc/caddy/Caddyfile
}

restore_site_file() {
  if [ -n "$BACKUP" ] && [ -f "$BACKUP" ]; then
    cp -p "$BACKUP" "$CADDY_FILE"
    echo "restored previous Caddy site file from $BACKUP" >&2
  else
    rm -f "$CADDY_FILE"
    echo "removed the Caddy site file added by this attempt" >&2
  fi
}

if [ -d "$CADDY_DIR" ]; then
  if [ -f "$CADDY_FILE" ]; then
    BACKUP="$CADDY_FILE.bak.$(date +%Y%m%d%H%M%S)"
    cp -p "$CADDY_FILE" "$BACKUP"
    echo "previous Caddy site saved: $BACKUP"
  fi
  ENABLED=$(docker compose exec -T mcp printenv SHARE_OWNER_ENABLED)
  case "$ENABLED" in
    1|true|TRUE|True)
      case "$(docker compose exec -T mcp printenv SHARE_OWNER_MODE)" in
        shared) MODE=shared ;;
        isolated)
          MODE=owner
          if [ "$(docker compose exec -T mcp printenv SHARE_OWNER_REDIRECT)" = 1 ]; then
            MODE=redirect
          fi
          ;;
        *) echo "Invalid SHARE_OWNER_MODE" >&2; exit 1 ;;
      esac
      SITE=$(mktemp)
      trap 'rm -f "$SITE"' EXIT
      sh deploy/render-caddy.sh "$MODE" > "$SITE"
      install -m 0644 "$SITE" "$CADDY_FILE"
      ;;
    *) install -m 0644 deploy/share.caddy "$CADDY_FILE" ;;
  esac

  if ! validate_caddy; then
    echo "caddy validate failed; rolling the site file back" >&2
    restore_site_file
    # A failed validate must not leave the running configuration changed.
    reload_caddy || true
    exit 1
  fi

  if ! reload_caddy; then
    echo "caddy reload failed; restoring the previous configuration" >&2
    restore_site_file
    # The reload may have been partially applied: reload the restored file.
    reload_caddy || true
    exit 1
  fi
else
  echo "no $CADDY_DIR on this host; skipped Caddy route" >&2
fi

echo "== status =="
docker compose ps
