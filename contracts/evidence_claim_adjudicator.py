# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }
import hashlib
import json
import typing

from genlayer import *

"""
Evidence-Bound Claim Adjudicator
A reusable Intelligent Contract primitive: adjudicate a work claim against
public evidence, with validator consensus over bounded fields only.

Design notes (see README.md):
- Consensus never depends on free text. Validators must agree on the
  verdict category; the 0-100 score must land in the same band.
- The claimant can never adjudicate or finalize their own claim.
- A decided claim cannot be re-rolled with the same evidence; an appeal
  must attach new evidence (different evidence hash).
- Unreachable evidence yields an explicit verdict, never a guess.
"""

VERDICTS = ("supported", "partially_supported", "unsupported", "evidence_unreachable")
MAX_EVIDENCE_URLS = 5
MAX_STATEMENT_CHARS = 2000
MAX_CRITERIA_CHARS = 2000


def _canonical_hash(statement: str, criteria: str, evidence_urls: list) -> str:
    payload = json.dumps(
        {"s": statement.strip(), "c": criteria.strip(), "e": sorted(evidence_urls)},
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _evidence_hash(evidence_urls: list) -> str:
    return hashlib.sha256(json.dumps(sorted(evidence_urls)).encode()).hexdigest()


def _score_band(score: int) -> int:
    # Bands keep consensus stable: 0-24, 25-49, 50-74, 75-100.
    return min(score // 25, 3)


class EvidenceClaimAdjudicator(gl.Contract):
    owner: Address
    claim_count: u256
    # Parallel maps keyed by claim id (string), GenVM-friendly storage.
    claimant: TreeMap[str, str]
    statement: TreeMap[str, str]
    criteria: TreeMap[str, str]
    evidence_json: TreeMap[str, str]
    claim_hash: TreeMap[str, str]
    evidence_hash: TreeMap[str, str]
    status: TreeMap[str, str]  # open|appealable|pending_readjudication|final
    verdict: TreeMap[str, str]
    score: TreeMap[str, u256]
    reasons: TreeMap[str, str]
    seen_hashes: TreeMap[str, str]  # claim_hash -> claim_id (anti-duplicate)
    appealed: TreeMap[str, str]  # claim_id -> "1" once an appeal was used

    def __init__(self):
        self.owner = gl.message.sender_address
        self.claim_count = u256(0)

    # ---------- helpers ----------
    def _require_claim(self, claim_id: str) -> None:
        if claim_id not in self.status:
            raise gl.vm.UserError("claim_not_found")

    def _validate_inputs(self, statement: str, criteria: str, urls: list) -> None:
        if not statement.strip() or len(statement) > MAX_STATEMENT_CHARS:
            raise gl.vm.UserError("invalid_statement")
        if not criteria.strip() or len(criteria) > MAX_CRITERIA_CHARS:
            raise gl.vm.UserError("invalid_criteria")
        if not urls or len(urls) > MAX_EVIDENCE_URLS:
            raise gl.vm.UserError("invalid_evidence_count")
        for u in urls:
            if not (u.startswith("https://") or u.startswith("http://")):
                raise gl.vm.UserError("evidence_must_be_http_url")

    # ---------- write methods ----------
    @gl.public.write
    def open_claim(self, statement: str, criteria: str, evidence_urls: list) -> str:
        self._validate_inputs(statement, criteria, evidence_urls)
        chash = _canonical_hash(statement, criteria, evidence_urls)
        if chash in self.seen_hashes:
            raise gl.vm.UserError("duplicate_claim")
        claim_id = str(int(self.claim_count))
        self.claim_count = u256(int(self.claim_count) + 1)
        self.claimant[claim_id] = str(gl.message.sender_address)
        self.statement[claim_id] = statement
        self.criteria[claim_id] = criteria
        self.evidence_json[claim_id] = json.dumps(evidence_urls)
        self.claim_hash[claim_id] = chash
        self.evidence_hash[claim_id] = _evidence_hash(evidence_urls)
        self.status[claim_id] = "open"
        self.verdict[claim_id] = ""
        self.score[claim_id] = u256(0)
        self.reasons[claim_id] = ""
        self.seen_hashes[chash] = claim_id
        return claim_id

    @gl.public.write
    def adjudicate(self, claim_id: str) -> typing.Any:
        self._require_claim(claim_id)
        # Only a fresh claim, or one an appeal has moved to
        # pending_readjudication with new evidence, may be adjudicated.
        # A decided ("appealable") claim can never be re-rolled on the
        # same evidence by simply calling adjudicate again.
        if self.status[claim_id] not in ("open", "pending_readjudication"):
            raise gl.vm.UserError("claim_not_adjudicable")
        if str(gl.message.sender_address) == self.claimant[claim_id]:
            raise gl.vm.UserError("claimant_cannot_adjudicate_own_claim")

        statement = self.statement[claim_id]
        criteria = self.criteria[claim_id]
        urls = json.loads(self.evidence_json[claim_id])

        def analyze() -> str:
            pages = []
            reachable = 0
            for url in urls:
                try:
                    page = gl.nondet.web.render(url, mode="text")
                except Exception:
                    page = ""
                if page and page.strip():
                    reachable += 1
                pages.append({"url": url, "text": (page or "")[:6000]})
            if reachable == 0:
                return json.dumps(
                    {"verdict": "evidence_unreachable", "score": 0,
                     "reasons": "No evidence URL could be fetched."}
                )
            prompt = (
                "You adjudicate a work claim strictly against the evidence below.\n"
                "Do not use outside knowledge. If the evidence does not show it, "
                "it does not count.\n\n"
                f"CLAIM:\n{statement}\n\nACCEPTANCE CRITERIA:\n{criteria}\n\n"
                f"EVIDENCE (JSON):\n{json.dumps(pages)}\n\n"
                "Reply with ONLY a JSON object: "
                '{"verdict": one of "supported"|"partially_supported"|"unsupported", '
                '"score": integer 0-100 (how fully the criteria are evidenced), '
                '"reasons": one or two sentences citing specific evidence}.'
            )
            raw = gl.nondet.exec_prompt(prompt)
            data = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
            verdict = str(data.get("verdict", "")).strip()
            if verdict not in VERDICTS[:3]:
                raise gl.vm.UserError("verdict_out_of_bounds")
            score = max(0, min(100, int(data.get("score", 0))))
            return json.dumps(
                {"verdict": verdict, "score": score,
                 "reasons": str(data.get("reasons", ""))[:500]}
            )

        result = gl.eq_principle.prompt_comparative(
            analyze,
            "The two results are equivalent only if the verdict field is exactly "
            "the same AND the score falls in the same band "
            "(0-24, 25-49, 50-74, 75-100). Wording of reasons may differ.",
        )
        data = json.loads(result)
        self.verdict[claim_id] = data["verdict"]
        self.score[claim_id] = u256(int(data["score"]))
        self.reasons[claim_id] = data["reasons"]
        # First decision is appealable (once, with new evidence); after an
        # appeal has been used the next decision is final.
        self.status[claim_id] = "final" if claim_id in self.appealed else "appealable"
        return data

    @gl.public.write
    def appeal(self, claim_id: str, new_evidence_urls: list) -> None:
        self._require_claim(claim_id)
        if self.status[claim_id] != "appealable":
            raise gl.vm.UserError("claim_not_appealable")
        if claim_id in self.appealed:
            raise gl.vm.UserError("appeal_already_used")
        self._validate_inputs(self.statement[claim_id], self.criteria[claim_id],
                              new_evidence_urls)
        new_hash = _evidence_hash(new_evidence_urls)
        if new_hash == self.evidence_hash[claim_id]:
            raise gl.vm.UserError("appeal_requires_new_evidence")
        self.evidence_json[claim_id] = json.dumps(new_evidence_urls)
        self.evidence_hash[claim_id] = new_hash
        self.appealed[claim_id] = "1"
        # Distinct state: only now may adjudicate() run once more, on the
        # updated evidence. Without this transition a decided claim stays
        # "appealable" and adjudicate() rejects it.
        self.status[claim_id] = "pending_readjudication"

    @gl.public.write
    def finalize(self, claim_id: str) -> None:
        self._require_claim(claim_id)
        if str(gl.message.sender_address) == self.claimant[claim_id]:
            raise gl.vm.UserError("claimant_cannot_finalize_own_claim")
        if self.status[claim_id] != "appealable" or claim_id in self.appealed:
            raise gl.vm.UserError("claim_not_finalizable")
        self.status[claim_id] = "final"

    # ---------- view methods ----------
    @gl.public.view
    def get_claim(self, claim_id: str) -> typing.Any:
        self._require_claim(claim_id)
        return {
            "claim_id": claim_id,
            "claimant": self.claimant[claim_id],
            "statement": self.statement[claim_id],
            "criteria": self.criteria[claim_id],
            "evidence_urls": json.loads(self.evidence_json[claim_id]),
            "claim_hash": self.claim_hash[claim_id],
            "status": self.status[claim_id],
            "verdict": self.verdict[claim_id],
            "score": int(self.score[claim_id]),
            "score_band": _score_band(int(self.score[claim_id])),
            "reasons": self.reasons[claim_id],
            "appeal_used": claim_id in self.appealed,
        }

    @gl.public.view
    def get_claim_count(self) -> u256:
        return self.claim_count
