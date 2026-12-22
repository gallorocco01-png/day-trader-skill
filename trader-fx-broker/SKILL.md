---
name: trader-fx-broker
description: >-
  Broker forex SIMULATO. Dopo il PASS e un sì scritto apre l'operazione sul
  conto di prova delle skill, segue stop, target, notizie e chiusura serale,
  e tiene il diario. Nessun collegamento a un broker vero. Usala per il
  FOREX quando l'utente dice "apri l'operazione di prova su EURUSD", "chiudi
  la posizione forex", "come va il conto di prova forex", "diario forex", o
  dopo trader-fx-risk. Per le azioni usa trader-broker.
argument-hint: "show|approve|update|close|status|log"
---

# trader-fx-broker

Versione forex di trader-broker, ma solo simulata: non esiste nessun comando che mandi un ordine reale. Il
conto è separato da Test A e Test B dell'app Forex, che non vengono mai toccati.

`${CLAUDE_SKILL_DIR}` è la cartella di questa skill. Accanto alle cartelle `trader-*` serve anche
`dashboard/`: lì c'è il motore, lo stesso dell'app Forex. Su Windows usa `python` al posto di `python3`.

```bash
python3 "${CLAUDE_SKILL_DIR}/fxbroker.py" show
python3 "${CLAUDE_SKILL_DIR}/fxbroker.py" approve --reply "sì"
python3 "${CLAUDE_SKILL_DIR}/fxbroker.py" update
python3 "${CLAUDE_SKILL_DIR}/fxbroker.py" close --id 3
python3 "${CLAUDE_SKILL_DIR}/fxbroker.py" status
python3 "${CLAUDE_SKILL_DIR}/fxbroker.py" log
```

Vale per tutte: `--json`, `--now "2026-12-22 10:15"` (ora di Roma), `--offline CARTELLA`. Gli orari sono di Roma.

## Cosa legge e cosa scrive

| file | cosa |
| --- | --- |
| `trader/fx/order.json`, `trader/fx/risk.json` | l'ordine e il suo PASS |
| Yahoo Finance | prezzi gratuiti e non ufficiali, possono essere in ritardo |
| `trader/fx/calendar.json` | calendario ForexFactory, riletto al massimo una volta all'ora |
| `trader/fx/account.json` | conto di prova: saldo, posizioni, operazioni chiuse |

## Come funziona

- `show` mostra il biglietto in stile MT5 e dice se è PRONTO.
- `approve` vuole la risposta dell'utente **parola per parola**. Vale solo un sì chiaro ("sì", "sì confermo",
  "sì compra EURUSD"); "ok", "va bene", "sì ma..." non valgono. Mai scrivere un sì al posto suo.
- Apre al prezzo del momento, con stop e target fermi dove li ha messi il piano. Se il prezzo si è spostato di oltre
  il 20 % del rischio, si rifà il piano. I controlli di trader-fx-risk vengono ripetuti in quel momento.
- `update` recupera quello che è successo dall'ultima volta, a passi di 5 minuti: stop, target, chiusura 5 minuti prima
  di una notizia, chiusura delle 21:30. Se una candela tocca stop e target conta lo stop. Il calendario copre solo la
  settimana in corso, quindi conviene lanciarlo almeno una volta al giorno.

## Passi

1. `show`, poi chiedi: "Apro questa operazione simulata? Rispondi sì o no."
2. `approve --reply` con le sue parole. Se non è accettato, chiedi di nuovo.
3. Proponi `/trader-fx-alerts` per stop, target e notizie.
4. `update` quando chiede come va, `log` per il diario: sotto 20 operazioni sono solo indizi.

## Cosa non fa mai

Non manda ordini veri, non si collega a MT5, cTrader o altri conti, non apre due operazioni con un solo sì, non parte da un'attività programmata.

## Sicurezza

- È uno strumento per studiare, non è consulenza finanziaria. Un PASS dice che le regole sono rispettate, non che l'operazione è buona.
- Solo simulazione e segnali: nessuna skill `trader-fx-*` è collegata a un broker, nessuna può mandare un ordine reale.
- Un'operazione simulata si apre solo dopo un PASS di trader-fx-risk e un sì scritto dall'utente per quell'ordine.
- Nel forex con la leva la maggior parte delle persone perde soldi. Lo stop è un piano, non una garanzia.
- Mai chiedere, leggere o ripetere password o chiavi di un conto.
