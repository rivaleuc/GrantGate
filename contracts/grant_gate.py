# { "Depends": "py-genlayer:1jb45aa8ynh2a9c9xn3b7qqh8sm5q93hwfp7jqmwsfhh8jpz09h6" }
"""
GrantGate — milestone-based grant escrow, released by GenLayer validator consensus.

A sponsor funds a grant for a builder, locking the full amount on-chain and
splitting it into one tranche per milestone (the final tranche absorbs any
rounding remainder). The builder submits evidence for a milestone; then
`verify_milestone` has every validator independently read the milestone and its
evidence and decide whether the work is GENUINELY complete. A tranche is released
only when validators AGREE on the boolean `met` — comparative equivalence on the
decision itself, not on the wording of the reasoning.

Evidence quality is a judgement call that no deterministic rule can make: a
builder could trivially game a keyword check or a hash comparison. GrantGate
delegates that judgement to nondeterministic LLM review and accepts the release
only when independent validators reach the same verdict.
"""
import json
from genlayer import *

MAX_MILESTONES = 20


def normalize_review(raw) -> dict:
    """Coerce a raw model reply into a strict {met: bool, reason: str} shape.

    Never raises. Under the shim (exec_prompt -> {}) this returns the conservative
    default {met: False, reason: "no reasoning"} so a tranche is never released by
    accident when no genuine verdict was produced.
    """
    if not isinstance(raw, dict):
        raw = {}
    met = raw.get("met", False)
    if isinstance(met, bool):
        met_val = met
    elif isinstance(met, int):            # bool is handled above
        met_val = met != 0
    elif isinstance(met, str):
        met_val = met.strip().lower() in ("true", "yes", "1", "met", "done")
    else:
        met_val = False                   # conservative default when unclear
    reason = raw.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        reason = "no reasoning"
    return {"met": met_val, "reason": reason[:600]}


def validate_review(data) -> bool:
    """The invariant validators enforce: `met` is a real bool, reason is non-empty."""
    if not isinstance(data, dict):
        return False
    if not isinstance(data.get("met"), bool):
        return False
    r = data.get("reason")
    return isinstance(r, str) and bool(r.strip())


