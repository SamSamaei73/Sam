# Self-improvement, Engineering Lessons and the Capability Catalog

Kept separate from personal Memory: engineering knowledge about Sam is not knowledge about the owner.

## Capability Catalog (`sam.desktop.capabilities`)

Probed live from the running configuration. States are AVAILABLE, PARTIAL, NEEDS_CONFIGURATION or UNAVAILABLE, and each entry says how to enable it. An UNAVAILABLE capability is an improvement candidate, not a generic refusal.

## SelfImprovementEngine (`sam.improvement.engine`)

```
OBSERVE → PROPOSAL → INVESTIGATE → IMPLEMENT (development branch) → TEST
→ SECURITY REGRESSION → BUILD → VERIFY → CHECKPOINT
```

The engine **records and gates**; it executes nothing.

* **No skipping:** steps run in order.
* **IMPLEMENT:** never on main/master/release, and the changed paths must be declared.
* **TEST and SECURITY REGRESSION:** must report 0 failures.
* **BUILD:** must exit 0.
* **CHECKPOINT:** needs a verified result and a commit.
* **Security-critical paths:** a change touching any of these stops at `needs_security_review` until the owner approves or rejects it:
  * PermissionEngine
  * secret and credential boundaries
  * memory secret policy
  * audit
  * voice identity
  * CDI registry and app access
  * Tauri capabilities and bridge
  * the engine itself

  Outcomes never change security policy.

**Signals** open a proposal after repetition:

| Signal | Occurrences before a proposal |
|---|---|
| owner request, owner correction | 1 |
| integration failure | 2 |
| tool failure, manual workaround, slow workflow, low confidence | 3 |

**"Sam, improve …"** opens a proposal (trusted code, no model call) and names related lessons. Ordinary tasks ("improve this paragraph") go to the model as usual.

**The trusted development side** uses `python -m sam.system.cli`:

* `improvement-list`
* `improvement-advance <id> --evidence '{…}'`
* `improvement-review <id> approve|reject`
* `lesson-add …`

No UI route or model can advance a step.

## Engineering Lessons

A separate table (`engineering_lessons`) holding issue, root cause, fix, benchmark, rejected alternatives and regression tests. It is seeded with real lessons from Sam's development, and `related_lessons()` finds them again so the same problem isn't solved twice.
