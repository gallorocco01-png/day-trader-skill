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
- Gli ordini della simulazione partono solo se premi **Conferma** sull'ordine,
  e solo se trader-risk lo ha passato oggi, a mercato aperto.
- Al massimo **2 posizioni aperte insieme** e 3 operazioni al giorno (`max_open` e
  `max_trades_per_day` in `trader/propfirm.json`). Con una posizione già aperta,
  la seconda rischia la metà.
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

## Forex automatico (simulato)

È anche **un'app a parte**: apri `https://trader.zlotly.app/forex` e installala (Aggiungi a schermata Home): ha nome "Forex", icona sua e si apre solo sul forex. Stesso login, ma **le due app sono del tutto separate**: nella dashboard delle azioni non c'è niente di forex (né scheda né lavoro), e le notifiche forex arrivano solo all'app Forex. Attiva le notifiche dentro ciascuna app. In tutte e due si aggiorna tirando giù la pagina.

Nella scheda **Forex** gira una seconda prova, separata da quella sulle
azioni: un conto finto da 10.000 $ con regole tipo FTMO (obiettivo +10 %,
perdita massima giornaliera 5 %, perdita massima 10 %). Funziona **come un
conto MT5 manuale**: ogni segnale diventa un ordine (BUY/SELL, lotti, SL, TP)
e ti arriva una notifica; nella scheda Forex premi **Autorizza** (o
Rifiuta) entro 10 minuti. Dopo, stop, target e uscite sono automatici. Sono
soldi finti e non c'è nessun broker collegato. Con `"confirm": false` in
`forex.json` entra da solo.

Una strategia per settimana (`"schedule"` in `forex.json`): dal 21 al 27
dicembre solo la **A**, dal 28 dicembre al 3 gennaio solo la **B**. Ogni 5 minuti, da domenica alle 23:00 a venerdì alle 23:00 (ora
italiana), `dashboard/forexsim.py`:

- legge le candele a 5 minuti di EURUSD, GBPUSD, USDJPY, AUDUSD, USDCAD
  (Yahoo, gratis e ritardate);
- legge il calendario economico della settimana (ForexFactory): banche
  centrali, inflazione, lavoro, PIL;
- **strategia A (trend)**: su candele da 15 minuti, se la media a 20 è sopra
  quella a 50 ed entrambe salgono, compra quando il prezzo torna sulla media a
  20 e riparte (al contrario per vendere). Stop a 1,5 volte il movimento medio,
  target al doppio del rischio;
- **strategia B (apertura di Londra)**: segna massimo e minimo della notte
  (01:00-08:00) e tra le 8:00 e le 11:00 entra sulla prima chiusura fuori dal
  range. Stop a metà range, target al doppio del rischio;
- **filtro notizie**: niente entrate 30 minuti prima e dopo una notizia ad
  alto impatto sulle due valute della coppia; le posizioni aperte su quella
  coppia si chiudono 5 minuti prima;
- rischio 0,5 % a operazione, massimo 2 posizioni e 4 operazioni al giorno,
  stop per la giornata a −2,5 %, tutto chiuso alle 21:30.

Da riga di comando: `forexsim.py approve --id 3` / `reject --id 3`. `forexsim.py test` crea un ordine di prova (BUY EURUSD, rischio 10 $) che si autorizza come uno vero, anche fuori orario purché il forex sia aperto; si chiude da solo dopo 3 minuti e non conta mai nei risultati.

Le regole sono in `/var/lib/trader/trader/forex.json` (si crea da solo al
primo giro). Pausa e ripresa con il pulsante nella scheda Forex. Per
ricominciare da zero:

```bash
cd /var/lib/trader && sudo -u trader python3 /opt/day-trader-skill/dashboard/forexsim.py reset
```

I risultati sono un'approssimazione: prezzi medi ritardati, spread e
commissioni fissi. Per una sfida vera su MT5 (es. FTMO) serve un passaggio
in più: la libreria Python di MetaTrader 5 funziona solo su Windows, quindi
non su questa VPS Linux.

## Grafico di un'operazione

In tutte e due le app, toccando una posizione aperta, un ordine da autorizzare
o un'operazione chiusa (o il pulsante **📈 Grafico**) si apre il grafico a
candele da 5 minuti con entrata, stop, target e uscita. Si aggiorna ogni 15
secondi; i prezzi sono quelli gratuiti e ritardati di Yahoo.

## Doppio test forex: target vicino o lontano

Sugli stessi segnali, con lo stesso filtro notizie e lo stesso rischio per
operazione, girano **due conti simulati separati**:

- **Test A**: come prima, target a 2 volte il rischio (2R), massimo 2
  posizioni insieme e 4 operazioni al giorno.
- **Test B**: target più vicino, a 1 volta il rischio (1R), massimo 3
  posizioni insieme e 8 operazioni al giorno. Le regole di B sono quelle di
  `forex.json` con queste modifiche; si cambiano in
  `/var/lib/trader/trader/forex-b.json`, per esempio `{"target_r": 1.5}`.

