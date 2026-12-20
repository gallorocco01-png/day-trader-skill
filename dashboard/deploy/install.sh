#!/usr/bin/env bash
# Installs the trader dashboard and scheduler on a Debian/Ubuntu VPS.
#   sudo bash dashboard/deploy/install.sh trader.zlotly.app
# Safe to run again: it keeps your data, your password and your config.
# It only ADDS a site for the subdomain; it never edits other sites.
set -euo pipefail

DOMAIN="${1:-}"
REPO_SRC="$(cd "$(dirname "$0")/../.." && pwd)"
APP=/opt/day-trader-skill
DATA=/var/lib/trader
ENVF=/etc/trader-dashboard.env

[ "$(id -u)" = 0 ] || { echo "Esegui con sudo."; exit 1; }
command -v python3 >/dev/null || apt-get install -y python3
python3 -c 'import sys; assert sys.version_info >= (3, 8)' || { echo "Serve Python 3.8 o più recente."; exit 1; }

echo "== Utente e cartelle"
id trader >/dev/null 2>&1 || useradd --system --home "$DATA" --shell /usr/sbin/nologin trader
mkdir -p "$DATA/trader/state"
if [ "$REPO_SRC" != "$APP" ]; then
  rm -rf "$APP.new" && mkdir -p "$APP.new"
  cp -a "$REPO_SRC"/. "$APP.new"/ && rm -rf "$APP" && mv "$APP.new" "$APP"
fi
chown -R root:root "$APP"

cd "$DATA"
[ -f trader/config.json ] || cp "$APP/trader-budget/config.example.json" trader/config.json
if [ ! -f trader/propfirm.json ]; then
  python3 "$APP/dashboard/propsim.py" init --preset ttp_day_disciplined
  # size trades to the simulated account
  python3 - <<'PY'
import json
c = json.load(open("trader/config.json")); r = json.load(open("trader/propfirm.json"))
c["budget"] = r["account_size"]
c["max_loss_per_trade_usd"] = round(r["account_size"] * 0.005, 2)          # 0.5 % a trade
c["max_daily_loss_usd"] = round(r["account_size"] * r["daily_pause_pct"] / 100 * 0.8, 2)
c["max_order_usd"] = round(r["account_size"] * 0.8, 2)
json.dump(c, open("trader/config.json", "w"), indent=2)
PY
fi
chown -R trader:trader "$DATA"

echo "== Password e notifiche ($ENVF)"
if [ ! -f "$ENVF" ]; then
  PW="$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')"
  cat > "$ENVF" <<ENV
# Password della dashboard (nome utente: qualsiasi)
DASH_PASSWORD=$PW
# Notifiche Telegram (facoltative): token da @BotFather, chat id da @userinfobot
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
# Identità per la SEC (news 8-K): "Nome Cognome email"
SEC_USER_AGENT=
ENV
  chmod 600 "$ENVF"
  echo "   Password generata: $PW   (la trovi anche in $ENVF)"
fi

echo "== Servizi"
cp "$APP/dashboard/deploy/trader-dashboard.service" "$APP/dashboard/deploy/trader-scheduler.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now trader-dashboard trader-scheduler
systemctl restart trader-dashboard trader-scheduler
[ -f "$DATA/trader/universe.txt" ] || (cd "$DATA" && runuser -u trader -- python3 "$APP/dashboard/scheduler.py" --run universe) || \
  echo "   Elenco titoli non scaricato ora: lo farà lo scheduler lunedì alle 7:00 NY."

if [ -n "$DOMAIN" ]; then
  echo "== Sito $DOMAIN"
  if systemctl is-active --quiet nginx; then
    SITE=/etc/nginx/sites-available/$DOMAIN
    if [ ! -f "$SITE" ]; then
      sed "s/DOMAIN/$DOMAIN/g" "$APP/dashboard/deploy/nginx-site.conf" > "$SITE"
      ln -sf "$SITE" /etc/nginx/sites-enabled/
    fi
    nginx -t && systemctl reload nginx
    if command -v certbot >/dev/null; then
      certbot --nginx -d "$DOMAIN" --non-interactive --agree-tos --register-unsafely-without-email --redirect || \
        echo "   certbot non è riuscito: controlla che il DNS di $DOMAIN punti a questa VPS e rilancia."
    else
      echo "   Per l'HTTPS: apt-get install -y certbot python3-certbot-nginx && certbot --nginx -d $DOMAIN"
    fi
  elif systemctl is-active --quiet caddy; then
    if ! grep -q "^$DOMAIN" /etc/caddy/Caddyfile; then
      printf '\n%s {\n\treverse_proxy 127.0.0.1:8765\n}\n' "$DOMAIN" >> /etc/caddy/Caddyfile
    fi
    caddy validate --config /etc/caddy/Caddyfile && systemctl reload caddy
  else
    echo "   Né nginx né caddy sono attivi: dimmi cosa serve l'altra webapp e aggiungo il sito a mano."
  fi
fi

echo
echo "Fatto. Dashboard: ${DOMAIN:+https://$DOMAIN }(locale: http://127.0.0.1:8765)"
echo "Log: journalctl -u trader-scheduler -f"
