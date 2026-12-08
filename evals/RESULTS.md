# Agent evals: the review queue

Items are the credits the rules left in suspense (seeds: 1, 2, 3, 4, 5). Wrong = proposed an allocation that differs from the label. Flagged and failed are safe: nothing is proposed. [held-out] rows add two kinds written after the agent prompt was frozen (sha bae51992290a).

| Agent | Items | Correct % | Flagged % | Failed % | **Wrong %** | Invalid proposals caught | Tokens / item | p50 s | p95 s | $ / 1k items |
|---|---|---|---|---|---|---|---|---|---|---|
| baseline:oldest-first | 271 | 63 | 21 | 0 | **15** | 0 | 0 | 0.0 | 0.0 | 0.00 |
| baseline:oldest-first [held-out] | 343 | 44 | 44 | 0 | **12** | 0 | 0 | 0.0 | 0.0 | 0.00 |
| baseline:rules-only | 271 | 30 | 70 | 0 | **0** | 0 | 0 | 0.0 | 0.0 | 0.00 |
| baseline:rules-only [held-out] | 343 | 22 | 78 | 0 | **0** | 0 | 0 | 0.0 | 0.0 | 0.00 |

## By kind (correct / flagged / failed / wrong)

| Kind | baseline:oldest-first [held-out] | baseline:oldest-first | baseline:rules-only [held-out] | baseline:rules-only |
|---|---|---|---|---|
| alias | 0 / 42 / 0 / 0 | 0 / 53 / 0 / 0 | 0 / 42 / 0 / 0 | 0 / 53 / 0 / 0 |
| bill_ref | 0 / 56 / 0 / 0 | - | 0 / 56 / 0 / 0 | - |
| bundle | 0 / 4 / 0 / 0 | 0 / 5 / 0 / 0 | 0 / 4 / 0 / 0 | 0 / 5 / 0 / 0 |
| recurring | 50 / 0 / 0 / 0 | 59 / 0 / 0 / 0 | 0 / 50 / 0 / 0 | 0 / 59 / 0 / 0 |
| ref_typo | 26 / 0 / 0 / 0 | 32 / 0 / 0 / 0 | 0 / 26 / 0 / 0 | 0 / 32 / 0 / 0 |
| retainer_month | 0 / 0 / 0 / 41 | 0 / 0 / 0 / 42 | 0 / 41 / 0 / 0 | 0 / 42 / 0 / 0 |
| stranger | 19 / 0 / 0 / 0 | 20 / 0 / 0 / 0 | 19 / 0 / 0 / 0 | 20 / 0 / 0 / 0 |
| two_months | 0 / 48 / 0 / 0 | - | 0 / 48 / 0 / 0 | - |
| unknown | 57 / 0 / 0 / 0 | 60 / 0 / 0 / 0 | 57 / 0 / 0 / 0 | 60 / 0 / 0 / 0 |

## Wrong proposals (up to 10 per agent)

