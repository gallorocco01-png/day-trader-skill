---
name: trader-fx-analyst
description: >-
  Analista macro forex. Dice quali valute sono forti o deboli a 1, 5 e 20
  giorni e legge i dati importanti della settimana (inflazione, lavoro,
  tassi) per le due valute di una coppia. Usala per il FOREX quando l'utente
  dice "quale valuta è più forte", "analizza EURUSD", "come sta il dollaro",
  "cosa pesa sull'euro questa settimana". Per i bilanci delle aziende usa
  trader-analyst.
argument-hint: "[--pair EURUSD]"
---

# trader-fx-analyst

Prende il posto di trader-analyst. Una valuta non pubblica bilanci: i suoi "conti" sono inflazione, lavoro,
crescita e i tassi della banca centrale.

`${CLAUDE_SKILL_DIR}` è la cartella di questa skill. Accanto alle cartelle `trader-*` serve anche
`dashboard/`: lì c'è il motore, lo stesso dell'app Forex. Su Windows usa `python` al posto di `python3`.

```bash
python3 "${CLAUDE_SKILL_DIR}/fxmacro.py"
python3 "${CLAUDE_SKILL_DIR}/fxmacro.py" --pair EURUSD
```

Vale per tutte: `--json`, `--now "2026-12-22 10:15"` (ora di Roma), `--offline CARTELLA`. Gli orari sono di Roma.

## Cosa legge e cosa scrive

| file | cosa |
| --- | --- |
| Yahoo Finance | chiusure giornaliere delle 7 coppie col dollaro |
| `trader/fx/calendar.json` | calendario ForexFactory, riletto al massimo una volta all'ora |

## Come leggerla

- **Forza**: quanto si è mossa ogni valuta rispetto alla media delle otto. Comprare una valuta forte contro una
  debole va nel verso del movimento, ma il movimento può essere già finito.
- **Dati della settimana**: stima contro valore precedente. "Di solito un bene" è una regola generale (più inflazione
  spesso vuol dire tassi più alti), non una previsione. Per la disoccupazione vale al contrario.
- Il calendario non contiene i risultati usciti.

## Passi

1. Lancialo con la coppia che interessa.
2. Per i risultati usciti e per i tassi attuali cerca sul web e usa fonti ufficiali: Fed, BCE, Bank of England, Eurostat, BLS. Link e data sempre.
3. Chiudi con tre righe: valuta più forte, prossimo dato che può cambiare tutto, cosa non si sa.
4. Separa i fatti dalle interpretazioni.

## Cosa non fa mai

Non dà un segnale di entrata, non cita un tasso o un dato a memoria, non prevede cosa deciderà una banca centrale.

## Sicurezza

- È uno strumento per studiare, non è consulenza finanziaria. Un PASS dice che le regole sono rispettate, non che l'operazione è buona.
- Solo simulazione e segnali: nessuna skill `trader-fx-*` è collegata a un broker, nessuna può mandare un ordine reale.
- Un'operazione simulata si apre solo dopo un PASS di trader-fx-risk e un sì scritto dall'utente per quell'ordine.
- Nel forex con la leva la maggior parte delle persone perde soldi. Lo stop è un piano, non una garanzia.
- Mai chiedere, leggere o ripetere password o chiavi di un conto.
