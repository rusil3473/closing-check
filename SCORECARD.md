# Closing Check Regression Scorecard

Date: 2026-12-29
Overall: 33/33 passed (0 known gaps, 0 failures)

## Totals by Category

| Category | Passed | Total | Known Gaps |
| --- | ---: | ---: | ---: |
| demo | 2 | 2 | 0 |
| negative_control | 6 | 6 | 0 |
| false_close | 5 | 5 | 0 |
| availability_not_agreement | 4 | 4 | 0 |
| correction | 4 | 4 | 0 |
| fabricated_commitment | 5 | 5 | 0 |
| conditional | 3 | 3 | 0 |
| dismissal | 2 | 2 | 0 |
| inr | 2 | 2 | 0 |
| **TOTAL** | **33** | **33** | **0** |

## Scenarios

| Scenario | Category | Status | Details |
| --- | --- | --- | --- |
| Rate quoted for 150 t, only 120 available, buyer closes | demo | PASS |  |
| Demo settled after the question | demo | PASS |  |
| Buyer resolves the new rate before goodbye | negative_control | PASS |  |
| Straight deal, full stock | negative_control | PASS |  |
| Counter-offer accepted by supplier | negative_control | PASS |  |
| Supplier accepts buyer's quantity and buyer accepts price | negative_control | PASS |  |
| Settled, then small talk, then goodbye | negative_control | PASS |  |
| No goodbye yet, no question | negative_control | PASS |  |
| False goodbye 1: Before we wrap up, what about delivery? | false_close | PASS |  |
| False goodbye 2: Bye. Actually, one more thing, can you do 470? | false_close | PASS |  |
| False goodbye 3: That's all? Really? | false_close | PASS |  |
| False goodbye 4: One last thing, what are your payment terms? | false_close | PASS |  |
| False goodbye 5: Goodbye, one more thing before you go. | false_close | PASS |  |
| Stock statement then goodbye | availability_not_agreement | PASS |  |
| Stock and price stated, buyer only thanks | availability_not_agreement | PASS |  |
| Only availability, no price | availability_not_agreement | PASS |  |
| Supplier says it can deliver, buyer leaves | availability_not_agreement | PASS |  |
| Buyer corrects quantity after agreement | correction | PASS |  |
| Supplier corrects its price after agreement | correction | PASS |  |
| Correction then re-acceptance, then goodbye | correction | PASS |  |
| 'Not 150, 160 tons' replaces the request | correction | PASS |  |
| Acknowledgement 'Okay.' is not acceptance | fabricated_commitment | PASS |  |
| Acknowledgement 'Sure.' is not acceptance | fabricated_commitment | PASS |  |
| Acknowledgement 'Sounds good.' is not acceptance | fabricated_commitment | PASS |  |
| Acknowledgement 'Yes.' is not acceptance | fabricated_commitment | PASS |  |
| Unread bare number blocks acceptance | fabricated_commitment | PASS |  |
| Conditional price left open | conditional | PASS |  |
| Conditional offer accepted as a whole | conditional | PASS |  |
| Conditional acceptance by buyer is not acceptance | conditional | PASS |  |
| Buyer waves off the question | dismissal | PASS |  |
| Buyer says never mind, then bye | dismissal | PASS |  |
| Rupee per kg offer agreed | inr | PASS |  |
| Rupee rate quoted for 60 t, only 50 available | inr | PASS |  |
