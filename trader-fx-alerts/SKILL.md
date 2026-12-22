---
name: trader-fx-alerts
description: >-
  Avvisi forex. Suona quando una coppia tocca un prezzo, uno stop o un
  target, prima di una notizia importante, all'apertura di Tokyo, Londra o
  New York, o a un orario. Usala per il FOREX quando l'utente dice "avvisami
  se EURUSD arriva a 1.1750", "avvisami prima della notizia", "a che ora
  apre Londra", "tieni d'occhio lo stop su GBPUSD". Per le azioni usa
  trader-alerts.
argument-hint: "add|list|check|remove|sessions"
---

# trader-fx-alerts

Versione forex di trader-alerts. Il forex non ha una campanella: ha tre sessioni che si danno il cambio, e
le ore più vive sono quelle in cui Londra e New York sono aperte insieme.

`${CLAUDE_SKILL_DIR}` è la cartella di questa skill. Accanto alle cartelle `trader-*` serve anche
`dashboard/`: lì c'è il motore, lo stesso dell'app Forex. Su Windows usa `python` al posto di `python3`.

```bash
python3 "${CLAUDE_SKILL_DIR}/fxalerts.py" sessions
python3 "${CLAUDE_SKILL_DIR}/fxalerts.py" add price EURUSD above 1.1750
python3 "${CLAUDE_SKILL_DIR}/fxalerts.py" add news EURUSD --minutes 30
python3 "${CLAUDE_SKILL_DIR}/fxalerts.py" add session london
python3 "${CLAUDE_SKILL_DIR}/fxalerts.py" add trades
python3 "${CLAUDE_SKILL_DIR}/fxalerts.py" check
python3 "${CLAUDE_SKILL_DIR}/fxalerts.py" list
```

Vale per tutte: `--json`, `--now "2026-12-22 10:15"` (ora di Roma), `--offline CARTELLA`. Gli orari sono di Roma.

## Cosa legge e cosa scrive

| file | cosa |
| --- | --- |
| Yahoo Finance | prezzi gratuiti e non ufficiali, possono essere in ritardo |
| `trader/fx/calendar.json` | calendario ForexFactory, riletto al massimo una volta all'ora |
| `trader/fx/account.json` | stop e target delle posizioni di prova, con `add trades` |
| `trader/fx/alerts.json` | gli avvisi e cosa ha già suonato |

## Regole

- Un avviso di prezzo suona una volta sola. `check` guarda tutte le candele dall'ultimo controllo, quindi un prezzo
  toccato e poi lasciato suona lo stesso.
- Se i prezzi non si leggono lo dice, e al controllo dopo recupera.
- Tokyo apre alle 9 locali, Londra e New York alle 8 locali: a marzo e a ottobre l'ora di New York vista da Roma
  cambia per qualche settimana, lo script ne tiene conto.
- Gli avvisi suonano solo quando qualcuno lancia `check`: per averli sul telefono ci sono le notifiche dell'app Forex.

## Passi

1. Aggiungi l'avviso e rileggilo all'utente.
2. Per tenerlo acceso usa `/loop 5m` con `check`, finché la chat resta aperta.
3. Quando suona, riporta la riga e basta.

## Cosa non fa mai

Non apre e non chiude niente: per aggiornare le posizioni di prova c'è `trader-fx-broker update`.

## Sicurezza

- È uno strumento per studiare, non è consulenza finanziaria. Un PASS dice che le regole sono rispettate, non che l'operazione è buona.
- Solo simulazione e segnali: nessuna skill `trader-fx-*` è collegata a un broker, nessuna può mandare un ordine reale.
- Un'operazione simulata si apre solo dopo un PASS di trader-fx-risk e un sì scritto dall'utente per quell'ordine.
- Nel forex con la leva la maggior parte delle persone perde soldi. Lo stop è un piano, non una garanzia.
- Mai chiedere, leggere o ripetere password o chiavi di un conto.
