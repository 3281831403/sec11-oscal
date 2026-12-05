"""OSCAL assessment results: staged control evaluation and verdicts."""

from __future__ import annotations

ERROR = "invalid assessment result"
STAGES = ("parse", "index", "evaluate", "policy", "report")
STATUSES = ("satisfied", "partial", "not-satisfied", "not-assessed", "insufficient")
FINDING_STATUSES = ("satisfied", "partial", "not-satisfied")
RANK = {"satisfied": 3, "partial": 2, "not-satisfied": 1, "insufficient": 0}
POLICIES = ("strict", "relaxed")
DEFAULT_POLICY = "strict"
MAX_FINDINGS = 12
MAX_OBSERVATIONS = 16
MAX_REFS = 4
MAX_LABEL = 64
MAX_OBS_ID = 16
MAX_TTL = 1000000
COLLECT_LIMIT = 1000000
SEPARATORS = " ()/._-"


def _base(state, stage):
    state = dict(state)
    state["stage"] = stage
    state["stages"] = list(STAGES[: STAGES.index(stage) + 1])
    return state


def _reject(stage, reason):
    return {
        "state": "rejected",
        "stage": stage,
        "reason": reason,
        "stages": list(STAGES[: STAGES.index(stage) + 1]),
        "verdict": "undetermined",
        "controls": {},
        "counts": {"controls": 0, "required": 0, "blocking": []},
    }


def _text(value, limit):
    if not isinstance(value, str) or not value.isascii():
        raise ValueError(ERROR)
    if not 1 <= len(value) <= limit:
        raise ValueError(ERROR)
    if any(char.isspace() for char in value):
        raise ValueError(ERROR)
    return value


def _stamp(value):
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(ERROR)
    if not 0 <= value <= COLLECT_LIMIT:
        raise ValueError(ERROR)
    return value


def profile(policy=DEFAULT_POLICY):
    """Report the assessment budget and the vocabulary a policy accepts."""
    if policy not in POLICIES:
        raise ValueError(ERROR)
    return {
        "policy": policy,
        "statuses": list(STATUSES),
        "finding_statuses": list(FINDING_STATUSES),
        "max_findings": MAX_FINDINGS,
        "max_observations": MAX_OBSERVATIONS,
        "relaxed": policy == "relaxed",
        "stages": list(STAGES),
    }


def normalize_control(value):
    """Fold one control reference into the dotted lowercase form."""
    if not isinstance(value, str):
        raise ValueError(ERROR)
    text = value.strip()
    out = []
    for char in text:
        if char.isalnum():
            out.append(char)
        elif char in "._-":
            if out and out[-1] != ".":
                out.append(".")
        else:
            raise ValueError(ERROR)
    folded = "".join(out).strip(".")
    if not 1 <= len(folded) <= 24:
        raise ValueError(ERROR)
    return folded


def _observation(item):
    if not isinstance(item, dict) or set(item) != {"id", "collected", "ttl"}:
        raise ValueError(ERROR)
    ident = _text(item["id"], MAX_OBS_ID)
    if not ident.startswith("obs-") or not ident[4:].isdigit():
        raise ValueError(ERROR)
    return {
        "id": ident,
        "collected": _stamp(item["collected"]),
        "ttl": _stamp(item["ttl"]),
    }


def load_result(document):
    """Parse one assessment result and index its evidence."""
    if not isinstance(document, dict):
        raise ValueError(ERROR)
    if set(document) != {"id", "findings", "observations"}:
        raise ValueError(ERROR)
    ident = _text(document["id"], MAX_LABEL)
    findings = document["findings"]
    observations = document["observations"]
    if not isinstance(findings, list) or not 1 <= len(findings) <= MAX_FINDINGS:
        raise ValueError(ERROR)
    if not isinstance(observations, list) or not 1 <= len(observations) <= MAX_OBSERVATIONS:
        raise ValueError(ERROR)
    evidence = {}
    for item in observations:
        record = _observation(item)
        evidence[record["id"]] = record
    parsed = []
    seen = set()
    for item in findings:
        if not isinstance(item, dict) or set(item) != {"control", "status", "observations"}:
            raise ValueError(ERROR)
        control = normalize_control(item["control"])
        status = item["status"]
        if status not in FINDING_STATUSES:
            raise ValueError(ERROR)
        refs = item["observations"]
        if not isinstance(refs, list) or len(refs) > MAX_REFS:
            raise ValueError(ERROR)
        for ref in refs:
            _text(ref, MAX_OBS_ID)
        ordered = sorted(set(refs))
        signature = (control, status, tuple(ordered))
        seen.add(signature)
        parsed.append({"control": control, "status": status, "observations": ordered})
    state = {
        "state": "parsed",
        "id": ident,
        "findings": parsed,
        "observations": evidence,
    }
    return _base(state, "parse")


