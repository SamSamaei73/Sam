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

## Sam's own improvement loop (development builds)

A dev shell built with `build-release.sh --dev-self-improvement` knows its
checkout (`SELF_IMPROVEMENT_REPO`, compiled in; never read at runtime). The
owner types "Sam, improve …" and Sam itself, through the controlled Coding
Agent only (`sam.improvement.worker`):

1. **Inspects**: a read-only, literal repository search (`SearchText`: text
   files under `src/sam`, no secrets files, secret-looking lines skipped).
2. **Researches** (when the request is about web/research topics): the same
   bounded web research as chat, as untrusted background.
3. **Proposes**: the configured model suggests ONE edit as JSON
   (`path, find, replace, rationale`). Model output is untrusted.
4. **Validates** in trusted code: `src/sam/**.py` or `docs/**.md` only; never
   the engine's PROTECTED paths or anything permissions/security/keychain/
   credentials/auth/identity/audit/policy/sanitization/coding/improvement/
   research-web; exact unique match; ≤20 lines, ≤1500 chars; Python must
   parse (`ast.parse`, never executed); no secret-looking text.
5. **Edits**: `ModifyFile` with the original hash.
6. **Verifies**: `git diff --check`, then lint, typecheck and the full test
   suite from the fixed command registry. Each is CODE EXECUTE (HIGH): the
   owner approves each one. The suite runs in the background; "Sam, continue
   the improvement" reports the result.
7. **Checkpoints**: `CheckpointCommit`, a local commit of exactly that file
   with `--no-verify --only`, on a development branch (never main/master/
   release/detached), always confirmed. No push, amend, reset or delete.
8. **Learns**: the proposal advances through every engine stage, and an
   engineering lesson records problem, cause, fix, benchmark, tests and
   rejected alternatives.

A failing check, a declined approval or an internal error puts the file back
exactly as it was and closes the proposal as rejected. One run at a time.
Web, document or tool content can never start a run. Security-critical
changes are refused here and stay a human change with review.

Grants (dev builds only, created in `bootstrap_grants`): CODE READ
`sam/src`, `sam/docs`, `sam:repository`, `sam:diff-check`; CODE WRITE
`sam/src/sam`, `sam/docs`; CODE EXECUTE `sam:lint|typecheck|tests`
(always confirmed); GIT CREATE `sam:checkpoint` (always confirmed).
