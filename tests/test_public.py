"""Public smoke tests for OSCAL assessment result evaluation."""

from __future__ import annotations

import pytest

from oscal import (
    STAGES,
    evaluate_result,
    judge,
    load_result,
    map_result,
    normalize_control,
    profile,
    run_assessment,
)

CATALOG = {"ac-2": {"required": True}, "ac-3": {"required": False}}


def obs(ident="obs-1", collected=100, ttl=20):
    return {"id": ident, "collected": collected, "ttl": ttl}


def finding(control="ac-2", status="satisfied", refs=("obs-1",)):
    return {"control": control, "status": status, "observations": list(refs)}


def doc(findings=None, observations=None, ident="ar-1"):
    return {
        "id": ident,
        "findings": [finding()] if findings is None else list(findings),
        "observations": [obs()] if observations is None else list(observations),
    }


def evaluated(document, now, policy="strict"):
    return evaluate_result(map_result(load_result(document), CATALOG), now, policy)


def test_profile_and_control_references_are_folded():
    front = profile()
    assert front["policy"] == "strict"
    assert front["max_findings"] == 12 and front["max_observations"] == 16
    assert front["stages"] == list(STAGES)
    assert profile("relaxed")["relaxed"] is True
    assert normalize_control("AC-2 (1)") == "ac.2.1"
    assert normalize_control(" ac-2/1 ") == "ac.2.1"
    assert normalize_control("ac_2.1") == "ac.2.1"
    with pytest.raises(ValueError):
        normalize_control("ac 2$")
    with pytest.raises(ValueError):
        normalize_control("a" * 25)
    with pytest.raises(ValueError):
        profile("loose")


def test_duplicate_and_unknown_evidence_are_refused():
    duplicate = doc(observations=[obs("obs-1"), obs("obs-1")])
    with pytest.raises(ValueError):
        load_result(duplicate)
    twice = doc(findings=[finding(), finding()])
    with pytest.raises(ValueError):
        load_result(twice)
    dangling = doc(findings=[finding(refs=("obs-9",))])
    with pytest.raises(ValueError):
        map_result(load_result(dangling), CATALOG)
    unknown = doc(findings=[finding(control="zz-9")])
    with pytest.raises(ValueError):
        map_result(load_result(unknown), CATALOG)


def test_freshness_edge_and_stale_downgrade():
    fresh = evaluated(doc(), 120)
    assert fresh["controls"]["ac.2"]["status"] == "satisfied"
    stale = evaluated(doc(), 121)
    assert stale["controls"]["ac.2"]["status"] == "insufficient"
    assert judge(stale)["verdict"] == "fail"


def test_status_precedence_and_partial_policy():
    mixed = doc(
        findings=[
            finding(status="satisfied", refs=("obs-1",)),
            finding(status="not-satisfied", refs=("obs-2",)),
            finding(status="partial", refs=("obs-1",)),
        ],
        observations=[obs("obs-1"), obs("obs-2")],
    )
    merged = evaluated(mixed, 120)
    assert merged["controls"]["ac.2"]["status"] == "not-satisfied"
    partial = doc(findings=[finding(status="partial")])
    assert judge(evaluated(partial, 120))["verdict"] == "fail"
    assert judge(evaluated(partial, 120, "relaxed"), "relaxed")["verdict"] == "pass"


def test_required_control_without_finding_blocks_the_verdict():
    only_optional = doc(findings=[finding(control="ac-3")])
    out = run_assessment(CATALOG, only_optional, 120)
    assert out["state"] == "reported"
    assert out["controls"]["ac.2"]["status"] == "not-assessed"
    assert out["verdict"] == "fail"
    assert out["counts"]["blocking"] == ["ac.2"]
    assert out["counts"]["required"] == 1
