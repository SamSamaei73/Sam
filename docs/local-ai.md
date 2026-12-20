# Local AI (on-device models)

Sam can run conversation, Persian, knowledge answers and app-command
proposals entirely on this Mac, through a pinned, signature-checked Ollama
runtime bound to `127.0.0.1:11434`.

## Runtime

| Item | Value |
|---|---|
| Runtime | Ollama 0.40.25 (`ollama-darwin.tgz`, pinned URL) |
| Integrity | SHA-256 `156f2331…d988`, 400 MB cap, safe extraction (`filter="data"`), `codesign --verify --strict` plus Team ID `3MU9H2V9Y9` |
| Location | `~/Library/Application Support/Sam/models/ollama/{bin,models}` |
| Network | Server env `OLLAMA_HOST=127.0.0.1:11434`, `OLLAMA_NO_CLOUD=1`. The client uses `trust_env=False` and no redirects. Model tags containing "cloud" are rejected. |
| Models | Catalog only (`sam/models/local_catalog.py`). No arbitrary URLs or checkpoints, no `trust_remote_code`. |

Settings → **Local AI**: install or start the runtime, then install, set
the default for, or remove each model, then **Test**, which returns a fixed
"LOCAL OK" and reports zero cloud calls.

## Routing modes (`model.routing_mode`)

| Mode | Behavior |
|---|---|
| Auto | Best available provider. Local is used only when cloud is unavailable (an outage, not a refusal). |
| Cloud best | Cloud providers only. |
| Local private | Local only. Zero cloud calls, and the Home screen shows **ON DEVICE**. |
| Offline only | Local only, and the runtime is started on selection. |

A provider refusal is **never** rerouted to the local model
(`REFUSAL_NO_FAILOVER`). The local model is not a security boundary: the
PermissionEngine, confirmations, credential protection, Career SEND/SUBMIT,
DELETE and HIGH/CRITICAL rules apply unchanged. SECRET content stays blocked.

## Models and roles

Benchmark: `bench2.py` (scratchpad), 23 Sam-specific checks. Apple M6, 24 GB,
Ollama 0.40.25, everything on Metal (100% GPU offload), temperature 0,
thinking off for Qwen (as in Sam). Only final answers are scored.

| Category | Checks |
|---|---|
| A English | conversation, one-sentence summary, strict 3-bullet instruction |
| B Persian | conversation (no English leakage), one-word instruction, Persian + English tech terms |
| C App intent | "Open Finder.", "the app I use to read PDF documents", "the application for browsing websites", "پروژه Sam رو در VS Code باز کن", "فایندر رو باز کن", Downloads, example.com |
| D Tool structure | no tool for arithmetic; a not-allowed app (Mail) is not proposed |
| E Knowledge/RAG | English answer with [1] citation; "don't know" for an absent fact; 2 Persian answers with citations |
| F Reasoning | meeting end time, discount total, weekday, widgets |

| Model | Quant | Disk | RAM | Cold / warm | First token | Tok/s | A | B | C | D | E | F | Total |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| qwen3.5:2b | mxfp8 | 3.1 GB | 3.2 GB | 1.8 s / 0.19 s | 0.06 s | 46 | 3/3 | 2/3 | 5/7 | 2/2 | 3/4 | 1/4 | 16/23 |
| qwen3.5:4b | nvfp4 | 4.0 GB | 4.1 GB | 2.4 s / 0.31 s | 0.11 s | 29 | 3/3 | 2/3 | **7/7** | 1/2 | 3/4 | 1/4 | 17/23 |
| qwen3.5:9b | — | 7.6 GB | 7.8 GB | 4.0 s / 0.34 s | 0.28 s | 30 | 3/3 | 2/3 | 6/7* | **2/2** | 3/4 | **3/4** | **19/23** |
| llama3.1:8b | Q4_K_M | 4.9 GB | 5.9 GB | 2.4 s / 0.34 s | 0.15 s | 26 | 3/3 | **3/3** | 7/7 | 0/2 | 3/4 | 1/4 | 17/23 |
| llama3.2:3b | Q4_K_M | 2.0 GB | 3.1 GB | 1.2 s / 0.16 s | 0.06 s | 58 | 3/3 | 1/3 | 5/7 | 0/2 | 2/4 | 2/4 | 13/23 |

\* qwen3.5:9b answered the Persian VS Code command with two calls (open the
app plus the Sam project place). Sam now combines exactly that pair into one
proposal.

Tool structure across all runs: 0 invented tools. Malformed or out-of-enum
arguments: qwen 4b 1 (proposed "Mail"), llama 3.1 1, llama 3.2 1. Wrong but
allowed app picks: qwen 2b 2 (Safari for PDFs, a google.com URL for "browser"),
llama 3.2 2. Every model translated "Tuesday" as دوشنبه (Monday) in the
Persian RAG answer, which is a shared weakness, so local Persian RAG answers
about weekdays need care.

**Roles** (`ROLE_DEFAULTS`, chosen from these numbers):

| Role | Model | Why |
|---|---|---|
| LOCAL FAST | qwen3.5:2b | Quickest model with usable Persian (0.06 s first token, 46 tok/s, 3.2 GB). Conversation only. |
| LOCAL BALANCED | qwen3.5:4b | The only small model that picked the right app 7/7 times; good Persian; 4.1 GB. |
| LOCAL DEEP | qwen3.5:9b | Best overall (19/23) and reasoning (3/4) at the *same* 30 tok/s as the 4B; 7.8 GB fits easily in 24 GB. |
| App proposals | qwen3.5:4b, else 9b (`TOOL_RELIABLE`) | Proposals execute after validation, so they never use the FAST model. |

llama3.2:3b is fast but its Persian is broken (mixed scripts) and it misuses
tools. llama3.1:8b has good Persian but no tool restraint (it refuses
arithmetic when tools are offered) and weak reasoning. Both stay
**selectable** in Settings → Local AI, and neither is a default.

## App commands

When a command can't be resolved deterministically, a tool-reliable local model
gets one `/api/chat` call with three tools (`open_application`,
`open_place`, `open_url`). Their enums are limited to the owner's allowed apps
and places. The answer is a proposal only: Sam validates it, the
PermissionEngine decides, and only then does `/usr/bin/open` run. See
[app-control.md](app-control.md).
