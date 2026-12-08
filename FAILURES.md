# Failures: onboarding a customer's bank export

The onboarding eval says 0 of 40 synthetic formats were wrong and silently accepted, and every field was mapped
right. That number comes from a generator written by the same person who wrote the rules, so it mostly proves the
rules handle the quirks their author thought of. These are the misses found by looking elsewhere.

## Unsafe misses in v1, found by probing, fixed in v2

v1 of the rules (commit `77e5d18`) was frozen and scored on held-out seeds 101-110. I then fed it quirks the generator
never produces. Two were wrong and marked ready, and one crashed. All three are regression tests in
`tests/test_onboard.py` now; v2 (commit `07d94d4`) was then scored on fresh seeds 201-210 it had never seen.

**1. Spreadsheet-mangled references were accepted.** A statement opened and re-saved in a spreadsheet turns
`612345678901` into `6.12346E+11`. v1 saw a unique, reference-like column under the header `UTR No`, mapped it, and
marked the file ready. The reference is the import's duplicate key, so a later re-import of the same statement with
proper references would have posted every credit twice. *v2:* values in scientific notation in the reference column
are flagged with their lines, with the fix ("export that column as text").

**2. A second account's table merged into the first.** Two statements pasted into one file, separated by a blank line
and the same header row, with no balance column. v1 skipped the repeated header as a page break and imported both
accounts as one, ready. Nothing in the rows contradicts that reading, which is the point: without a running balance
nothing proves the rows after a repeated header belong to the same account. *v2:* a mid-file repeated header with no
balance column is flagged. That costs a flag on real page breaks too; with a balance column, continuity across the
break proves it.

**3. Balances printed once a day crashed the continuity gate.** Some exports print the balance only on the last row
of each day. v1's continuity check subtracted `None`, and in the inference step the same function reported a perfect
score instead of "nothing checked". *v2:* amounts carry forward over blank balance cells to the next printed balance;
a file with fewer than two balances fails the gate as unverifiable rather than passing it.

## Safe misses: flagged for a person when the file had the answer

These never produce a wrong import; they send work to a person that a better rule could have done.

**4. The UTR is in the narration, and the rules don't read it.** 8 of 40 formats have no reference column and are
flagged `no_ref_column` (import key falls back to date + amount + narration). In all of them, every credit's
narration carries its UTR (`UPI/CR/612345678901/ASHA TRADERS/HDFC`, `NEFT-HDFCR92819720946-...`); debits like
`ATM WDL` don't, but only credits are imported. Seeds 1, 10, 18, 101, 102, 107, 202, 207.
Extracting it is a per-rail pattern (UPI, NEFT, IMPS, RTGS), which is exactly what reconcile's matcher already does
for invoice references.

**5. The preamble states the period, and the rules ignore it.** A file whose dates all have day and month at most 12
is flagged `date_order`, even when line 1 says `Period: 01/10/2026 to 31/10/2026`, which settles dd/mm. Preamble lines
are skipped before any evidence is collected. (Found by probing; no eval format hit this case, see 8.)

**6. A signed amount with no balance is flagged even when the narration says CR or DR.** Seed 16: one signed amount
column, no balance, no totals, so the sign convention is flagged `sign_unconfirmed`. The narrations read `UPI/CR/...`
and `UPI/DR/...` on every row, which decides it.

**7. One duplicated row fails three gates.** Seeds 107 and 210: a row pasted twice breaks balance continuity at that
line, fails the duplicates gate, and makes the footer totals disagree. The person is told about three problems with
one cause. The gates should report the duplicate first and re-check the others without it.

## What the eval doesn't cover

**8. The hard cases are rare in 40 formats.** No format had dates that read both ways (every numeric-date format
crossed day 12 or was decided by row order), only one hit the signed-amount ambiguity, none had an inverted sign
convention on the dev side, and none had two unlabelled amount columns without a balance. Those paths are tested by
hand-made cases in `tests/test_onboard.py`, not measured.

**9. Two-row headers and multi-line narrations stop at the person.** A header split over two rows (`Withdrawal` /
`Amt`) or a narration continued on the next line leaves an unrecognised row, which is flagged and blocks approval
until the file is fixed. Safe, but a real export with either needs a person every time.