class GrantGate(gl.Contract):
    grants: TreeMap[str, str]
    grant_count: u256
    released_count: u256
    released_total_wei: u256

    def __init__(self):
        self.grant_count = u256(0)
        self.released_count = u256(0)
        self.released_total_wei = u256(0)

    # ---------------------------------------------------------------- fund
    @gl.public.write.payable
    def fund_grant(self, builder: str, description: str, milestones: list) -> str:
        """Sponsor locks the attached value and splits it into equal tranches."""
        value = int(gl.message.value)
        if value <= 0:
            raise Exception("must lock a positive grant amount")
        if not isinstance(milestones, list) or len(milestones) < 1:
            raise Exception("at least one milestone required")
        if len(milestones) > MAX_MILESTONES:
            raise Exception("too many milestones")
        builder = str(builder).strip()
        if not builder:
            raise Exception("builder address required")
        description = str(description).strip()

        titles = []
        for m in milestones:
            if isinstance(m, dict):
                t = str(m.get("title", "")).strip()
            else:
                t = str(m).strip()
            if not t:
                raise Exception("each milestone needs a title")
            titles.append(t[:300])

        n = len(titles)
        base = value // n
        ms = []
        for i, t in enumerate(titles):
            # equal tranches; the final milestone absorbs the rounding remainder
            tranche = base if i < n - 1 else value - base * (n - 1)
            ms.append({"title": t, "evidence": "", "state": "pending", "tranche_wei": tranche})

        key = str(int(self.grant_count))
        rec = {
            "sponsor": str(gl.message.sender_address),
            "builder": builder,
            "description": description[:800],
            "milestones": ms,
            "pool_wei": value,
            "released_wei": 0,
        }
        self.grants[key] = json.dumps(rec)
        self.grant_count += u256(1)
        return key

    # ------------------------------------------------------------- evidence
    @gl.public.write
    def submit_evidence(self, grant_id: str, milestone_idx: int, evidence: str) -> dict:
        """Only the builder may attach evidence, and only to a pending milestone."""
        grant_id = str(grant_id)
        if grant_id not in self.grants:
            raise Exception("unknown grant")
        g = json.loads(self.grants[grant_id])
        if str(gl.message.sender_address) != g["builder"]:
            raise Exception("only the builder may submit evidence")
        idx = int(milestone_idx)
        if idx < 0 or idx >= len(g["milestones"]):
            raise Exception("milestone index out of range")
        m = g["milestones"][idx]
        if m["state"] != "pending":
            raise Exception("milestone is not pending")
        evidence = str(evidence).strip()
        if not evidence:
            raise Exception("evidence required")
        m["evidence"] = evidence[:2000]
        g["milestones"][idx] = m
        self.grants[grant_id] = json.dumps(g)
        return {"grant": grant_id, "milestone": idx, "state": m["state"]}

    # --------------------------------------------------------------- verify
    @gl.public.write
    def verify_milestone(self, grant_id: str, milestone_idx: int) -> dict:
        """Consensus decides whether the evidence genuinely satisfies the milestone."""
        grant_id = str(grant_id)
        if grant_id not in self.grants:
            raise Exception("unknown grant")
        g = json.loads(self.grants[grant_id])
        idx = int(milestone_idx)
        if idx < 0 or idx >= len(g["milestones"]):
            raise Exception("milestone index out of range")
        m = g["milestones"][idx]
        if m["state"] != "pending":
            raise Exception("milestone already released")
        if not str(m.get("evidence", "")).strip():
            raise Exception("no evidence submitted for this milestone")

        review = self._review(g["description"], m["title"], m["evidence"])
        result = {
            "grant": grant_id,
            "milestone": idx,
            "met": review["met"],
            "reason": review["reason"],
            "state": m["state"],
        }
        if review["met"]:
            m["state"] = "released"
            g["milestones"][idx] = m
            tranche = int(m["tranche_wei"])
            g["released_wei"] = int(g["released_wei"]) + tranche
            self.released_count += u256(1)
            self.released_total_wei += u256(tranche)
            result["state"] = "released"
        self.grants[grant_id] = json.dumps(g)
        return result

    def _review(self, description: str, title: str, evidence: str) -> dict:
        def do_verify() -> str:
            prompt = f"""You are an impartial grant reviewer. Decide whether the submitted evidence GENUINELY satisfies the milestone.

GRANT CONTEXT: {description}

MILESTONE: {title}

SUBMITTED EVIDENCE:
{evidence}

Be strict: answer met=true ONLY if the evidence concretely demonstrates the milestone is actually complete.
Reply ONLY JSON: {{"met": <true|false>, "reason": "<short justification>"}}"""
            raw = gl.nondet.exec_prompt(prompt, response_format="json")
            if not isinstance(raw, dict):
                try:
                    raw = json.loads(str(raw))
                except Exception:
                    raw = {}
            return json.dumps(normalize_review(raw))

        result = gl.eq_principle.prompt_comparative(
            do_verify,
            principle="The boolean 'met' must be identical across validators; reasoning wording may differ.",
        )
        data = json.loads(result) if isinstance(result, str) else result
        if not validate_review(data):
            data = normalize_review(data if isinstance(data, dict) else {})
        return data

    # ---------------------------------------------------------------- views
    @gl.public.view
    def get_grant(self, grant_id: str) -> dict:
        grant_id = str(grant_id)
        if grant_id not in self.grants:
            return {"exists": False}
        g = json.loads(self.grants[grant_id])
        g["exists"] = True
        return g

    @gl.public.view
    def stats(self) -> dict:
        return {
            "total_grants": int(self.grant_count),
            "milestones_released": int(self.released_count),
            "released_wei": str(int(self.released_total_wei)),
        }
