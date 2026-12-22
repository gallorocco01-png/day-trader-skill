---
name: trader-fx-scanner
description: >-
  Scanner forex. Cerca segnali long e short sulle coppie col dollaro
  (EURUSD, GBPUSD, USDJPY, AUDUSD, USDCAD, USDCHF, NZDUSD): ritorno alla
  media in trend, rottura del range asiatico, massimi e minimi di 20 giorni,
  ipervenduto e ipercomprato, con il filtro notizie. Usala per il FOREX
  quando l'utente dice "scansiona il forex", "quale coppia guardo oggi",
  "segnali su EURUSD", "cosa si muove tra le valute". Per le azioni usa
  trader-scanner.
argument-hint: "[now|daily] [--pairs EURUSD ...]"
---

# trader-fx-scanner

Versione forex di trader-scanner. Le azioni sono migliaia, le coppie che contano sono poche: qui non si cerca
l'ago nel pagliaio, si guarda se una delle coppie principali ha un segnale adesso, al rialzo o al ribasso.

`${CLAUDE_SKILL_DIR}` è la cartella di questa skill. Accanto alle cartelle `trader-*` serve anche
`dashboard/`: lì c'è il motore, lo stesso dell'app Forex. Su Windows usa `python` al posto di `python3`.

```bash
python3 "${CLAUDE_SKILL_DIR}/fxscan.py" now --write
python3 "${CLAUDE_SKILL_DIR}/fxscan.py" daily
python3 "${CLAUDE_SKILL_DIR}/fxscan.py" now --pairs EURUSD GBPUSD
```

Vale per tutte: `--json`, `--now "2026-12-22 10:15"` (ora di Roma), `--offline CARTELLA`. Gli orari sono di Roma.

## Cosa legge e cosa scrive

| file | cosa |
| --- | --- |
| Yahoo Finance | prezzi gratuiti e non ufficiali, possono essere in ritardo |
| `trader/fx/calendar.json` | calendario ForexFactory, riletto al massimo una volta all'ora |
| `trader/forex.json`, `trader/fx/config.json` | le regole dell'app (sola lettura) e le tue modifiche valide solo per le skill |
| `trader/fx/watchlist.json` | con `--write`: i segnali trovati, per trader-fx-news e trader-fx-entry |

## I segnali

| scansione | regola |
| --- | --- |
| `now`, trend | media 20 sopra la 50 ed entrambe in salita, il prezzo torna alla 20 e richiude sopra (al contrario per vendere), candele da 15 minuti |
| `now`, london | prima chiusura a 15 minuti fuori dal range 01:00-08:00, tra le 08:00 e le 11:00, range tra 15 e 80 pip |
| `daily` | chiusura oltre il massimo o il minimo di 20 giorni, ritorno sopra o sotto la media a 20, RSI sotto 30 o sopra 70 |

I primi due sono esattamente quelli dell'app Forex. La bandiera delle azioni (corsa del 10 %) non c'è: le
valute non fanno quei movimenti, al suo posto c'è il ritorno alla media.

## Passi

1. Lancia `now --write` tra le 08:00 e le 18:00, `daily` la mattina per il quadro generale.
2. Riporta solo le righe con l'asterisco: coppia, direzione, prezzo, regola. Se non ce ne sono, dillo e basta.
3. Se il calendario notizie non è disponibile, dillo.
4. Poi `/trader-fx-news` e `/trader-fx-entry`.

## Cosa non fa mai

Non dice di comprare o vendere, non inventa segnali quando non ce ne sono, non segue coppie senza dollaro.

## Sicurezza

- È uno strumento per studiare, non è consulenza finanziaria. Un PASS dice che le regole sono rispettate, non che l'operazione è buona.
- Solo simulazione e segnali: nessuna skill `trader-fx-*` è collegata a un broker, nessuna può mandare un ordine reale.
- Un'operazione simulata si apre solo dopo un PASS di trader-fx-risk e un sì scritto dall'utente per quell'ordine.
- Nel forex con la leva la maggior parte delle persone perde soldi. Lo stop è un piano, non una garanzia.
- Mai chiedere, leggere o ripetere password o chiavi di un conto.
