---
name: trader-fx-timemachine
description: >-
  Macchina del tempo forex. Rigioca 10.000 volte il resto della giornata con
  le candele vere della coppia e mostra come sono finiti gli ultimi segnali
  della stessa strategia, anche confrontando target 1R, 1.5R e 2R. Usala per
  il FOREX quando l'utente dice "che probabilità ha questa operazione su
  EURUSD", "backtest forex", "meglio 1R o 2R", "simula questo trade sul
  cambio". Per le azioni usa trader-timemachine.
argument-hint: "[run|history] [--targets 1 1.5 2]"
---

# trader-fx-timemachine

Versione forex di trader-timemachine, con la stessa simulazione. La giornata va dalle 08:00 alle 21:30 invece
che dalle 9:30 alle 16:00 di New York.

`${CLAUDE_SKILL_DIR}` è la cartella di questa skill. Accanto alle cartelle `trader-*` serve anche
`dashboard/`: lì c'è il motore, lo stesso dell'app Forex. Su Windows usa `python` al posto di `python3`.

```bash
python3 "${CLAUDE_SKILL_DIR}/fxtime.py" run
python3 "${CLAUDE_SKILL_DIR}/fxtime.py" history
python3 "${CLAUDE_SKILL_DIR}/fxtime.py" history --pairs EURUSD GBPUSD --targets 1 1.5 2
```

Vale per tutte: `--json`, `--now "2026-12-22 10:15"` (ora di Roma), `--offline CARTELLA`. Gli orari sono di Roma.

## Cosa legge e cosa scrive

| file | cosa |
| --- | --- |
| `trader/fx/plan.json` | il piano di trader-fx-exit |
| Yahoo Finance | circa 60 giorni di candele da 5 minuti |
| `trader/fx/timemachine.json` | il risultato di `run` |

## Come leggerla

- **Prima il target / prima lo stop / nessuno dei due**: su 10.000 serate simulate, candela per candela, pescando
  dalle giornate vere alla stessa ora. Se una candela tocca entrambi conta lo stop.
- **Pareggio**: con un target a 2R basta vincere circa 1 volta su 3, a 1R serve 1 su 2. Il verdetto confronta con questo.
- **Le volte vere**: gli stessi segnali negli ultimi 60 giorni, con spread e commissioni pagati, uno alla volta per coppia.
- Sotto le 20 operazioni i numeri sono solo un indizio. "Può essere un caso": la media è troppo vicina a zero per
  dire che la strategia guadagna o perde.
- Il calendario delle notizie passate non è gratuito: il passato **non** è filtrato per notizie, l'app invece sì.

## Passi

1. `run` dopo il piano, `history` per confrontare i target.
2. Riporta le tre percentuali e il verdetto così come sono, anche quando è testa o croce.
3. Di' quante operazioni ci sono dietro a una media.
4. Se `run` è contrario al piano, dillo chiaramente.

## Cosa non fa mai

Non prevede il futuro, non cambia le regole dell'app, non sceglie il target più bello del passato come se fosse una garanzia.

## Sicurezza

- È uno strumento per studiare, non è consulenza finanziaria. Un PASS dice che le regole sono rispettate, non che l'operazione è buona.
- Solo simulazione e segnali: nessuna skill `trader-fx-*` è collegata a un broker, nessuna può mandare un ordine reale.
- Un'operazione simulata si apre solo dopo un PASS di trader-fx-risk e un sì scritto dall'utente per quell'ordine.
- Nel forex con la leva la maggior parte delle persone perde soldi. Lo stop è un piano, non una garanzia.
- Mai chiedere, leggere o ripetere password o chiavi di un conto.
