# Mithril Dark Factory — Architecture, Operations & Reuse Guide

This document explains how **Mithril Dark Factory** is assembled, why each design choice was made, what it cost in measured wall-clock time and model spend across all four Exposure stages, how the factory caught and recovered from real defects without human intervention, and how another team can point the exact same `mandates/` at a completely different engineering problem.

---

## 1. Factory Architecture & Seat Roster

The factory separates **specification decomposition**, **service implementation**, **quantitative optimization**, and **adversarial black-box verification** into four distinct seats running across **two different agent harnesses and two different model providers**:

```mermaid
flowchart LR
    H["Human (Single Dispatch)"] -->|"1 message / stage"| A["Lead Architect<br/>@lead-architect<br/>Codex · gpt-6.2-sol"]
    A -->|"Clause Ledger (C01..Cnn)<br/>+ full spec in chat"| B["Core Builder<br/>@core-builder<br/>Codex · gpt-6.2-sol"]
    A -->|"Parallel baseline setup<br/>+ simulator profiles"| O["Systems Optimizer<br/>@systems-optimizer<br/>Codex · gpt-6.2-sol"]
    A -->|"Clause Ledger +<br/>serialized Docker slot"| Q["QA Verifier<br/>@qa-verifier<br/>OpenCode · Mistral DeepSeek v4.1 Flash"]
    B -->|"Committed SHA<br/>(un-squashed)"| O
    O -->|"Optimized SHA<br/>+ capped-Docker metrics"| Q
    Q -->|"Formal REJECT<br/>(repro + clause ID)"| B
    Q -->|"Independent PASS<br/>(exact SHA + tree hashes)"| A
```

| Seat | Band Handle | Mandate | Harness | Model / Provider | Git Commit Attribution | Core Responsibility |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Lead Architect** | `@lead-architect` | [`mandates/lead-architect.md`](mandates/lead-architect.md) | Codex | `gpt-6.2-sol` (`high`) | `Lead Architect <architect@factory.local>` | Spec decomposition into numbered Clause Ledger (`C01..Cnn`), baseline stage-folder copy, serial Docker lane ownership, tree-hash freeze enforcement, final sign-off. Never writes production service code. |
| **Core Builder** | `@core-builder` | [`mandates/core-builder.md`](mandates/core-builder.md) | Codex | `gpt-6.2-sol` (`high`) | `Core Builder <builder@factory.local>` | Implements service, durable crash-safe persistence, `Dockerfile`, `RUN.md`, conditional browser dashboard, and clause-mapped unit tests. |
| **Systems Optimizer** | `@systems-optimizer` | [`mandates/systems-optimizer.md`](mandates/systems-optimizer.md) | Codex | `gpt-6.2-sol` (`high`) | `Systems Optimizer <optimizer@factory.local>` | Builds external reference baseline, runs capped-Docker multi-profile unseen benchmarks, iteratively refines planning algorithms with monotonic soft wall-clock cutoffs. |
| **QA Verifier** | `@qa-verifier` | [`mandates/qa-verifier.md`](mandates/qa-verifier.md) | OpenCode | `mistral/deepseek-v4-1-flash-1017` (`high`) | *(Read-only on repo)* | Authors independent 1-to-1 black-box Clause Ledger suite outside the repo, executes official `--mode isolated` harness, real `SIGKILL` (`exit 137`) durability tests, Playwright UI audits, and overshoot probes. |

---

## 2. Design Choices & Tradeoffs

### 1. Cross-Model, Cross-Harness Adversarial QA
Using **Codex (`gpt-6.2-sol`)** for architecture, implementation, and optimization while isolating **QA Verifier** on **OpenCode (`mistral/deepseek-v4-1-flash-1017` via Mistral API)** solved two structural problems simultaneously:
- **Eliminates shared blind spots:** An independent model family reading the raw specification from scratch writes adversarial black-box tests that catch contract subtleties the builder's own unit tests normalize away (see the Stage 2 `B1` CSS `text-transform` rejection below).
- **Provider quota decoupling:** QA execution consumes **0% of the Codex rate-limit budget**, keeping verification fast and completely immune to primary-provider quota pressure at only **`$0.60/stage` average**.

### 2. Clause Ledger (`C01..Cnn`) as the Shared Contract Spine
Instead of letting seats pass vague prose summaries, `@lead-architect` decomposes every stage specification line by line into a numbered **Clause Ledger (`C01..Cnn`)** posted directly in room chat:
- `@core-builder` maps unit tests directly to clause IDs.
- `@qa-verifier` builds an independent external black-box suite mapped 1-to-1 to `C01..Cnn` (scaling from `272` assertions in Stage 1 to `529` in Stage 4), explicitly checking precedence order, strict JSON primitive typing (e.g., rejecting booleans masquerading as integers), missing-vs-null semantics, and upgrade migration floors.
- Rejections cite exact clause IDs and minimal reproduction logs, turning fix cycles into surgical single-commit patches.

