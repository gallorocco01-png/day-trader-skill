---
name: trader-fx-exit
description: >-
  Stop e target forex, prima di entrare, long o short, in pip. Usa lo stop
  della strategia oppure pips, ATR o un prezzo, conta lo spread nel rischio
  e mette il target a 2R. Usala per il FOREX quando l'utente dice "dove
  metto lo stop su EURUSD", "quanti pip di stop", "stop e take profit",
  "rischio rendimento", o dopo trader-fx-entry. Per le azioni usa trader-
  exit.
argument-hint: "[--stop signal|pips:X|atr:K|price:X] [--target 2R|price:X]"
---

# trader-fx-exit

Versione forex di trader-exit. Stop e target si decidono prima, si scrivono e non si allargano più. Le
distanze sono in pip (0.0001, oppure 0.01 per le coppie con lo yen) e funziona anche al ribasso.

`${CLAUDE_SKILL_DIR}` è la cartella di questa skill. Accanto alle cartelle `trader-*` serve anche
`dashboard/`: lì c'è il motore, lo stesso dell'app Forex. Su Windows usa `python` al posto di `python3`.

```bash
python3 "${CLAUDE_SKILL_DIR}/fxexit.py" plan --write
python3 "${CLAUDE_SKILL_DIR}/fxexit.py" plan --stop atr:1.5 --target 1.5R --write
python3 "${CLAUDE_SKILL_DIR}/fxexit.py" plan --pair EURUSD --side short --stop pips:15
python3 "${CLAUDE_SKILL_DIR}/fxexit.py" show
```

Vale per tutte: `--json`, `--now "2026-12-22 10:15"` (ora di Roma), `--offline CARTELLA`. Gli orari sono di Roma.

## Cosa legge e cosa scrive

| file | cosa |
| --- | --- |
| `trader/fx/entry.json` | l'entrata di trader-fx-entry, valida 10 minuti |
| Yahoo Finance | prezzi gratuiti e non ufficiali, possono essere in ritardo |
| `trader/forex.json`, `trader/fx/config.json` | le regole dell'app (sola lettura) e le tue modifiche valide solo per le skill |
| `trader/fx/plan.json` | con `--write`: entrata, stop, target, pip e R |

## Gli stop

| stop | dove va |
| --- | --- |
| `signal` | quello della strategia: 1.5 ATR per il trend, metà del range asiatico per london. È il normale |
| `pips:X` | X pip dal prezzo |
| `atr:K` | K volte l'ATR a 15 minuti. È il normale quando non c'è un segnale |
| `price:X` | il prezzo che scegli |

Lo spread si paga entrando, quindi fa parte del rischio: lo stop in pip mostrato lo comprende. Il target è a 2R se
non dici altro. Rifiuta uno stop dalla parte sbagliata o più vicino di 4 spread, e i piani dopo le 21:30.

## Passi

1. Lancialo appena trader-fx-entry dà il segnale.
2. Leggi entrata, stop, target, pip e R.
3. Se rifiuta, spiega il motivo in una frase. Non allargare niente da solo.
4. Poi `/trader-fx-timemachine` e `/trader-fx-budget`.

## Cosa non fa mai

Non calcola i lotti, non apre niente, non allarga uno stop per far passare un piano.

## Sicurezza

- È uno strumento per studiare, non è consulenza finanziaria. Un PASS dice che le regole sono rispettate, non che l'operazione è buona.
- Solo simulazione e segnali: nessuna skill `trader-fx-*` è collegata a un broker, nessuna può mandare un ordine reale.
- Un'operazione simulata si apre solo dopo un PASS di trader-fx-risk e un sì scritto dall'utente per quell'ordine.
- Nel forex con la leva la maggior parte delle persone perde soldi. Lo stop è un piano, non una garanzia.
- Mai chiedere, leggere o ripetere password o chiavi di un conto.
