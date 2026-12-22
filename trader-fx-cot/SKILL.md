---
name: trader-fx-cot
description: >-
  Posizioni dei grandi speculatori forex dal rapporto COT della CFTC: netto,
  variazione e quanto è affollata ogni valuta (EUR, GBP, JPY, CHF, CAD, AUD,
  NZD). Usala per il FOREX quando l'utente dice "cosa fanno i grandi
  sull'euro", "COT report", "come sono posizionati i fondi", "smart money
  forex". Prende il posto di trader-pelosi, che segue le azioni dei
  politici.
argument-hint: "[--currencies EUR JPY]"
---

# trader-fx-cot

Prende il posto di trader-pelosi. I politici non dichiarano operazioni in valuta, ma l'autorità americana dei
future pubblica ogni settimana come sono posizionati i fondi. È l'equivalente pubblico, gratuito e ufficiale.

`${CLAUDE_SKILL_DIR}` è la cartella di questa skill. Accanto alle cartelle `trader-*` serve anche
`dashboard/`: lì c'è il motore, lo stesso dell'app Forex. Su Windows usa `python` al posto di `python3`.

```bash
python3 "${CLAUDE_SKILL_DIR}/fxcot.py"
python3 "${CLAUDE_SKILL_DIR}/fxcot.py" --currencies EUR JPY
```

Vale per tutte: `--json`, `--now "2026-12-22 10:15"` (ora di Roma), `--offline CARTELLA`. Gli orari sono di Roma.

## Cosa legge e cosa scrive

| file | cosa |
| --- | --- |
| publicreporting.cftc.gov | rapporto Legacy, solo future, trader non commerciali, ultimi 156 rapporti |

## Come leggerla

- **Netto**: contratti al rialzo meno contratti al ribasso, sempre contro il dollaro. Per JPY, CHF e CAD un netto
  positivo vuol dire yen, franco o dollaro canadese in su, quindi USDJPY, USDCHF e USDCAD in **giù**.
- **Posizione 0-100**: dove si trova il netto tra il minimo e il massimo del periodo. Sopra 90 o sotto 10 la scommessa è
  affollata: se cambia l'aria, in tanti escono insieme.
- Fotografa di norma il martedì ed esce il venerdì: è sempre vecchia di qualche giorno. Lo script dice di quanti.

## Passi

1. Lancialo una volta a settimana, il sabato o il lunedì.
2. Riporta netto, variazione e solo le valute affollate.
3. Di' sempre la data dei dati.

## Cosa non fa mai

Non è un segnale di entrata, non dice chi ha comprato, non copre lo spot ma solo i future.

## Sicurezza

- È uno strumento per studiare, non è consulenza finanziaria. Un PASS dice che le regole sono rispettate, non che l'operazione è buona.
- Solo simulazione e segnali: nessuna skill `trader-fx-*` è collegata a un broker, nessuna può mandare un ordine reale.
- Un'operazione simulata si apre solo dopo un PASS di trader-fx-risk e un sì scritto dall'utente per quell'ordine.
- Nel forex con la leva la maggior parte delle persone perde soldi. Lo stop è un piano, non una garanzia.
- Mai chiedere, leggere o ripetere password o chiavi di un conto.