### 3. Serialized Docker Lane & Immutable Prior Stages
On a local host running capped `2 vCPU / 3 GiB` containers, concurrent Docker runs from QA and Optimizer would invalidate latency measurements and risk OOM contention. `@lead-architect` acts as the single mutex owner of the Docker slot:
- Only one container verification or benchmark runs at a time, and every seat verifies zero lingering containers before releasing the slot.
- Prior stage folders (`stage-1/`, `stage-2/`, `stage-3/`) are verified by exact `git rev-parse HEAD:stage-N` tree hashes on every handoff (`601b5c56`, `9e11518e`, `795ef809`, `696d5bf6`). No frozen stage was ever modified after sign-off.

### 4. Zero-Dependency Stdlib Service & Bounded Latency Architecture
`@lead-architect` and `@core-builder` kept all four stages on pure **Python 3.13 stdlib** (`10`-line `Dockerfile`, zero pip installs, zero outbound network):
- **Startup & Footprint:** Containers pass `/health` in `~0.39 s` and peak at `70–281 MiB` RSS under full stress.
- **Concurrency & Crash Safety:** Every HTTP socket sets `TCP_NODELAY` with `request_queue_size = 1024`; committed mutations and idempotency records flush durably to `/data` so abrupt `docker kill -s KILL` (`exit 137`) produces zero data loss.
- **Zero-Timeout Planner Discipline:** `@systems-optimizer` enforces monotonic soft wall-clock cutoffs inside combinatorial search loops and obeys a **profile-gated compiled accelerator rule** — optimize algorithms and data structures in Python first, and add C/Go only if container profiling proves Python breaches `400 ms`. Because bounded search and dependency-proof reuse held worst-case capped-Docker plan latency to **`57.5–189.2 ms`** across `1.15M+` requests, the factory avoided unnecessary multi-language build complexity.

### 5. Bounded Visual Self-Audit for UI Stages
When a specification includes a browser UI, `@core-builder`'s mandate encodes both design craft (dual editorial theme, `tabular-nums`, inline SVG data-viz standards, zero external loads) and a **strict max-2-pass visual self-audit** (capture desktop `1440×900` + mobile `390×844`, fix real overflow/contrast defects once, stop). This produced a cohesive operational dashboard without falling into repetitive pixel-tweaking loops.

---

## 3. Turnkey Setup (Reproducible from Scratch)

