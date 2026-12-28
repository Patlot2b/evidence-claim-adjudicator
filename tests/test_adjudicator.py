"""Local logic tests with a stubbed `genlayer` module.

These test the deterministic state machine (duplicates, self-adjudication,
appeal rules, bounds). They do NOT test live validator consensus — that
requires GenLayer Studio/testnet deployment.
Run: python3 -m pytest tests/ -q   (or: python3 tests/test_adjudicator.py)
"""
import json
import sys
import types

# ---- stub genlayer ----
gl_mod = types.ModuleType("genlayer")


class _UserError(Exception):
    pass


class _VM:
    UserError = _UserError


class _Msg:
    sender_address = "0xCLAIMANT"


class _Contract:
    pass


def _decorator(fn):
    return fn


class _Public:
    write = staticmethod(_decorator)
    view = staticmethod(_decorator)


class _Web:
    pages = {}

    @classmethod
    def render(cls, url, mode="text"):
        if url not in cls.pages:
            raise RuntimeError("unreachable")
        return cls.pages[url]


class _Nondet:
    web = _Web
    prompt_reply = '{"verdict":"supported","score":90,"reasons":"PR merged, tests green."}'

    @classmethod
    def exec_prompt(cls, prompt):
        return cls.prompt_reply


class _Eq:
    @staticmethod
    def prompt_comparative(fn, principle):
        assert "verdict" in principle and "band" in principle
        return fn()


class _GL:
    Contract = _Contract
    public = _Public
    vm = _VM
    message = _Msg
    nondet = _Nondet
    eq_principle = _Eq


gl_mod.gl = _GL
gl_mod.Address = str
gl_mod.TreeMap = dict
gl_mod.u256 = int
sys.modules["genlayer"] = gl_mod
sys.path.insert(0, "contracts")

from evidence_claim_adjudicator import EvidenceClaimAdjudicator  # noqa: E402


def fresh():
    c = EvidenceClaimAdjudicator()
    for name in ("claimant", "statement", "criteria", "evidence_json",
                 "claim_hash", "evidence_hash", "status", "verdict",
                 "score", "reasons", "seen_hashes", "appealed"):
        setattr(c, name, {})
    c.claim_count = 0
    _Msg.sender_address = "0xCLAIMANT"
    _Web.pages = {"https://example.com/pr/1": "PR merged. All tests passed."}
    _Nondet.prompt_reply = '{"verdict":"supported","score":90,"reasons":"merged"}'
    return c


def expect_error(fn, code):
    try:
        fn()
    except _UserError as e:
        assert str(e) == code, f"{e} != {code}"
        return
    raise AssertionError(f"expected {code}")


def test_happy_path_and_finalize():
    c = fresh()
    cid = c.open_claim("Shipped feature X", "PR merged + tests green",
                       ["https://example.com/pr/1"])
    assert c.get_claim(cid)["status"] == "open"
    _Msg.sender_address = "0xREVIEWER"
    out = c.adjudicate(cid)
    assert out["verdict"] == "supported" and out["score"] == 90
    assert c.get_claim(cid)["status"] == "appealable"
    assert c.get_claim(cid)["score_band"] == 3
    c.finalize(cid)
    assert c.get_claim(cid)["status"] == "final"
    expect_error(lambda: c.adjudicate(cid), "claim_not_adjudicable")


def test_duplicate_rejected():
    c = fresh()
    c.open_claim("A", "B", ["https://example.com/pr/1"])
    expect_error(lambda: c.open_claim("A", "B", ["https://example.com/pr/1"]),
                 "duplicate_claim")


def test_self_adjudication_and_finalize_rejected():
    c = fresh()
    cid = c.open_claim("A", "B", ["https://example.com/pr/1"])
    expect_error(lambda: c.adjudicate(cid), "claimant_cannot_adjudicate_own_claim")
    _Msg.sender_address = "0xREVIEWER"
    c.adjudicate(cid)
    _Msg.sender_address = "0xCLAIMANT"
    expect_error(lambda: c.finalize(cid), "claimant_cannot_finalize_own_claim")


def test_unreachable_evidence():
    c = fresh()
    cid = c.open_claim("A", "B", ["https://example.com/gone"])
    _Msg.sender_address = "0xREVIEWER"
    out = c.adjudicate(cid)
    assert out["verdict"] == "evidence_unreachable" and out["score"] == 0


def test_appeal_requires_new_evidence_and_only_once():
    c = fresh()
    cid = c.open_claim("A", "B", ["https://example.com/pr/1"])
    _Msg.sender_address = "0xREVIEWER"
    c.adjudicate(cid)
    expect_error(lambda: c.appeal(cid, ["https://example.com/pr/1"]),
                 "appeal_requires_new_evidence")
    _Web.pages["https://example.com/pr/2"] = "Follow-up merged."
    c.appeal(cid, ["https://example.com/pr/2"])
    assert c.get_claim(cid)["status"] == "pending_readjudication"
    expect_error(lambda: c.appeal(cid, ["https://example.com/pr/1"]),
                 "claim_not_appealable")
    c.adjudicate(cid)
    assert c.get_claim(cid)["status"] == "final"


def test_no_readjudication_without_appeal():
    # Steward rejection 2026-12-28: a non-claimant could call adjudicate
    # again after the first ruling and overwrite it on the same evidence
    # without consuming the appeal. That must now be rejected and the
    # recorded ruling must stay untouched.
    c = fresh()
    cid = c.open_claim("A", "B", ["https://example.com/pr/1"])
    _Msg.sender_address = "0xREVIEWER"
    c.adjudicate(cid)
    assert c.get_claim(cid)["status"] == "appealable"
    _Nondet.prompt_reply = '{"verdict":"unsupported","score":5,"reasons":"reroll"}'
    _Msg.sender_address = "0xSTRANGER"
    expect_error(lambda: c.adjudicate(cid), "claim_not_adjudicable")
    claim = c.get_claim(cid)
    assert claim["verdict"] == "supported" and claim["score"] == 90
    assert claim["appeal_used"] is False
    # The legitimate path still works: appeal with new evidence, then
    # exactly one readjudication, ending final.
    _Web.pages["https://example.com/pr/2"] = "Follow-up merged."
    c.appeal(cid, ["https://example.com/pr/2"])
    c.adjudicate(cid)
    assert c.get_claim(cid)["status"] == "final"
    expect_error(lambda: c.adjudicate(cid), "claim_not_adjudicable")


def test_input_bounds():
    c = fresh()
    expect_error(lambda: c.open_claim("", "B", ["https://x.co"]), "invalid_statement")
    expect_error(lambda: c.open_claim("A", "B", []), "invalid_evidence_count")
    expect_error(lambda: c.open_claim("A", "B", ["ftp://x"]), "evidence_must_be_http_url")
    expect_error(lambda: c.open_claim("A", "B", ["https://x.co"] * 6),
                 "invalid_evidence_count")


def test_verdict_out_of_bounds_rejected():
    c = fresh()
    cid = c.open_claim("A", "B", ["https://example.com/pr/1"])
    _Nondet.prompt_reply = '{"verdict":"maybe","score":50,"reasons":"?"}'
    _Msg.sender_address = "0xREVIEWER"
    expect_error(lambda: c.adjudicate(cid), "verdict_out_of_bounds")


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn()
            print(f"PASS {name}")
    print("ALL PASS")
