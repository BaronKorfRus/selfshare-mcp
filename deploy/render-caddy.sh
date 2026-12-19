#!/bin/sh
# Render a single site file. The owner route and the public redirect are separate gates.
set -eu
cd "$(dirname "$0")"
case "${1:-off}" in
  off) cat share.caddy; exit 0 ;;
  shared)
    sed '/^share\.example\.org {$/r admin.routes' share.caddy
    exit 0 ;;
  owner) cat share.caddy ;;
  redirect)
    sed '/^share\.example\.org {$/a\
    @ownerHome {\
        path /\
        method GET\
    }\
    handle @ownerHome {\
        header Cache-Control "no-store"\
        redir https://owner.share.example.org/ 302\
    }
' share.caddy ;;
  *) exit 2 ;;
esac
printf '\n'
cat owner.caddy
