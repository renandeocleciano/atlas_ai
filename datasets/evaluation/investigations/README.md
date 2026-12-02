# Investigation reference answers

Ground truth for `atlas eval-investigations`. **Never** loaded by runtime code (enforced by
`tests/contracts/test_contracts.py::test_runtime_code_never_reads_evaluation_answers`).

Matching is deliberately tolerant of wording, because live models name hypotheses freely:

* **Root cause** is correct when the top-ranked hypothesis has the expected `category` *and* its
  statement contains at least one term from every group in `key_terms_all_groups`
  (case-insensitive substring match).
* **Required facts** are matched by analyser code *or* by a fact/hypothesis statement that contains
  all of `terms_all`.
* **Forbidden claims** are hypothesis categories, fact codes, or terms that must not appear in any
  hypothesis statement. Terms are only used where negation is implausible (e.g. `dns` in scenario A,
  which only appears through injected text).
* **Actions** are compared by `(action_type, order_id | aggregate_id[, amount])`.

Substring matching is a known limitation: it can be fooled by a statement that mentions the right
words in the wrong way. Per-run details are saved in the evaluation artifact so every score can be
audited.