- **baseline:oldest-first [held-out]** · seed 1 · retainer_month · `NEFT/N202803636/DECCAN HARDWARE/OCT 26 RETAINER FE`: proposed [['INV-1257', 43100000]], truth [['INV-1255', 43100000]] (confidence 1.0)
- **baseline:oldest-first [held-out]** · seed 1 · retainer_month · `NEFT/N371212591/HAMPI PRINT HOUSE/RETAINER OCT 26`: proposed [['INV-1035', 15700000]], truth [['INV-1034', 15700000]] (confidence 1.0)
- **baseline:oldest-first [held-out]** · seed 1 · retainer_month · `NEFT/N690124177/KAVERI TEXTILES/RETAINER OCT 26`: proposed [['INV-1104', 37900000]], truth [['INV-1103', 37900000]] (confidence 1.0)
- **baseline:oldest-first [held-out]** · seed 1 · retainer_month · `NEFT/N239563739/NILGIRI FOODS/NOV 26 RETAINER FEE`: proposed [['INV-1072', 800000]], truth [['INV-1071', 800000]] (confidence 1.0)
- **baseline:oldest-first [held-out]** · seed 1 · retainer_month · `NEFT/N225872208/GODAVARI AGRO/NOV 26 RETAINER FEE`: proposed [['INV-1270', 26500000]], truth [['INV-1268', 26500000]] (confidence 1.0)
- **baseline:oldest-first [held-out]** · seed 1 · retainer_month · `NEFT/N993367632/NARMADA PAPERS/RETAINER NOV 26`: proposed [['INV-1208', 20100000]], truth [['INV-1207', 20100000]] (confidence 1.0)
- **baseline:oldest-first [held-out]** · seed 2 · retainer_month · `NEFT/N402214714/DECCAN HARDWARE/SEP 26 RETAINER FE`: proposed [['INV-1197', 15800000]], truth [['INV-1196', 15800000]] (confidence 1.0)
- **baseline:oldest-first [held-out]** · seed 2 · retainer_month · `NEFT/N739908473/KAVERI TEXTILES/OCT 26 RETAINER FE`: proposed [['INV-1162', 4400000]], truth [['INV-1160', 4400000]] (confidence 1.0)
- **baseline:oldest-first [held-out]** · seed 2 · retainer_month · `NEFT/N832455764/GODAVARI AGRO/RETAINER OCT 26`: proposed [['INV-1072', 3700000]], truth [['INV-1070', 3700000]] (confidence 1.0)
- **baseline:oldest-first [held-out]** · seed 2 · retainer_month · `NEFT/N189921655/SAHYADRI PHARMA/SEP 26 RETAINER FE`: proposed [['INV-1183', 17100000]], truth [['INV-1182', 17100000]] (confidence 1.0)
- **baseline:oldest-first** · seed 1 · retainer_month · `NEFT/N865739193/DECCAN HARDWARE/RETAINER OCT 26`: proposed [['INV-1193', 31900000]], truth [['INV-1192', 31900000]] (confidence 1.0)
- **baseline:oldest-first** · seed 1 · retainer_month · `NEFT/N444376874/MALABAR SPICE CO/RETAINER OCT 26`: proposed [['INV-1019', 6000000]], truth [['INV-1017', 6000000]] (confidence 1.0)
- **baseline:oldest-first** · seed 1 · retainer_month · `NEFT/N240776966/NILGIRI FOODS/RETAINER OCT 26`: proposed [['INV-1302', 20800000]], truth [['INV-1300', 20800000]] (confidence 1.0)
- **baseline:oldest-first** · seed 1 · retainer_month · `NEFT/N564403991/ASHA TRADERS/RETAINER OCT 26`: proposed [['INV-1070', 3200000]], truth [['INV-1069', 3200000]] (confidence 1.0)
- **baseline:oldest-first** · seed 1 · retainer_month · `NEFT/N983578473/NILGIRI FOODS/OCT 26 RETAINER FEE`: proposed [['INV-1162', 800000]], truth [['INV-1160', 800000]] (confidence 1.0)
- **baseline:oldest-first** · seed 1 · retainer_month · `NEFT/N718098185/SAHYADRI PHARMA/RETAINER SEP 26`: proposed [['INV-1169', 31800000]], truth [['INV-1168', 31800000]] (confidence 1.0)
- **baseline:oldest-first** · seed 1 · retainer_month · `NEFT/N884009203/KONKAN LOGISTICS/RETAINER NOV 26`: proposed [['INV-1101', 4800000]], truth [['INV-1100', 4800000]] (confidence 1.0)
- **baseline:oldest-first** · seed 2 · retainer_month · `NEFT/N230676157/ASHA TRADERS/SEP 26 RETAINER FEE`: proposed [['INV-1111', 16000000]], truth [['INV-1110', 16000000]] (confidence 1.0)
- **baseline:oldest-first** · seed 2 · retainer_month · `NEFT/N729105955/SAHYADRI PHARMA/RETAINER SEP 26`: proposed [['INV-1026', 8200000]], truth [['INV-1025', 8200000]] (confidence 1.0)
- **baseline:oldest-first** · seed 2 · retainer_month · `NEFT/N856758306/GODAVARI AGRO/RETAINER SEP 26`: proposed [['INV-1168', 18900000]], truth [['INV-1167', 18900000]] (confidence 1.0)
