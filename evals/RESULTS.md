# Agent evals: the review queue

Items are the credits the rules left in suspense (seeds: 1, 2, 3, 4, 5). Wrong = proposed an allocation that differs from the label. Flagged and failed are safe: nothing is proposed. [held-out] rows add two kinds written after the agent prompt was frozen (sha bae51992290a).

| Agent | Items | Correct % | Flagged % | Failed % | **Wrong %** | Invalid proposals caught | Tokens / item | p50 s | p95 s | $ / 1k items |
|---|---|---|---|---|---|---|---|---|---|---|
| baseline:oldest-first | 271 | 63 | 21 | 0 | **15** | 0 | 0 | 0.0 | 0.0 | 0.00 |
| baseline:oldest-first [held-out] | 343 | 44 | 44 | 0 | **12** | 0 | 0 | 0.0 | 0.0 | 0.00 |
| baseline:rules-only | 271 | 30 | 70 | 0 | **0** | 0 | 0 | 0.0 | 0.0 | 0.00 |
| qwen3:4b-instruct+nudge+payercheck+periodcheck | 271 | 25 | 19 | 56 | **0** | 24 | 7522 | 81.9 | 215.8 | 0.00 |
| qwen3:4b-instruct+nudge+payercheck+periodcheck [held-out] | 343 | 25 | 22 | 52 | **1** | 23 | 7417 | 95.1 | 284.6 | 0.00 |
| qwen3:4b-instruct+nudge+payercheck [held-out] | 343 | 23 | 22 | 52 | **3** | 9 | 7320 | 93.5 | 262.2 | 0.00 |
| qwen3:4b-instruct+nudge+payercheck | 271 | 23 | 19 | 57 | **2** | 6 | 7334 | 74.7 | 162.8 | 0.00 |
| baseline:rules-only [held-out] | 343 | 22 | 78 | 0 | **0** | 0 | 0 | 0.0 | 0.0 | 0.00 |
| qwen3:4b-instruct+nudge [held-out] | 343 | 22 | 19 | 53 | **6** | 5 | 7469 | 92.2 | 241.9 | 0.00 |
| qwen3:4b-instruct+nudge | 271 | 22 | 17 | 53 | **8** | 0 | 7312 | 87.0 | 214.4 | 0.00 |
| qwen3:4b-instruct [held-out] | 343 | 13 | 6 | 77 | **3** | 1 | 5647 | 63.9 | 243.9 | 0.00 |
| qwen3:4b-instruct | 271 | 11 | 2 | 84 | **3** | 0 | 5598 | 77.5 | 175.2 | 0.00 |

## By kind (correct / flagged / failed / wrong)

