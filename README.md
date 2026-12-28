# Evidence-Bound Claim Adjudicator

A reusable GenLayer Intelligent Contract primitive that adjudicates work
claims against public evidence — instead of trusting a submitter's
self-report.

## Problem

Agent and contributor reward systems keep hitting the same question: did
the claimed work actually happen, and does the evidence support it? A plain
storage contract cannot judge unstructured evidence, and a thin "AI decides
X" wrapper gives validators nothing stable to agree on.

## How it works

1. **Open** — a claimant submits a structured statement, acceptance
   criteria, and up to 5 evidence URLs. The contract stores a hash of the
   canonical claim; the same claim cannot be resubmitted under a new ID.
2. **Adjudicate** — a different caller triggers adjudication. Validators
   independently fetch the evidence (`gl.nondet.web.render`) and evaluate it
   against the claim's own criteria, returning a bounded verdict
   (`supported` / `partially_supported` / `unsupported` /
   `evidence_unreachable`), a 0–100 support score, and short cited reasons.
3. **Consensus** — comparative equivalence principle over bounded fields
   only: validators must agree on the verdict category and land in the same
   score band (0–24 / 25–49 / 50–74 / 75–100). Free-text reasoning is
   recorded for audit; it is never what consensus depends on.
4. **Appeal / finalize** — explicit state machine
   `open → appealable → pending_readjudication → final`. The claimant
   cannot adjudicate or finalize their own claim. `adjudicate` runs only
   while a claim is `open`, or after an appeal has updated the evidence
   and moved it to `pending_readjudication` — a decided claim can never
   be re-rolled on the same evidence by calling `adjudicate` again.
   One appeal is allowed and it must attach *new* evidence
   (different evidence hash) — re-rolling the same inputs is rejected.
   Unreachable evidence produces an explicit verdict, never a guess.

## Why a primitive, not a demo

Any system that pays for claimed work — contributor rewards, agent task
markets, grant milestones, bounty programs — needs exactly this transition:
evidence-bound, validator-checked judgment with an auditable record. The
rubric and evidence sources are inputs, so other builders reuse the
contract without forking the logic.

## Methods

| Method | Type | Notes |
|---|---|---|
| `open_claim(statement, criteria, evidence_urls)` | write | validates bounds, rejects duplicate claim hash |
| `adjudicate(claim_id)` | write | not callable by claimant; fetch + LLM under comparative equivalence |
| `appeal(claim_id, new_evidence_urls)` | write | once only, new evidence hash required |
| `finalize(claim_id)` | write | not callable by claimant |
| `get_claim(claim_id)` | view | full record incl. verdict, score, band, reasons |
| `get_claim_count()` | view | total claims opened |

## Tests

Local deterministic logic tests (stubbed `genlayer` module — they verify
the state machine, not live validator consensus):

```bash
python3 tests/test_adjudicator.py
# PASS test_appeal_requires_new_evidence_and_only_once
# PASS test_duplicate_rejected
# PASS test_happy_path_and_finalize
# PASS test_input_bounds
# PASS test_self_adjudication_and_finalize_rejected
# PASS test_unreachable_evidence
# PASS test_verdict_out_of_bounds_rejected
```

## Honest limitations

- Evidence must be publicly fetchable URLs; private dashboards won't render.
- The LLM judges only the fetched text (truncated per page); criteria
  should be checkable from that text.
- Deployed on GenLayer Studionet (chain 61999) 23 Dec 2026:
  contract `0xD1857a34Ef7e291f5c23646cf249Fcb44cBDF68A`
  Explorer: https://explorer-studio.genlayer.com/address/0xD1857a34Ef7e291f5c23646cf249Fcb44cBDF68A
  Live run: claim 0 opened against this repository as evidence and
  adjudicated from a second wallet — verdict `supported`, score 100,
  status `appealable`. Deploy tx
  `0x7154c071d760e2046c1f364d685ee165163d64649ceebeb490f46947c548a943`,
  adjudicate tx
  `0x04254834196b7e3f3ddc76837c4af76d1eaac51ab6f7dd33d7fe2474e7ae1bdb`.
