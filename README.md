# GrantGate

> Milestone-based grant escrow where validators verify each milestone's evidence is genuinely met before releasing that tranche.

![GenLayer](https://img.shields.io/badge/GenLayer-Bradbury-6E56CF)
![chainId](https://img.shields.io/badge/chainId-4221-blue)
![contract](https://img.shields.io/badge/contract-Python%20GenVM-green)
![tests](https://img.shields.io/badge/tests-8%2F8%20passing-brightgreen)
![license](https://img.shields.io/badge/license-MIT-black)

GrantGate is an on-chain escrow for milestone-based grants. A sponsor locks the full grant
amount when funding, and the contract splits it into one tranche per milestone (the final
tranche absorbs any rounding remainder). The builder submits evidence for a milestone, and a
GenLayer validator quorum reads that evidence and independently decides whether the work is
**genuinely complete**. A tranche is released only when the validators agree on the decision.

## Why GenLayer is essential

"Did the builder actually deliver this milestone?" is a judgement call, not a computation.
The evidence is free-form — a pull request, a deployed URL, a written report, a screenshot
description — and deciding whether it *genuinely* satisfies the milestone requires reading and
reasoning about natural language. A deterministic EVM contract can only check things a builder
can trivially fake: a keyword, a hash, the mere presence of a string. It cannot tell a real
deliverable from a plausible-looking lie.

GrantGate pushes that judgement to GenLayer's validators. Each validator independently runs an
LLM review of the milestone and its evidence via `gl.nondet.exec_prompt`, and the release is
accepted only when the network reaches **consensus on the decisive boolean** through
`gl.eq_principle.prompt_comparative`. The nondeterministic reasoning happens off the critical
path; the money only moves when validators agree. This is impossible on a deterministic chain,
which has no access to LLM/web judgement and no notion of comparative validator agreement.

## Workflow

| Method | What happens |
| --- | --- |
| `fund_grant(builder, description, milestones)` *(payable)* | Requires `value > 0` and ≥1 milestone. Locks the attached value, splits it into equal tranches (last absorbs the remainder), stores the grant as `pending`, returns the grant id. |
| `submit_evidence(grant_id, milestone_idx, evidence)` | Builder-only. Attaches evidence to a **pending** milestone. |
| `verify_milestone(grant_id, milestone_idx)` | Requires evidence. Runs validator consensus over the evidence; if `met` is agreed `true`, marks the milestone `released` and adds its tranche to `released_wei`. |
| `get_grant(grant_id)` | Full grant record (milestones, tranches, states); `{"exists": false}` if unknown. |
| `stats()` | `total_grants`, `milestones_released`, and `released_wei` (as a string). |

## Correctness check

The decisive field is the boolean **`met`**. Inside `verify_milestone`, a local `do_verify()`
builds the review prompt, calls `gl.nondet.exec_prompt(..., response_format="json")`, and
returns `json.dumps(normalize_review(raw))`. That function is wrapped in:

```python
gl.eq_principle.prompt_comparative(
    do_verify,
    principle="The boolean 'met' must be identical across validators; reasoning wording may differ.",
)
```

Consensus is enforced on the **verdict itself**, not on the shape of the JSON: validators may
phrase their `reason` differently and still agree, but a validator that returns a *different
`met`* — e.g. approving evidence the others reject — breaks equivalence, so a WRONG release
decision cannot pass. Determinism is guaranteed by two module-level helpers: `normalize_review`
coerces any raw reply into a strict `{met: bool, reason: str}` and **never raises**
(`normalize_review({}) -> {"met": False, "reason": "no reasoning"}`, a conservative default that
never releases funds by accident), while `validate_review` enforces the `met`-is-bool /
non-empty-reason invariant.

## Architecture

Contract-only — **no frontend**. The repository contains only:

```
contracts/grant_gate.py   # the GrantGate intelligent contract
tests/conftest.py         # in-process GenVM shim (mocks gl.* for offline tests)
tests/test_contract.py    # unit + full-flow integration tests
```

State is a `TreeMap[str, str]` of JSON-encoded grants plus `u256` counters
(`grant_count`, `released_count`, `released_total_wei`). Identity comes from
`str(gl.message.sender_address)` and the locked amount from `gl.message.value`.

## Tests

```
/tmp/glvenv/bin/python -m pytest tests -q
```

The suite covers `normalize_review`/`validate_review` on good and adversarial inputs
(non-dict, missing `met`, junk values) and a full `fund → submit_evidence → verify_milestone`
flow that asserts the tranche split, the identity guards (sponsor vs builder), and the state
machine (under the offline shim the consensus returns the conservative default, so the
milestone stays `pending` and no funds are released). Currently **8/8 passing**.

## Deploy

```
genlayer deploy --contract contracts/grant_gate.py
```

After deployment, set `CONTRACT_ADDRESS` in your `.env` (copy from `.env.example`). Until then
the address is the placeholder `0x81d90eF91C9ad76B635e2Bac4D7004B04d6D48D3`:

```
CONTRACT_ADDRESS=0x81d90eF91C9ad76B635e2Bac4D7004B04d6D48D3
```

## License

MIT — see [LICENSE](LICENSE).
