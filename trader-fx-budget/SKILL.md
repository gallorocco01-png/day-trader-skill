---
name: trader-fx-budget
description: >-
  Lotti forex. Calcola quanti lotti usare in base al saldo e alla perdita
  massima, contando spread, commissione, valore del pip e margine con la
  leva. Usala per il FOREX quando l'utente dice "quanti lotti su EURUSD",
  "voglio rischiare 50 dollari", "quanto vale un pip", "quanto margine
  serve", o dopo trader-fx-exit. Per le azioni usa trader-budget.
argument-hint: "[--risk-usd 25 | --risk-pct 0.5] [--write]"
---

# trader-fx-budget

Versione forex di trader-budget. Al posto delle azioni intere ci sono i lotti: 1 lotto sono 100.000 unità, il
minimo qui è 0.01. La leva non aumenta il rischio permesso, serve solo a sapere quanto margine si blocca.

`${CLAUDE_SKILL_DIR}` è la cartella di questa skill. Accanto alle cartelle `trader-*` serve anche
`dashboard/`: lì c'è il motore, lo stesso dell'app Forex. Su Windows usa `python` al posto di `python3`.

```bash
python3 "${CLAUDE_SKILL_DIR}/fxsize.py" --write
python3 "${CLAUDE_SKILL_DIR}/fxsize.py" --risk-usd 25 --write
python3 "${CLAUDE_SKILL_DIR}/fxsize.py" --balance 5000 --risk-pct 1
```

Vale per tutte: `--json`, `--now "2026-12-22 10:15"` (ora di Roma), `--offline CARTELLA`. Gli orari sono di Roma.

## Cosa legge e cosa scrive

| file | cosa |
| --- | --- |
| `trader/fx/plan.json` | il piano di trader-fx-exit |
| `trader/fx/account.json` | il saldo del conto di prova delle skill |
| `trader/forex.json`, `trader/fx/config.json` | le regole dell'app (sola lettura) e le tue modifiche valide solo per le skill |
| `trader/fx/order.json` | con `--write`: l'ordine con i lotti e il biglietto in stile MT5 |

## I limiti

| limite | normale |
| --- | --- |
| rischio | 0.5 % del saldo se tocca lo stop, spread e commissione compresi |
| margine | al massimo il 50 % del saldo, leva 30 (20 su AUDUSD e NZDUSD, i limiti europei per i privati) |
| lotti massimi | nessuno, si imposta con `max_lots` |

Vince il più stretto, si arrotonda sempre in giù. Per cambiarli scrivi `trader/fx/config.json`, per esempio
`{"account_size": 10000, "risk_per_trade_pct": 0.5, "leverage": 30, "max_lots": 1}`. Una prop firm può avere una
leva diversa: chiedi e mettila lì.

## Passi

1. Lancialo con `--write` dopo il piano.
2. Riporta lotti, perdita allo stop, guadagno al target, valore del pip.
3. Se anche 0.01 lotti sono troppi, l'operazione non si fa.
4. Poi `/trader-fx-risk`.

## Cosa non fa mai

Non apre niente, non arrotonda in su, non aumenta i lotti per recuperare una perdita.

## Sicurezza

- È uno strumento per studiare, non è consulenza finanziaria. Un PASS dice che le regole sono rispettate, non che l'operazione è buona.
- Solo simulazione e segnali: nessuna skill `trader-fx-*` è collegata a un broker, nessuna può mandare un ordine reale.
- Un'operazione simulata si apre solo dopo un PASS di trader-fx-risk e un sì scritto dall'utente per quell'ordine.
- Nel forex con la leva la maggior parte delle persone perde soldi. Lo stop è un piano, non una garanzia.
- Mai chiedere, leggere o ripetere password o chiavi di un conto.