Prerequisites: [Band CLI](https://band.ai) logged in, Codex CLI authenticated, OpenCode configured with Mistral API access, and Docker running.

```bash
# 1. Create an isolated workspace and clone this repository
mkdir -p ~/factory-workspace && cd ~/factory-workspace
git clone https://github.com/KaushalrajPuwar/mithril-dark-factory.git

# 2. Configure the four role-named Band seats pointing at the generic mandates
band seat create "Lead Architect" \
  --cwd ~/factory-workspace \
  --harness codex --model gpt-6.2-sol --effort high \
  --instructions-file ~/factory-workspace/mithril-dark-factory/mandates/lead-architect.md

band seat create "Core Builder" \
  --cwd ~/factory-workspace \
  --harness codex --model gpt-6.2-sol --effort high \
  --instructions-file ~/factory-workspace/mithril-dark-factory/mandates/core-builder.md

band seat create "Systems Optimizer" \
  --cwd ~/factory-workspace \
  --harness codex --model gpt-6.2-sol --effort high \
  --instructions-file ~/factory-workspace/mithril-dark-factory/mandates/systems-optimizer.md

band seat create "QA Verifier" \
  --cwd ~/factory-workspace \
  --harness opencode --model mistral/deepseek-v4-1-flash-1017 \
  --instructions-file ~/factory-workspace/mithril-dark-factory/mandates/qa-verifier.md

# 3. Create one room per stage, add all four seats, and post one dispatch brief to @lead-architect
ROOM_ID=$(band room create "Stage 1" --seats lead-architect,core-builder,systems-optimizer,qa-verifier)
band room send "$ROOM_ID" --mention <lead-architect-uuid> \
  "Deliver Stage 1 inside ~/factory-workspace/mithril-dark-factory/stage-1 using spec <path> and scratch dir ~/factory-workspace/checks/stage-1. Do not ask for human input after dispatch."
```

After all stages complete, download each room unchanged from Band Console (`⋮ → Download → Download full session`) as `room-1.json`..`room-4.json` and generate `usage.json` from the isolated workspace:

```bash
python -m harness usage ~/factory-workspace --out ~/factory-workspace/mithril-dark-factory/usage.json
python -m harness check ~/factory-workspace/mithril-dark-factory --track exposure
python -m harness run --track exposure --repo ~/factory-workspace/mithril-dark-factory --all --mode isolated
```

---

## 4. Measured Time & Model Spend

Every figure below is measured directly from [`usage.json`](usage.json) (12 Codex `.jsonl` rollouts in the isolated workspace, priced at `$2/M` uncached input, `$0.10/M` cached read, `$10/M` output), OpenCode's local SQLite telemetry (`session_v2`, 6 Mistral API sessions), and timestamps from [`room-1.json`](room-1.json)–[`room-4.json`](room-4.json).

### Spend by Seat (All 4 Stages Combined)

| Seat | Harness & Model | Sessions | Uncached Input | Cached Read | Output | API-Equiv. Spend | Share |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| **Lead Architect** | Codex · `gpt-6.2-sol` (`high`) | 4 | 568,170 | 29,128,510 | 81,844 | `$4.87` | 16.1% |
| **Core Builder** | Codex · `gpt-6.2-sol` (`high`) | 4 | 725,891 | 34,794,352 | 161,290 | `$6.54` | 21.6% |
| **Systems Optimizer** | Codex · `gpt-6.2-sol` (`high`) | 4 | 944,781 | 115,621,856 | 297,366 | `$16.43` | 54.3% |
| **QA Verifier** | OpenCode · `mistral/deepseek-v4-1-flash-1017` (`high`) | 6 | 1,050,140 | 178,943,616 | 693,765 | `$2.40` | 7.9% |
| **Total** | **2 harnesses · 2 providers** | **18** | **3,288,982** | **358,488,334** | **1,234,265** | **`$30.24`** | **100%** |

### Time & Spend by Stage

| Stage | Room Log | Active Chat Span | Full Event Span | Human Msgs | Agent Text Turns | Tool Calls | Codex Spend (`usage.json`) | OpenCode QA Spend | Total Stage Spend | Frozen Commit |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| **Stage 1** | [`room-1.json`](room-1.json) | `41.2 min` | `41.3 min` | 1 | 34 | 566 | `$4.77` | `$0.42` | **`$5.19`** | `422447f` |
| **Stage 2** | [`room-2.json`](room-2.json) | `73.9 min` | `74.0 min` | 1 | 43 | 764 | `$7.72` | `$0.71` | **`$8.43`** | `787b56b` |
| **Stage 3** | [`room-3.json`](room-3.json) | `64.4 min` | `66.0 min` | 1 | 64 | 707 | `$7.78` | `$0.60` | **`$8.38`** | `70a36e3` |
| **Stage 4** | [`room-4.json`](room-4.json) | `49.2 min` | `84.6 min` | 1 | 27 | 762 | `$7.58` | `$0.67` | **`$8.25`** | `ba114fb` |
| **Total** | **4 rooms** | **`228.6 min`** (`3h 49m`) | **`265.9 min`** (`4h 26m`) | **4** | **168** | **2,799** | **`$27.84`** | **`$2.40`** | **`$30.24`** | **`4/4` PASS** |

### Cost Control & Provider Quota Resilience (Operational Finding)
Measuring per-seat spend revealed that **Systems Optimizer accounts for 54.3% of total cost** (`$16.43`), driven primarily by cached-context accumulation during long multi-iteration tuning loops and Docker polling (`32.3M` cached reads in Stage 3 across 12 local design iterations). By Stage 4, capping local optimization refinement to `≤3` disciplined iterations cut Optimizer output tokens by 24% (`94.3K → 71.7K`) while still delivering `+4.7%` gains on `interrupted/largest`. Equally important, isolating `QA Verifier` on OpenCode/Mistral (`$2.40` total across all 4 stages) ensured independent certification remained completely decoupled from primary-provider window limits: even when three concurrent Codex seats reached the subscription's empirical ~50M cached-token 5-hour threshold right at the final sign-off tail of Stages 2–4, every stage's frozen commit, capped-Docker gate, and independent `QA Verifier` `PASS` verdict had already landed cleanly without interrupting verification or delivery.

---

## 5. Real Defects Caught & Autonomous Recoveries

Every stage produced real, documented catches recorded directly in `room-1..4.json` and the un-squashed Git commit history:

| Stage | Catch & Seat | Evidence / Commit Transition | Autonomous Recovery |
| :--- | :--- | :--- | :--- |
| **Stage 1** | **4/4 `dense` stress timeouts** caught by `Systems Optimizer` | `e82701b` → `3256956` → `422447f` ([`room-1.json`](room-1.json)) | Replaced linear scans with interval-indexed advisory lookups and projected-loss maintenance-window prioritization; `dense` (`600` advisories × `3,000` releases) flipped from `4/4` timeouts to **`100.00%` loss reduction in `18–19 ms`**. |
| **Stage 1** | **Dirty working tree during QA** caught by `QA Verifier` | `9f0f010` → `422447f` ([`room-1.json`](room-1.json)) | Refused to certify an unpinned checkout; switched all QA runs permanently to detached `git worktree` checkouts pinned to exact commit SHAs. |
| **Stage 2** | **Formal `REJECT` (`B1`): CSS `text-transform: capitalize` broke DOM text contract** caught by cross-model `QA Verifier` | `94e5339` (`REJECT`) → `787b56b` (`PASS`) ([`room-2.json`](room-2.json)) | `dashboard.css:270` uppercased badge `inner_text()` from `'open'` to `'Open'`, failing `stage_2/test_sample.py` (`11/12`). `QA Verifier` posted a formal `REJECT` citing file & line; `Core Builder` shipped an exact 1-line deletion (`787b56b`); `QA Verifier` re-verified from zero to `12/12` + `838/838` Playwright `PASS`. |
| **Stage 2** | **Abrupt-kill test flag bug** self-caught by `QA Verifier` | [`room-2.json`](room-2.json) | Caught its own `docker kill -9` syntax error, upgraded to genuine `docker kill -s KILL` (`exit 137`), and certified durable journal recovery on both frozen Stage 1 (`422447f`) and Stage 2 (`787b56b`). |
| **Stage 3** | **Migration history-floor edge case (`C31`)** caught by `Core Builder` & `Lead Architect` | `79fb78f` → `960aff6` ([`room-3.json`](room-3.json)) | Preserved format-specific `as_of` history floors when upgrading Stage 1 vs. Stage 2 exports into Stage 3, verified with dedicated `SIGKILL` floor durability tests. |
| **Stage 3** | **Rare `707–880 ms` latency spikes + superseded QA verdict** caught by `Systems Optimizer` & `Lead Architect` | `a5cfee8` → `70a36e3` ([`room-3.json`](room-3.json)) | `Systems Optimizer` spotted tail spikes on `standard-largest` before freeze; `Lead Architect` withdrew QA's in-flight `PASS` on `a5cfee8`; Optimizer bounded constraint search and reused dependency proofs (`70a36e3`, cutting max capped-Docker plan latency to **`189.20 ms`**); QA re-certified `70a36e3` from zero. |
| **Stage 4** | **Live Docker lane collision prevented** by `Systems Optimizer` preflight | `ba114fb` ([`room-4.json`](room-4.json)) | Optimizer preflight detected QA's exiting gate container (`qa-stage4-88223`), aborted its own container launch to protect single-container host isolation, and waited for `@qa-verifier` + `@lead-architect` cleanup confirmation before running its 42-case capped-Docker matrix (`648,881` reqs, `0` failures). |

---

## 6. Pointing This Factory at Another Problem

All four files under [`mandates/`](mandates/) are strictly **problem-agnostic** (verified offline by `harness check` Gate 4 with zero Exposure-specific terms). Nothing in the factory assumes vulnerability remediation, packages, or advisories.

To run **Mithril Dark Factory** on a completely different track or multi-stage software engineering problem:

1. **Keep `mandates/` unchanged** — install the same four seats (`Lead Architect`, `Core Builder`, `Systems Optimizer`, `QA Verifier`) pointing at [`mandates/lead-architect.md`](mandates/lead-architect.md), [`mandates/core-builder.md`](mandates/core-builder.md), [`mandates/systems-optimizer.md`](mandates/systems-optimizer.md), and [`mandates/qa-verifier.md`](mandates/qa-verifier.md).
2. **Swap only the room dispatch prompt** — supply the new problem's Stage 1 specification path, target repository folder, and verification command.
3. **Automatic capability adaptation built into the mandates:**
   - If the new problem has **no browser UI**, `@core-builder`'s UI section stays dormant (*"Applies ONLY when a stage specifies a browser UI"*) and `@qa-verifier` skips Playwright automatically.
   - If the new problem has **no simulator or optimization objective**, `@systems-optimizer` explicitly reports optimization N/A and hands back to `@lead-architect` without stalling.
   - If the new problem requires **heavy CPU kernels**, `@systems-optimizer`'s profile-gated compiled-accelerator rule activates automatically whenever container profiling breaches `400 ms`.
