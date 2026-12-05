"""OSCAL assessment results: staged control evaluation and verdicts.

The assessment walks five stages: parse (reference folding and registration
checks), index (catalog and evidence binding), evaluate (freshness and
finding precedence), policy/judge (verdict rules) and report (envelope).
Any stage that rejects a submission stops there and returns an undetermined
verdict with an empty control/blocking list.
"""

from __future__ import annotations

ERROR = "invalid assessment result"
STAGES = ("parse", "index", "evaluate", "policy", "report")
STATUSES = ("satisfied", "partial", "not-satisfied", "not-assessed", "insufficient")
FINDING_STATUSES = ("satisfied", "partial", "not-satisfied")
# Goodness ordering for merging several findings on one control: the smaller
# the rank, the more severe the outcome.  Merge keeps the minimum rank, so
# not-satisfied overrides partial which overrides satisfied, and
# insufficient (rank 0) is the heaviest outcome of all.
RANK = {"satisfied": 3, "partial": 2, "not-satisfied": 1, "insufficient": 0}
POLICIES = ("strict", "relaxed")
DEFAULT_POLICY = "strict"
MAX_FINDINGS = 12
MAX_OBSERVATIONS = 16
MAX_REFS = 4
MAX_LABEL = 64
MAX_OBS_ID = 16
MAX_CONTROL = 24
MAX_TTL = 1000000
COLLECT_LIMIT = 1000000
# Every character in this set folds into a single dotted separator.  It
# covers the allowed reference spellings: abbreviated/hyphenated ids,
# parenthesized layers ("AC-2 (1)"), slash hierarchies ("ac-2/1"), and the
# underscore/dot spellings already used inside the dotted form.
SEPARATORS = " ()/._-"
OBS_PREFIX = "obs-"


def _base(state, stage):
    state = dict(state)
    state["stage"] = stage
    state["stages"] = list(STAGES[: STAGES.index(stage) + 1])
    return state


def _reject(stage, reason):
    """Envelope returned when a stage refuses the whole submission."""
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
    """Fold one control reference into the lowercase dotted form.

    Differences of case and of separator spelling are therefore equivalent:
    ``"AC-2 (1)"``, ``" ac-2/1 "`` and ``"ac_2.1"`` all fold to
    ``"ac.2.1"``.  Characters that cannot be folded and references whose
    folded form is empty or over the length limit raise ``ValueError``.
    """
    if not isinstance(value, str):
        raise ValueError(ERROR)
    text = value.strip()
    out = []
    for char in text:
        if char.isalnum():
            out.append(char.lower())
        elif char in SEPARATORS:
            # Collapse runs of separators and ignore one sitting at the
            # current boundary; outer dots are stripped below anyway.
            if out and out[-1] != ".":
                out.append(".")
        else:
            raise ValueError(ERROR)
    folded = "".join(out).strip(".")
    if not 1 <= len(folded) <= MAX_CONTROL:
        raise ValueError(ERROR)
    return folded


def _observation(item):
    if not isinstance(item, dict) or set(item) != {"id", "collected", "ttl"}:
        raise ValueError(ERROR)
    ident = _text(item["id"], MAX_OBS_ID)
    digits = ident[len(OBS_PREFIX):]
    if not ident.startswith(OBS_PREFIX) or not digits.isdigit():
        raise ValueError(ERROR)
    return {
        "id": ident,
        "collected": _stamp(item["collected"]),
        "ttl": _stamp(item["ttl"]),
    }


def load_result(document):
    """Parse one assessment result and register its evidence."""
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

    # Event observations are the credentials behind every conclusion: their
    # ids carry the fixed prefix plus digits and may be registered once only.
    evidence = {}
    for item in observations:
        record = _observation(item)
        if record["id"] in evidence:
            raise ValueError(ERROR)
        evidence[record["id"]] = record

    parsed = []
    seen_signatures = set()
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
        # The credential group is a set, so reference order and repeated
        # entries inside one finding do not change its identity.
        ordered = sorted(set(refs))
        signature = (control, status, tuple(ordered))
        # Same control + same status + same credential group may only appear
        # once; a repeat rejects the whole submission.
        if signature in seen_signatures:
            raise ValueError(ERROR)
        seen_signatures.add(signature)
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
        # Case/separator aliases in the catalog must not collide either.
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
        # Every conclusion must point at a control that exists in the
        # directory...
        if item["control"] not in controls:
            raise ValueError(ERROR)
        # ...and every credential it cites must exist in the observation
        # list.  Either kind of dangling reference stops at the index stage.
        for ref in item["observations"]:
            if ref not in evidence:
                raise ValueError(ERROR)
        findings.append(dict(item))

    state = dict(loaded)
    state["catalog"] = controls
    state["findings"] = findings
    state["state"] = "indexed"
    return _base(state, "index")


def _finding_status(item, evidence, now, policy):
    """Evaluate one finding's declared status against its credentials."""
    refs = item["observations"]
    if not refs:
        # A conclusion carrying no credential can only be insufficient under
        # the strict policy; relaxed keeps the declared status for judging.
        if policy == "strict":
            return "insufficient"
        return item["status"]

    for ref in refs:
        record = evidence[ref]
        endpoint = record["collected"] + record["ttl"]
        # collected + ttl == now is still valid; only an endpoint strictly
        # smaller than now means the credential has expired.  An expired
        # credential downgrades the whole conclusion to insufficient.
        if endpoint < now:
            return "insufficient"
    return item["status"]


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
        status = _finding_status(item, evidence, now, policy)
        current = merged.get(control)
        # Worst outcome wins: with the goodness ranks above, the smaller rank
        # is the more severe status.  This merge is commutative, so the result
        # is independent of the order findings are written in.
        if current is None or RANK[status] < RANK[current]:
            merged[control] = status

    controls = {}
    for control, spec in indexed["catalog"].items():
        controls[control] = {
            "required": spec["required"],
            # A catalog control with no conclusion at all is not assessed.
            "status": merged.get(control, "not-assessed"),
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
    # Sorted traversal keeps the blocking list deterministic and order-free.
    for control in sorted(state["controls"]):
        item = state["controls"][control]
        status = item["status"]
        required = item["required"]

        if status == "not-satisfied":
            # Not-satisfied always fails for a required control; an optional
            # control's failure does not affect the conclusion.
            if required:
                blocking.append(control)
        elif status == "not-assessed":
            # Missing assessment only blocks when the control is required.
            if required:
                blocking.append(control)
        elif status == "insufficient":
            # Required insufficient evidence always blocks.  Under relaxed
            # the optional-control insufficient cases are released; under
            # strict they block as well.
            if required or policy == "strict":
                blocking.append(control)
        elif status == "partial":
            # Strict counts partial satisfaction as failure; relaxed lets
            # partial conclusions pass (the public fixture pins a required
            # partial passing under relaxed).
            if policy == "strict":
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
    """Walk parse, index, evaluate, policy and report over one result.

    A refusal at any stage stops the pipeline at that stage and returns the
    undetermined verdict with empty control/blocking lists.
    """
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

    return {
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