def map_result(loaded, catalog):
    """Index findings against a catalog and bind every evidence reference."""
    if loaded.get("state") != "parsed":
        return loaded
    if not isinstance(catalog, dict) or not catalog:
        raise ValueError(ERROR)
    controls = {}
    for key, value in catalog.items():
        control = normalize_control(key)
        if control in controls:
            raise ValueError(ERROR)
        if not isinstance(value, dict) or set(value) != {"required"}:
            raise ValueError(ERROR)
        if not isinstance(value["required"], bool):
            raise ValueError(ERROR)
        controls[control] = {"required": value["required"]}
    evidence = loaded["observations"]
    findings = []
    for item in loaded["findings"]:
        if item["control"] not in controls:
            raise ValueError(ERROR)
        findings.append(dict(item))
    state = dict(loaded)
    state["catalog"] = controls
    state["findings"] = findings
    state["state"] = "indexed"
    return _base(state, "index")


def evaluate_result(indexed, now, policy=DEFAULT_POLICY):
    """Fold evidence freshness and finding precedence into control statuses."""
    if policy not in POLICIES:
        raise ValueError(ERROR)
    if indexed.get("state") != "indexed":
        return indexed
    now = _stamp(now)
    evidence = indexed["observations"]
    merged = {}
    for item in indexed["findings"]:
        control = item["control"]
        fresh = True
        for ref in item["observations"]:
            record = evidence[ref]
            if record["collected"] + record["ttl"] <= now:
                fresh = False
        if not fresh:
            state = "insufficient"
        else:
            state = item["status"]
        current = merged.get(control)
        if current is None or RANK[state] > RANK[current]:
            merged[control] = state
    controls = {}
    for control, spec in indexed["catalog"].items():
        controls[control] = {
            "required": spec["required"],
            "status": merged.get(control, "satisfied"),
        }
    state = dict(indexed)
    state["controls"] = controls
    state["now"] = now
    state["policy"] = policy
    state["state"] = "evaluated"
    return _base(state, "evaluate")


def judge(state, policy=DEFAULT_POLICY):
    """Decide the verdict a policy draws from the evaluated controls."""
    if policy not in POLICIES:
        raise ValueError(ERROR)
    if state.get("state") != "evaluated":
        return state
    blocking = []
    for control in sorted(state["controls"]):
        item = state["controls"][control]
        if item["status"] == "not-assessed":
            if item["required"]:
                blocking.append(control)
            continue
        if item["status"] == "not-satisfied":
            if item["required"]:
                blocking.append(control)
        elif item["status"] == "insufficient":
            if item["required"] or policy == "strict":
                blocking.append(control)
        elif item["status"] == "partial":
            if item["required"]:
                blocking.append(control)
    verdict = "pass" if not blocking else "fail"
    state = dict(state)
    state["verdict"] = verdict
    state["counts"] = {
        "controls": len(state["controls"]),
        "required": sum(1 for item in state["controls"].values() if item["required"]),
        "blocking": blocking,
    }
    state["state"] = "judged"
    return _base(state, "policy")


def run_assessment(catalog, document, now, policy=DEFAULT_POLICY):
    """Walk parse, index, evaluate, policy and report over one result."""
    if policy not in POLICIES:
        raise ValueError(ERROR)
    try:
        loaded = load_result(document)
    except ValueError:
        return _reject("parse", "malformed_result")
    try:
        indexed = map_result(loaded, catalog)
    except ValueError:
        return _reject("index", "unmapped_reference")
    evaluated = evaluate_result(indexed, now, policy)
    if evaluated.get("state") != "evaluated":
        return _reject("evaluate", "stale_evidence")
    judged = judge(evaluated, policy)
    result = {
        "state": "reported",
        "stage": "report",
        "reason": "",
        "stages": list(STAGES),
        "verdict": judged["verdict"],
        "controls": {
            control: dict(item) for control, item in judged["controls"].items()
        },
        "counts": dict(judged["counts"]),
        "policy": policy,
    }
    return result