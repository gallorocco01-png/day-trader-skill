---
name: trader-fx-news
description: >-
  Notizie forex. Legge il calendario economico (banche centrali, inflazione,
  lavoro, PIL) e dice per ogni coppia se è bloccata da una notizia
  importante e fino a quando; con --banks legge i comunicati di Fed, BCE e
  Bank of England. Usala per il FOREX quando l'utente dice "che notizie ci
  sono oggi sul dollaro", "posso entrare su EURUSD", "calendario economico",
  "quando parla la Fed", "perché si muove l'euro". Per le azioni usa trader-
  news.
argument-hint: "[--pairs EURUSD ...] [--hours 24] [--banks]"
---

# trader-fx-news

Versione forex di trader-news. Una valuta non ha un'azienda dietro: la muovono i dati economici e le banche
centrali, a orari noti in anticipo. Quindi qui la domanda non è "cosa è successo" ma "cosa sta per uscire".

`${CLAUDE_SKILL_DIR}` è la cartella di questa skill. Accanto alle cartelle `trader-*` serve anche
`dashboard/`: lì c'è il motore, lo stesso dell'app Forex. Su Windows usa `python` al posto di `python3`.

```bash
python3 "${CLAUDE_SKILL_DIR}/fxnews.py"
python3 "${CLAUDE_SKILL_DIR}/fxnews.py" --pairs EURUSD --hours 48 --medium
python3 "${CLAUDE_SKILL_DIR}/fxnews.py" --banks
```

Vale per tutte: `--json`, `--now "2026-12-22 10:15"` (ora di Roma), `--offline CARTELLA`. Gli orari sono di Roma.

## Cosa legge e cosa scrive

| file | cosa |
| --- | --- |
| `trader/fx/calendar.json` | calendario ForexFactory, riletto al massimo una volta all'ora |
| feed RSS di Fed, BCE, Bank of England | i comunicati ufficiali, con `--banks` |
| `trader/fx/watchlist.json` | le coppie da guardare, se non le indichi |
| `trader/forex.json`, `trader/fx/config.json` | le regole dell'app (sola lettura) e le tue modifiche valide solo per le skill |

## La regola

Da 30 minuti prima a 30 minuti dopo una notizia di impatto alto su una delle due valute la coppia è bloccata per
nuove entrate. L'app e trader-fx-broker chiudono anche le posizioni aperte 5 minuti prima. Il calendario dà
stime e valori precedenti, non i risultati: per il risultato apri la fonte ufficiale.

## Passi

1. Lancia lo script per le coppie della watchlist o quelle chieste.
2. Di' prima quali coppie sono bloccate e fino a quando, poi le prossime notizie importanti.
3. Se chiede perché una coppia si muove, usa `--banks` e una ricerca sul web, apri la fonte, citala con il link.
4. Se il calendario non si legge, la risposta prudente è: meglio non entrare.

## Cosa non fa mai

Non dice che una notizia farà salire o scendere una valuta, non riporta un titolo come fatto senza aver aperto la fonte.

## Sicurezza

- È uno strumento per studiare, non è consulenza finanziaria. Un PASS dice che le regole sono rispettate, non che l'operazione è buona.
- Solo simulazione e segnali: nessuna skill `trader-fx-*` è collegata a un broker, nessuna può mandare un ordine reale.
- Un'operazione simulata si apre solo dopo un PASS di trader-fx-risk e un sì scritto dall'utente per quell'ordine.
- Nel forex con la leva la maggior parte delle persone perde soldi. Lo stop è un piano, non una garanzia.
- Mai chiedere, leggere o ripetere password o chiavi di un conto.
