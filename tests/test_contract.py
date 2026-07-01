"""GrantGate tests: review guards, escrow tranche split, evidence/verify state machine."""

SPONSOR = "0xAAa0000000000000000000000000000000000001"
BUILDER = "0xBBb0000000000000000000000000000000000002"
STRANGER = "0xCCc0000000000000000000000000000000000003"
ONE_ETH = 1000000000000000000


# ------------------------------------------------------------- unit: normalize
def test_normalize_review_good(contract):
    n = contract.normalize_review
    r = n({"met": True, "reason": "deployed contract + passing tests"})
    assert r["met"] is True and r["reason"].startswith("deployed")
    r = n({"met": False, "reason": "no proof of deployment"})
    assert r["met"] is False
    # truthy string / int coercion still yields a strict bool
    assert n({"met": "true", "reason": "x"})["met"] is True
    assert n({"met": 1, "reason": "x"})["met"] is True
    assert n({"met": 0, "reason": "x"})["met"] is False


def test_normalize_review_adversarial(contract):
    n = contract.normalize_review
    # non-dict inputs never raise -> conservative default
    assert n("junk") == {"met": False, "reason": "no reasoning"}
    assert n([1, 2, 3]) == {"met": False, "reason": "no reasoning"}
    assert n(12345) == {"met": False, "reason": "no reasoning"}
    assert n(None) == {"met": False, "reason": "no reasoning"}
    # empty dict -> the exact spec default
    assert n({}) == {"met": False, "reason": "no reasoning"}
    # missing met -> False; missing/blank reason -> "no reasoning"
    assert n({"reason": "something"})["met"] is False
    assert n({"met": True})["reason"] == "no reasoning"
    assert n({"met": True, "reason": "   "})["reason"] == "no reasoning"
    # junk met value -> conservative False, and output is always a real bool
    assert n({"met": {"weird": 1}, "reason": "x"})["met"] is False
    assert isinstance(n({"met": "maybe", "reason": "x"})["met"], bool)


# ------------------------------------------------------------- unit: validate
def test_validate_review(contract):
    v = contract.validate_review
    assert v({"met": True, "reason": "clear evidence"})
    assert v({"met": False, "reason": "insufficient"})
    # adversarial
    assert not v("not a dict")
    assert not v({"reason": "missing met"})            # missing met
    assert not v({"met": "true", "reason": "x"})       # met not a real bool
    assert not v({"met": 1, "reason": "x"})            # int is not bool
    assert not v({"met": True, "reason": "   "})       # blank reason
    assert not v({"met": True})                        # missing reason
    # normalize output is always valid
    assert v(contract.normalize_review({}))
    assert v(contract.normalize_review("junk"))


def _new(contract):
    return contract, contract.GrantGate()


# ---------------------------------------------------------- integration flow
def test_full_grant_flow(contract):
    mod, c = _new(contract)
    mod.gl.message.sender_address = SPONSOR
    mod.gl.message.value = ONE_ETH
    gid = c.fund_grant(BUILDER, "Ship a GenLayer indexer", ["Design doc", "Working prototype"])

    g = c.get_grant(gid)
    assert g["exists"] is True
    assert g["sponsor"] == SPONSOR and g["builder"] == BUILDER
    # two milestones -> two tranches that sum to the locked pool
    assert len(g["milestones"]) == 2
    assert g["milestones"][0]["tranche_wei"] == ONE_ETH // 2
    assert g["milestones"][1]["tranche_wei"] == ONE_ETH - ONE_ETH // 2
    assert sum(m["tranche_wei"] for m in g["milestones"]) == ONE_ETH
    assert g["pool_wei"] == ONE_ETH and g["released_wei"] == 0
    assert all(m["state"] == "pending" for m in g["milestones"])

    # sponsor is NOT the builder -> cannot submit evidence (identity guard)
    try:
        c.submit_evidence(gid, 0, "trust me it's done")
        assert False, "sponsor must not submit evidence"
    except Exception:
        pass

    # a stranger cannot submit either
    mod.gl.message.sender_address = STRANGER
    try:
        c.submit_evidence(gid, 0, "hi")
        assert False, "stranger rejected"
    except Exception:
        pass

    # builder submits genuine evidence
    mod.gl.message.sender_address = BUILDER
    r = c.submit_evidence(gid, 0, "PR #12 merged, design doc at ipfs://... reviewed by 3 people")
    assert r["state"] == "pending"

    # verify: under the shim exec_prompt -> {} -> met defaults to False -> stays pending
    out = c.verify_milestone(gid, 0)
    assert isinstance(out["met"], bool)     # decisive field is a genuine bool
    assert out["met"] is False
    assert out["state"] == "pending"

    g2 = c.get_grant(gid)
    assert g2["milestones"][0]["state"] == "pending"   # not released without consensus met=true
    assert g2["released_wei"] == 0

    st = c.stats()
    assert st["total_grants"] == 1
    assert st["milestones_released"] == 0
    assert st["released_wei"] == "0" and isinstance(st["released_wei"], str)
    mod.gl.message.sender_address = SPONSOR


# ------------------------------------------------------------ guard coverage
def test_fund_requires_value(contract):
    mod, c = _new(contract)
    mod.gl.message.sender_address = SPONSOR
    mod.gl.message.value = 0
    try:
        c.fund_grant(BUILDER, "no money attached", ["m1"])
        assert False, "must reject zero-value grant"
    except Exception:
        pass
    mod.gl.message.value = ONE_ETH


def test_fund_requires_a_milestone(contract):
    mod, c = _new(contract)
    mod.gl.message.sender_address = SPONSOR
    mod.gl.message.value = ONE_ETH
    try:
        c.fund_grant(BUILDER, "no milestones", [])
        assert False, "must reject empty milestone list"
    except Exception:
        pass


def test_verify_requires_evidence(contract):
    mod, c = _new(contract)
    mod.gl.message.sender_address = SPONSOR
    mod.gl.message.value = ONE_ETH
    gid = c.fund_grant(BUILDER, "single milestone grant", ["Only milestone"])
    # single milestone -> whole pool is one tranche
    g = c.get_grant(gid)
    assert g["milestones"][0]["tranche_wei"] == ONE_ETH
    # verifying before any evidence is submitted must fail
    try:
        c.verify_milestone(gid, 0)
        assert False, "cannot verify without evidence"
    except Exception:
        pass


def test_unknown_grant_and_bad_index(contract):
    mod, c = _new(contract)
    mod.gl.message.sender_address = SPONSOR
    mod.gl.message.value = ONE_ETH
    assert c.get_grant("does-not-exist") == {"exists": False}
    gid = c.fund_grant(BUILDER, "grant", ["m1", "m2"])
    mod.gl.message.sender_address = BUILDER
    try:
        c.submit_evidence(gid, 9, "out of range")
        assert False, "index out of range must fail"
    except Exception:
        pass
