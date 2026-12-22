---
name: trader-fx-risk
description: >-
  Controllo del rischio forex: PASS o BLOCK. Verifica l'ordine contro le
  regole dell'app (orari, notizie, posizioni aperte, freno giornaliero) e
  quelle proprie del forex (margine, stessa scommessa sul dollaro). Usala
  per il FOREX quando l'utente dice "posso fare questa operazione sul
  cambio", "controlla il rischio su EURUSD", "sono troppo esposto sul
  dollaro", o dopo trader-fx-budget. Per le azioni usa trader-risk.
argument-hint: ""
---

# trader-fx-risk

Versione forex di trader-risk. Ultimo controllo prima di un'operazione simulata: se una regola non passa, o
non si può verificare, la risposta è BLOCK con il motivo.

`${CLAUDE_SKILL_DIR}` è la cartella di questa skill. Accanto alle cartelle `trader-*` serve anche
`dashboard/`: lì c'è il motore, lo stesso dell'app Forex. Su Windows usa `python` al posto di `python3`.

```bash
python3 "${CLAUDE_SKILL_DIR}/fxrisk.py"
```

Vale per tutte: `--json`, `--now "2026-12-22 10:15"` (ora di Roma), `--offline CARTELLA`. Gli orari sono di Roma.

## Cosa legge e cosa scrive

| file | cosa |
| --- | --- |
| `trader/fx/order.json` | l'ordine di trader-fx-budget |
| `trader/fx/account.json` | posizioni e risultati del conto di prova, prima aggiornato |
| `trader/fx/calendar.json` | calendario ForexFactory, riletto al massimo una volta all'ora |
| `trader/forex.json`, `trader/fx/config.json` | le regole dell'app (sola lettura) e le tue modifiche valide solo per le skill |
| `trader/fx/risk.json` | il verdetto, valido 10 minuti e solo per quell'ordine esatto |

## Cosa controlla

- L'ordine non è cambiato dopo il calcolo e il piano ha meno di 10 minuti.
- Stop e target dalla parte giusta, target almeno 1R.
- Perdita allo stop entro lo 0.5 % del saldo, ricalcolata qui.
- Orario 08:00-18:00, niente nei giorni di festa, massimo 2 posizioni e 4 operazioni al giorno.
- Nessuna notizia importante entro 30 minuti. Se il calendario non si legge: BLOCK.
- Se vanno male tutte le posizioni aperte più questa, la giornata resta sopra il freno del -2.5 %.
- Margine totale entro il 50 % del saldo.
- **Stessa scommessa sul dollaro**: comprare EURUSD e GBPUSD è quasi la stessa operazione due volte. Il rischio
  sommato nella stessa direzione non può superare l'1 %.

## Passi

1. Lancialo subito dopo trader-fx-budget.
2. PASS: riporta gli avvisi e passa a `/trader-fx-broker`. BLOCK: riporta tutti i motivi.
3. Non proporre mai di aggirare un BLOCK. Una regola la cambia l'utente, a mercato fermo.

## Cosa non fa mai

Non apre niente, non dà PASS quando mancano dati, non giudica se l'operazione è bella.

## Sicurezza

- È uno strumento per studiare, non è consulenza finanziaria. Un PASS dice che le regole sono rispettate, non che l'operazione è buona.
- Solo simulazione e segnali: nessuna skill `trader-fx-*` è collegata a un broker, nessuna può mandare un ordine reale.
- Un'operazione simulata si apre solo dopo un PASS di trader-fx-risk e un sì scritto dall'utente per quell'ordine.
- Nel forex con la leva la maggior parte delle persone perde soldi. Lo stop è un piano, non una garanzia.
- Mai chiedere, leggere o ripetere password o chiavi di un conto.