Ognuno ha saldo, operazioni, giornate e freno giornaliero suoi
(`trader/state/forex.json` e `trader/state/forex-b.json`). Ogni ordine va
autorizzato a parte: le notifiche iniziano con "Test A" o "Test B". In alto
nell'app Forex ci sono tre pulsanti: **Test A**, **Test B** e **Confronto**
(risultato, operazioni, percentuale in guadagno, media in R e i due andamenti
sullo stesso grafico). R è il risultato diviso il rischio: +1 R vuol dire
aver guadagnato quanto si rischiava. Con meno di 20 operazioni per test sono
solo indizi. La pausa ferma entrambi. Da riga di comando: `--account b` (o `c`)
(per esempio `forexsim.py approve --id 3 --account b`).

## Test C: segnali da mettere a mano su Maven

Il terzo pulsante dell'app Forex, **Test C**, è per il conto Maven Instant
Funding da 5.000 $ su MT5. Le regole le ho lette su
maventrading.com/challenges/instant a dicembre 2026:

- nessun obiettivo da raggiungere;
- perdita giornaliera massima 2 % (100 $), che si azzera alle 00:00 UTC
  (l'1:00 in Italia);
- perdita massima 3 % (150 $) sotto il massimo raggiunto, guadagni aperti
  compresi;
- per il prelievo, il giorno migliore deve valere al massimo il 20 % del
  guadagno;
- rischio aperto in tutto al massimo 1 % (50 $);
- le notizie sono permesse;
- solo operazioni a mano: niente bot o copia automatica.

Ricontrollale sul loro sito prima di comprare.

Il margine sotto la perdita massima è di soli 150 $, quindi il rischio per
segnale è 12,50 $ (0,25 %). Non arrivano segnali se i limiti sono a meno di
2 operazioni perse. Ogni segnale e la sezione dell'app mostrano quanto
manca ai due limiti e la quota del giorno migliore.

**Come funziona**

- La strategia cerca un ritorno sulla media nella direzione del trend:
  - il trend a 1 ora e quello a 15 minuti devono andare nella stessa
    direzione;
  - l'ultima candela a 15 minuti tocca la media a 20 e chiude con forza
    nella direzione del trend.
- Lo stop è a 1,2 volte l'ATR e il target a 1 volta il rischio.
- Al massimo 3 segnali al giorno e 2 posizioni aperte insieme. I segnali
  arrivano solo tra le 8:00 e le 17:00.
- Niente segnali se c'è una notizia importante su una delle due valute da
  adesso fino a 105 minuti dopo. È un filtro nostro: le notizie muovono il
  prezzo a caso.
- Niente segnali anche senza calendario delle notizie, o se lo spread è
  troppo alto rispetto allo stop.
- Ogni segnale arriva come notifica **«Test C · SEGNALE BUY EURUSD»**, con
  entrata, SL, TP, lotti, ora di scadenza e risultati finora.
  - Lo metti **tu, a mano**, su Maven, con SL e TP nell'ordine.
  - Vale 10 minuti: dopo, lascialo perdere.
  - Se dopo 90 minuti non ha toccato SL o TP, arriva **«CHIUDI ORA»** e lo
    chiudi a mano.
- Il conto simulato del Test C prende ogni segnale da solo, così i numeri
  nell'app sono quelli veri della strategia.
- Nessun ordine viene mai mandato a Maven o a un broker. Nessun segnale è
  garantito: per giudicare servono almeno 20 operazioni chiuse.

I lotti sono calcolati come un conto standard: 1 lotto = 100.000 unità,
spread come nella simulazione e commissione di 5 $ per lotto. Se su Maven
lo spread è diverso, il rischio vero cambia di poco.

Le regole del Test C si cambiano in `/var/lib/trader/trader/forex-c.json`,
per esempio `{"max_trades_per_day": 2}`. Da riga di comando usa
`--account c`.

## Diario delle operazioni forex

Ogni operazione salva con sé il contesto del segnale (ora, tendenza o range,
notizia più vicina e a quanti minuti), il massimo movimento a favore e contro
(`mfe_pips`, `mae_pips`) e come è finita. Nella scheda Forex, sotto le
operazioni chiuse, c'è "Diario: cosa stiamo imparando"; da riga di comando:
`forexsim.py report` (o `report --json`). Con meno di 20 operazioni sono solo
indizi. Nessuna regola cambia da sola: le modifiche si decidono insieme.

## Regola candidata per Maven (pullback M5 nel trend H1): provata, non attiva

`forexbacktest.py` rigioca la regola sui prezzi passati con lo stesso motore dell'app (spread, commissioni, notizie
±60 minuti, massimo 3 operazioni al giorno, niente operazioni opposte sul dollaro):

    python3 dashboard/forexbacktest.py --bars CARTELLA --calendar dashboard/data/news-2026-q4.json

Dal 5 ottobre al 22 dicembre 2026: 116 operazioni, 48 % in guadagno, media -0,01R (tra -0,18R e +0,16R). È in pari,
non positiva, quindi non manda avvisi e non è tra i conti dell'app. Il calendario delle notizie passate è ricostruito
dalle date ufficiali e può non essere completo.
