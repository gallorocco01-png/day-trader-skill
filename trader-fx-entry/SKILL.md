---
name: trader-fx-entry
description: >-
  Momento di entrata forex, long o short. Controlla una coppia candela per
  candela (15 minuti) e dice se entrare adesso, aspettare o lasciar perdere,
  con il filtro notizie e gli orari. Usala per il FOREX quando l'utente dice
  "dimmi quando entrare su EURUSD", "ha rotto il range asiatico", "guarda
  GBPUSD", "avvisami se rompe 1.1750", o dopo trader-fx-scanner. Per le
  azioni usa trader-entry.
argument-hint: "check EURUSD [--setup trend|london] [--level X --side long]"
---

# trader-fx-entry

Versione forex di trader-entry. L'apertura di New York non c'è: al posto dell'opening range si usa il range
asiatico, e si può entrare anche al ribasso.

`${CLAUDE_SKILL_DIR}` è la cartella di questa skill. Accanto alle cartelle `trader-*` serve anche
`dashboard/`: lì c'è il motore, lo stesso dell'app Forex. Su Windows usa `python` al posto di `python3`.

```bash
python3 "${CLAUDE_SKILL_DIR}/fxentry.py" check EURUSD
python3 "${CLAUDE_SKILL_DIR}/fxentry.py" check EURUSD --level 1.1750 --side long
python3 "${CLAUDE_SKILL_DIR}/fxentry.py" watch EURUSD --every 60 --until 11:00
python3 "${CLAUDE_SKILL_DIR}/fxentry.py" watchlist
```

Vale per tutte: `--json`, `--now "2026-12-22 10:15"` (ora di Roma), `--offline CARTELLA`. Gli orari sono di Roma.

## Cosa legge e cosa scrive

| file | cosa |
| --- | --- |
| Yahoo Finance | prezzi gratuiti e non ufficiali, possono essere in ritardo |
| `trader/fx/calendar.json` | calendario ForexFactory, riletto al massimo una volta all'ora |
| `trader/fx/watchlist.json` | le coppie dello scanner, con `watchlist` |
| `trader/fx/entry.json` | all'entrata: coppia, direzione, prezzo, stop della strategia. Vale 10 minuti |

## Le risposte

| stato | significato |
| --- | --- |
| segnale | si entra adesso: l'ultima candela completa ha confermato |
| in attesa | la regola non è ancora scattata |
| bloccato dalla notizia | c'era il segnale, ma sta per uscire (o è appena uscita) una notizia importante |
| fuori orario | si entra solo tra le 08:00 e le 18:00 |
| rottura già avvenuta | troppo tardi: non si insegue il prezzo |

Un prezzo più vecchio di 15 minuti o il mercato chiuso danno un errore, non un segnale.

## Passi

1. `check` per una risposta subito, `watch` per aspettare.
2. Riporta lo stato e, se c'è, direzione e prezzo.
3. All'entrata passa subito a `/trader-fx-exit`: il segnale vale 10 minuti.

## Cosa non fa mai

Non apre niente, non entra su una candela ancora in corso, non insegue una rottura già avvenuta.

## Sicurezza

- È uno strumento per studiare, non è consulenza finanziaria. Un PASS dice che le regole sono rispettate, non che l'operazione è buona.
- Solo simulazione e segnali: nessuna skill `trader-fx-*` è collegata a un broker, nessuna può mandare un ordine reale.
- Un'operazione simulata si apre solo dopo un PASS di trader-fx-risk e un sì scritto dall'utente per quell'ordine.
- Nel forex con la leva la maggior parte delle persone perde soldi. Lo stop è un piano, non una garanzia.
- Mai chiedere, leggere o ripetere password o chiavi di un conto.
