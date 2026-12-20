# Dashboard di trading (VPS)

Una webapp che tiene sotto controllo le 11 skill `trader-*` e una sfida
prop firm **simulata**, sempre accesa sulla VPS anche quando il PC è spento.

Cosa fa, da sola, nei giorni di borsa (orari di New York):

| quando | cosa |
| --- | --- |
| lunedì 7:00 | scarica l'elenco dei titoli USA |
| 8:45 | scanner pre-market |
| 9:50 e 10:15 | scanner rotture dell'opening range |
| ogni 5 min, 9:50-11:30 | controlla se un titolo della watchlist ha dato l'entrata |
| ogni 15 min, 7:00-16:30 | notizie Yahoo e 8-K della SEC |
| ogni 2 min, 9:30-16:05 | alert di prezzo (stop, target, chiusura) |
| ogni minuto, 9:30-16:05 | sfida simulata: stop, target, fine giornata e regole |

Quando un titolo della watchlist dà l'entrata, la VPS prepara da sola tutto
l'ordine (stop e target, Time Machine, quantità, controllo del rischio) e ti
manda una **notifica dalla webapp**: "Ordine pronto: compra 8 TSLA, stop…,
target…". Notifiche anche per gli avvisi di prezzo e le posizioni chiuse.

## Cosa NON fa

- **Non è collegata a nessun broker e non può mandare ordini veri.** Per la
  sfida Trade The Pool l'ordine lo inserisci tu in TraderEvolution: la
  valutazione deve essere manuale.
- Gli ordini della simulazione partono solo se scrivi `CONFERMO` sull'ordine,
  e solo se trader-risk lo ha passato oggi, a mercato aperto.
- I prezzi sono quelli gratuiti e ritardati di Yahoo: l'esito simulato è
  un'approssimazione.

## Installazione (Ubuntu o Debian, es. VPS OVH)

1. Nel pannello DNS del dominio aggiungi un record **A**: nome `trader`,
   valore l'IP della VPS (es. `trader.zlotly.app`).
2. Sulla VPS:

```bash
git clone -b claude/project-thread-x9c8lj https://github.com/gallorocco01-png/day-trader-skill.git
cd day-trader-skill
sudo bash dashboard/deploy/install.sh trader.zlotly.app
```

Lo script:

- crea l'utente `trader` e la cartella dati `/var/lib/trader`;
- crea la sfida simulata (Trade The Pool Day Disciplined, 5.000 $) e adatta
  `trader/config.json` al conto (rischio 0,5 % a trade);
- genera la password della dashboard e la stampa (sta in `/etc/trader-dashboard.env`);
- avvia due servizi: `trader-dashboard` e `trader-scheduler`;
- **aggiunge solo un nuovo sito** per il sottodominio in nginx o Caddy (non
  tocca l'altra webapp) e chiede il certificato HTTPS.

Apri `https://trader.zlotly.app`, utente qualsiasi, la password stampata.

## Installare la webapp e attivare le notifiche

- **Android / PC (Chrome o Edge)**: apri `https://trader.zlotly.app`, menu del
  browser → "Installa app" (o "Aggiungi a schermata Home"), poi premi
  **🔔 Attiva notifiche** in alto e consenti.
- **iPhone (iOS 16.4 o più recente)**: apri il sito in Safari, Condividi →
  "Aggiungi alla schermata Home", apri Trader dall'icona e premi
  **🔔 Attiva notifiche**. Da Safari normale Apple non consente le notifiche.

Ripeti su ogni dispositivo. In Sistema → Notifiche c'è "Manda una prova".

Per gli 8-K della SEC compila `SEC_USER_AGENT` ("Nome Cognome email") in
`/etc/trader-dashboard.env`, poi `sudo systemctl restart trader-scheduler`.

## Cambiare le regole della sfida

`/var/lib/trader/trader/propfirm.json`. Modelli pronti:

```bash
cd /var/lib/trader
sudo -u trader python3 /opt/day-trader-skill/dashboard/propsim.py init --preset ttp_day_flex --force
sudo -u trader python3 /opt/day-trader-skill/dashboard/propsim.py reset
```

Le regole Trade The Pool sono copiate dalle pagine pubbliche a dicembre 2026:
verificale sul loro sito prima di comprare la sfida.

## Aggiornare

```bash
cd day-trader-skill && git pull && sudo bash dashboard/deploy/install.sh trader.zlotly.app
```

I dati, la password e le regole restano.

## Problemi

```bash
systemctl status trader-dashboard trader-scheduler
journalctl -u trader-scheduler -f
```

Nella pagina, la sezione "Pianificatore" mostra l'ultima esecuzione e
l'output di ogni lavoro, con il pulsante "Esegui ora".
