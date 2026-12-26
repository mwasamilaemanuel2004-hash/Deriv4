#!/usr/bin/env bash
# Verify this host can reach every venue host Deriv4 knows about.
# Run it on the box that runs the API container, not on a laptop with a different route.
set -uo pipefail

check() {
  local name=$1 url=$2
  local code
  code=$(curl -s -o /dev/null -m 8 -w '%{http_code}' "$url" 2>/dev/null)
  [ -n "$code" ] || code=000
  case "$code" in
    2??|3??) verdict="reachable" ;;
    401|404|405|400|426) verdict="reachable (needs credentials / wrong method)" ;;
    403) verdict="reachable but DENIED (403 - Cloudflare edge block or bad credentials)" ;;
    451) verdict="REGION BLOCKED (451) - move the container or use a permitted region" ;;
    52?|53?) verdict="EDGE BLOCKED ($code, Cloudflare) - your datacentre IP is refused; change region or route" ;;
    000) verdict="UNREACHABLE - open egress to this host, then re-run" ;;
    *) verdict="unexpected HTTP $code" ;;
  esac
  printf '%-14s %-6s %s\n  %s\n' "$name" "$code" "$verdict" "$url"
}

echo "Deriv4 venue egress check"
echo "========================"
check deriv    'https://ws.derivws.com/websockets/v3?app_id=1089'
check binance  'https://data-api.binance.vision/api/v3/ping'
check bybit    'https://api.bybit.com/v5/market/time'
check oanda    'https://api-fxpractice.oanda.com/v3/instruments'
check fxcm     'https://restapi.fxcm.com/webservices/trading/settings'
check ibkr     'https://api.ibkr.com/v1/api/iserver/auth/status'
check ctrader  'https://live.ctraderapi.com:5035'
check exness   'https://api.exness.com'
echo
echo "Allowlist to open on your firewall / security group (443 unless noted):"
cat <<'ALLOW'
  ws.derivws.com
  data-api.binance.vision, api.binance.com
  api.bybit.com
  api-fxpractice.oanda.com, api-fxtrade.oanda.com
  restapi.fxcm.com, api.fxcm.com
  api.ibkr.com, ndcdyn.interactivebrokers.com
  live.ctraderapi.com:5035 (and demo.ctraderapi.com:5035)
  *.exness.com + your MT5 broker's server hostnames
  MT5 needs a Windows terminal or a broker bridge; plain HTTP egress is not enough.
ALLOW
echo
echo "Binance and Bybit geo/edge-block some datacentre ranges (451/403)."
echo "A 451 means the request reached the venue: change region, not firewall rules."