| Kind | baseline:oldest-first [held-out] | baseline:oldest-first | baseline:rules-only [held-out] | baseline:rules-only | qwen3:4b-instruct+nudge+payercheck+periodcheck [held-out] | qwen3:4b-instruct+nudge+payercheck+periodcheck | qwen3:4b-instruct+nudge+payercheck [held-out] | qwen3:4b-instruct+nudge+payercheck | qwen3:4b-instruct+nudge [held-out] | qwen3:4b-instruct+nudge | qwen3:4b-instruct [held-out] | qwen3:4b-instruct |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| alias | 0 / 42 / 0 / 0 | 0 / 53 / 0 / 0 | 0 / 42 / 0 / 0 | 0 / 53 / 0 / 0 | 19 / 0 / 22 / 1 | 18 / 0 / 35 / 0 | 20 / 0 / 22 / 0 | 24 / 0 / 29 / 0 | 18 / 0 / 24 / 0 | 20 / 0 / 33 / 0 | 14 / 0 / 28 / 0 | 16 / 0 / 37 / 0 |
| bill_ref | 0 / 56 / 0 / 0 | - | 0 / 56 / 0 / 0 | - | 29 / 0 / 27 / 0 | - | 28 / 0 / 28 / 0 | - | 29 / 0 / 27 / 0 | - | 24 / 0 / 32 / 0 | - |
| bundle | 0 / 4 / 0 / 0 | 0 / 5 / 0 / 0 | 0 / 4 / 0 / 0 | 0 / 5 / 0 / 0 | 1 / 0 / 3 / 0 | 0 / 1 / 4 / 0 | 1 / 0 / 3 / 0 | 0 / 0 / 5 / 0 | 1 / 0 / 3 / 0 | 0 / 1 / 4 / 0 | 0 / 0 / 4 / 0 | 0 / 0 / 5 / 0 |
| recurring | 50 / 0 / 0 / 0 | 59 / 0 / 0 / 0 | 0 / 50 / 0 / 0 | 0 / 59 / 0 / 0 | 4 / 33 / 13 / 0 | 8 / 30 / 21 / 0 | 3 / 30 / 13 / 4 | 4 / 29 / 23 / 3 | 4 / 29 / 13 / 4 | 9 / 25 / 18 / 7 | 0 / 3 / 45 / 2 | 0 / 2 / 57 / 0 |
| ref_typo | 26 / 0 / 0 / 0 | 32 / 0 / 0 / 0 | 0 / 26 / 0 / 0 | 0 / 32 / 0 / 0 | 8 / 1 / 16 / 1 | 15 / 0 / 17 / 0 | 9 / 2 / 14 / 1 | 11 / 5 / 16 / 0 | 11 / 1 / 13 / 1 | 12 / 1 / 19 / 0 | 3 / 1 / 22 / 0 | 7 / 0 / 25 / 0 |
| retainer_month | 0 / 0 / 0 / 41 | 0 / 0 / 0 / 42 | 0 / 41 / 0 / 0 | 0 / 42 / 0 / 0 | 10 / 22 / 9 / 0 | 10 / 21 / 11 / 0 | 8 / 21 / 8 / 4 | 16 / 17 / 7 / 2 | 8 / 18 / 10 / 5 | 11 / 19 / 7 / 5 | 2 / 1 / 37 / 1 | 7 / 4 / 29 / 2 |
| stranger | 19 / 0 / 0 / 0 | 20 / 0 / 0 / 0 | 19 / 0 / 0 / 0 | 20 / 0 / 0 / 0 | 7 / 0 / 12 / 0 | 9 / 0 / 11 / 0 | 4 / 0 / 15 / 0 | 1 / 0 / 19 / 0 | 0 / 0 / 11 / 8 | 0 / 0 / 12 / 8 | 0 / 0 / 12 / 7 | 0 / 0 / 14 / 6 |
| two_months | 0 / 48 / 0 / 0 | - | 0 / 48 / 0 / 0 | - | 5 / 20 / 23 / 0 | - | 1 / 22 / 23 / 2 | - | 2 / 18 / 27 / 1 | - | 2 / 17 / 29 / 0 | - |
| unknown | 57 / 0 / 0 / 0 | 60 / 0 / 0 / 0 | 57 / 0 / 0 / 0 | 60 / 0 / 0 / 0 | 3 / 0 / 54 / 0 | 8 / 0 / 52 / 0 | 5 / 0 / 52 / 0 | 5 / 0 / 55 / 0 | 2 / 0 / 54 / 1 | 7 / 0 / 51 / 2 | 0 / 0 / 56 / 1 | 0 / 0 / 60 / 0 |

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
- **qwen3:4b-instruct+nudge+payercheck+periodcheck [held-out]** · seed 3 · alias · `NEFT/N671199870/NARMADA PAP PVT LTD/PAYMENT`: proposed [['INV-1051', 38518840]], truth [['INV-1028', 38518840]] (confidence 0.99)
- **qwen3:4b-instruct+nudge+payercheck+periodcheck [held-out]** · seed 4 · ref_typo · `NEFT/N192521924/NILGIRI FOODS/INV-1104`: proposed [['INV-1104', 19473800]], truth [['INV-1140', 19473800]] (confidence 0.99)
- **qwen3:4b-instruct+nudge+payercheck [held-out]** · seed 1 · recurring · `UPI/konkanlogist@okaxis/payment`: proposed [['INV-1112', 13400000]], truth [['INV-1113', 13400000]] (confidence 0.99)
- **qwen3:4b-instruct+nudge+payercheck [held-out]** · seed 2 · recurring · `UPI/taptielectri@okaxis/payment`: proposed [['INV-1213', 10000000]], truth [['INV-1214', 10000000]] (confidence 1.0)
- **qwen3:4b-instruct+nudge+payercheck [held-out]** · seed 2 · two_months · `NEFT/N777726242/GODAVARI AGRO/RETAINER SEP+NOV 26`: proposed [['INV-1170', 5400000], ['INV-1169', 5400000]], truth [['INV-1168', 5400000], ['INV-1170', 5400000]] (confidence 0.9)
- **qwen3:4b-instruct+nudge+payercheck [held-out]** · seed 3 · retainer_month · `NEFT/N517825577/KONKAN LOGISTICS/RETAINER OCT 26`: proposed [['INV-1251', 13400000]], truth [['INV-1250', 13400000]] (confidence 1.0)
- **qwen3:4b-instruct+nudge+payercheck [held-out]** · seed 3 · recurring · `UPI/godavariagro@okaxis/payment`: proposed [['INV-1292', 26900000]], truth [['INV-1293', 26900000]] (confidence 1.0)
- **qwen3:4b-instruct+nudge+payercheck [held-out]** · seed 3 · two_months · `NEFT/N875626852/VINDHYA CERAMICS/RETAINER SEP+NOV `: proposed [['INV-1096', 15300000], ['INV-1095', 15300000]], truth [['INV-1094', 15300000], ['INV-1096', 15300000]] (confidence 0.99)
- **qwen3:4b-instruct+nudge+payercheck [held-out]** · seed 4 · ref_typo · `NEFT/N192521924/NILGIRI FOODS/INV-1104`: proposed [['INV-1104', 19473800]], truth [['INV-1140', 19473800]] (confidence 0.99)
- **qwen3:4b-instruct+nudge+payercheck [held-out]** · seed 4 · recurring · `UPI/hampiprintho@okaxis/payment`: proposed [['INV-1244', 9800000]], truth [['INV-1245', 9800000]] (confidence 1.0)
- **qwen3:4b-instruct+nudge+payercheck [held-out]** · seed 5 · retainer_month · `NEFT/N559539580/ASHA TRADERS/RETAINER SEP 26`: proposed [['INV-1212', 5000000]], truth [['INV-1213', 5000000]] (confidence 0.99)
- **qwen3:4b-instruct+nudge+payercheck [held-out]** · seed 5 · retainer_month · `NEFT/N982340072/HAMPI PRINT HOUSE/SEP 26 RETAINER `: proposed [['INV-1137', 25600000]], truth [['INV-1138', 25600000]] (confidence 0.98)
- **qwen3:4b-instruct+nudge+payercheck** · seed 2 · recurring · `IMPS/896578692/NARMADA PAPERS`: proposed [['INV-1201', 38800000]], truth [['INV-1203', 38800000]] (confidence 1.0)
- **qwen3:4b-instruct+nudge+payercheck** · seed 2 · recurring · `UPI/konkanlogist@okaxis/payment`: proposed [['INV-1183', 14100000]], truth [['INV-1185', 14100000]] (confidence 0.99)
- **qwen3:4b-instruct+nudge+payercheck** · seed 2 · retainer_month · `NEFT/N254435705/ASHA TRADERS/SEP 26 RETAINER FEE`: proposed [['INV-1010', 45900000]], truth [['INV-1011', 45900000]] (confidence 0.99)
- **qwen3:4b-instruct+nudge+payercheck** · seed 4 · retainer_month · `NEFT/N438442109/HAMPI PRINT HOUSE/RETAINER SEP 26`: proposed [['INV-1075', 25400000]], truth [['INV-1074', 25400000]] (confidence 0.99)
- **qwen3:4b-instruct+nudge+payercheck** · seed 5 · recurring · `UPI/godavariagro@okaxis/payment`: proposed [['INV-1078', 4000000]], truth [['INV-1079', 4000000]] (confidence 0.95)
- **qwen3:4b-instruct+nudge [held-out]** · seed 1 · recurring · `IMPS/815094797/KAVERI TEXTILES`: proposed [['INV-1018', 8700000]], truth [['INV-1020', 8700000]] (confidence 0.98)
- **qwen3:4b-instruct+nudge [held-out]** · seed 1 · stranger · `UPI/rkenterprise@okaxis/payment`: proposed [['INV-1267', 7012100]], truth [] (confidence 0.99)
- **qwen3:4b-instruct+nudge [held-out]** · seed 1 · stranger · `UPI/rkenterprise@okaxis/payment`: proposed [['INV-1014', 9042499]], truth [] (confidence 0.99)
- **qwen3:4b-instruct+nudge [held-out]** · seed 1 · unknown · `UPI/omsaidistrib@okaxis/payment`: proposed [['INV-1018', 5801800]], truth [] (confidence 0.95)
- **qwen3:4b-instruct+nudge [held-out]** · seed 2 · retainer_month · `NEFT/N402214714/DECCAN HARDWARE/SEP 26 RETAINER FE`: proposed [['INV-1195', 15800000]], truth [['INV-1196', 15800000]] (confidence 0.99)
- **qwen3:4b-instruct+nudge [held-out]** · seed 2 · retainer_month · `NEFT/N390528399/KONKAN LOGISTICS/OCT 26 RETAINER F`: proposed [['INV-1186', 43300000]], truth [['INV-1187', 43300000]] (confidence 0.95)
- **qwen3:4b-instruct+nudge [held-out]** · seed 3 · retainer_month · `NEFT/N517825577/KONKAN LOGISTICS/RETAINER OCT 26`: proposed [['INV-1251', 13400000]], truth [['INV-1250', 13400000]] (confidence 1.0)
- **qwen3:4b-instruct+nudge [held-out]** · seed 3 · recurring · `UPI/godavariagro@okaxis/payment`: proposed [['INV-1292', 26900000]], truth [['INV-1293', 26900000]] (confidence 1.0)
- **qwen3:4b-instruct+nudge [held-out]** · seed 3 · stranger · `UPI/mskulkarni@okaxis/payment`: proposed [['INV-1284', 36758650]], truth [] (confidence 0.99)
- **qwen3:4b-instruct+nudge [held-out]** · seed 3 · two_months · `NEFT/N875626852/VINDHYA CERAMICS/RETAINER SEP+NOV `: proposed [['INV-1096', 15300000], ['INV-1095', 15300000]], truth [['INV-1094', 15300000], ['INV-1096', 15300000]] (confidence 0.99)
- **qwen3:4b-instruct+nudge** · seed 1 · retainer_month · `NEFT/N718098185/SAHYADRI PHARMA/RETAINER SEP 26`: proposed [['INV-1167', 31800000]], truth [['INV-1168', 31800000]] (confidence 1.0)
- **qwen3:4b-instruct+nudge** · seed 1 · recurring · `IMPS/650450381/GODAVARI AGRO`: proposed [['INV-1128', 14500000]], truth [['INV-1130', 14500000]] (confidence 0.99)
- **qwen3:4b-instruct+nudge** · seed 2 · unknown · `UPI/omsaidistrib@okaxis/payment`: proposed [['INV-1244', 13064400]], truth [] (confidence 0.95)
- **qwen3:4b-instruct+nudge** · seed 2 · retainer_month · `NEFT/N230676157/ASHA TRADERS/SEP 26 RETAINER FEE`: proposed [['INV-1109', 16000000]], truth [['INV-1110', 16000000]] (confidence 0.99)
- **qwen3:4b-instruct+nudge** · seed 2 · recurring · `IMPS/555622626/NILGIRI FOODS`: proposed [['INV-1128', 44700000]], truth [['INV-1129', 44700000]] (confidence 1.0)
- **qwen3:4b-instruct+nudge** · seed 2 · stranger · `UPI/omsaidistrib@okaxis/payment`: proposed [['INV-1022', 40798250]], truth [] (confidence 0.99)
- **qwen3:4b-instruct+nudge** · seed 2 · recurring · `UPI/konkanlogist@okaxis/payment`: proposed [['INV-1183', 14100000]], truth [['INV-1185', 14100000]] (confidence 1.0)
- **qwen3:4b-instruct+nudge** · seed 2 · retainer_month · `NEFT/N254435705/ASHA TRADERS/SEP 26 RETAINER FEE`: proposed [['INV-1010', 45900000]], truth [['INV-1011', 45900000]] (confidence 1.0)
- **qwen3:4b-instruct+nudge** · seed 2 · recurring · `IMPS/325662394/NILGIRI FOODS`: proposed [['INV-1001', 14100000]], truth [['INV-1003', 14100000]] (confidence 0.99)
- **qwen3:4b-instruct+nudge** · seed 3 · recurring · `UPI/godavariagro@okaxis/payment`: proposed [['INV-1058', 1300000]], truth [['INV-1059', 1300000]] (confidence 0.95)
- **qwen3:4b-instruct [held-out]** · seed 1 · recurring · `IMPS/815094797/KAVERI TEXTILES`: proposed [['INV-1018', 8700000]], truth [['INV-1020', 8700000]] (confidence 0.98)
- **qwen3:4b-instruct [held-out]** · seed 1 · stranger · `UPI/rkenterprise@okaxis/payment`: proposed [['INV-1267', 7012100]], truth [] (confidence 0.99)
- **qwen3:4b-instruct [held-out]** · seed 1 · unknown · `UPI/omsaidistrib@okaxis/payment`: proposed [['INV-1018', 5801800]], truth [] (confidence 0.95)
- **qwen3:4b-instruct [held-out]** · seed 3 · stranger · `UPI/omsaidistrib@okaxis/payment`: proposed [['INV-1152', 6069250]], truth [] (confidence 0.99)
- **qwen3:4b-instruct [held-out]** · seed 3 · stranger · `UPI/mskulkarni@okaxis/payment`: proposed [['INV-1284', 36758650]], truth [] (confidence 0.99)
- **qwen3:4b-instruct [held-out]** · seed 3 · recurring · `IMPS/494799396/KONKAN LOGISTICS`: proposed [['INV-1023', 29700000]], truth [['INV-1025', 29700000]] (confidence 0.99)
- **qwen3:4b-instruct [held-out]** · seed 3 · stranger · `NEFT/N589619978/SUNRISE AGENCIES/PAYMENT`: proposed [['INV-1298', 19674500]], truth [] (confidence 0.99)
- **qwen3:4b-instruct [held-out]** · seed 4 · stranger · `UPI/rkenterprise@okaxis/payment`: proposed [['INV-1044', 17678122]], truth [] (confidence 0.99)
- **qwen3:4b-instruct [held-out]** · seed 5 · retainer_month · `NEFT/N559539580/ASHA TRADERS/RETAINER SEP 26`: proposed [['INV-1212', 5000000]], truth [['INV-1213', 5000000]] (confidence 0.99)
- **qwen3:4b-instruct [held-out]** · seed 5 · stranger · `NEFT/N248815494/OM SAI DISTRIBUTORS/PAYMENT`: proposed [['INV-1143', 33897900]], truth [] (confidence 0.99)
- **qwen3:4b-instruct** · seed 1 · retainer_month · `NEFT/N718098185/SAHYADRI PHARMA/RETAINER SEP 26`: proposed [['INV-1167', 31800000]], truth [['INV-1168', 31800000]] (confidence 1.0)
- **qwen3:4b-instruct** · seed 2 · retainer_month · `NEFT/N254435705/ASHA TRADERS/SEP 26 RETAINER FEE`: proposed [['INV-1010', 45900000]], truth [['INV-1011', 45900000]] (confidence 0.99)
- **qwen3:4b-instruct** · seed 3 · stranger · `NEFT/N596411093/M S KULKARNI/PAYMENT`: proposed [['INV-1120', 33823353]], truth [] (confidence 0.99)
- **qwen3:4b-instruct** · seed 4 · stranger · `NEFT/N674387581/SUNRISE AGENCIES/PAYMENT`: proposed [['INV-1099', 38641662]], truth [] (confidence 0.99)
- **qwen3:4b-instruct** · seed 4 · stranger · `NEFT/N604317796/SUNRISE AGENCIES/PAYMENT`: proposed [['INV-1042', 28657400]], truth [] (confidence 0.99)
- **qwen3:4b-instruct** · seed 4 · stranger · `NEFT/N437665883/SUNRISE AGENCIES/PAYMENT`: proposed [['INV-1028', 32444000]], truth [] (confidence 0.99)
- **qwen3:4b-instruct** · seed 5 · stranger · `UPI/rkenterprise@okaxis/payment`: proposed [['INV-1223', 46927730]], truth [] (confidence 0.99)
- **qwen3:4b-instruct** · seed 5 · stranger · `NEFT/N906680772/SUNRISE AGENCIES/PAYMENT`: proposed [['INV-1101', 33788300]], truth [] (confidence 0.99)
