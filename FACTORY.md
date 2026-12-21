# Mithril Dark Factory — Architecture, Operations & Reuse Guide

> **Team:** `ChickenPastry` — Kaushal (`@kaushal`, Leader) & Kunal Mittal (`@freakun`) · **Track:** Exposure (`4/4` Stages Frozen)

**Mithril Dark Factory** is a 4-seat autonomous software factory built on [Band](https://band.ai) across **two agent harnesses** (`Codex` + `OpenCode`) and **two model providers** (`gpt-6.2-sol` + `mistral/deepseek-v4-1-flash-1017`). Every stage is delivered from a single human dispatch with zero mid-run steering.

---

## 1. Architecture & Seat Roster

```mermaid
flowchart LR
    H["Human (1 Dispatch / Stage)"] --> A["Lead Architect<br/>@lead-architect<br/>Codex · gpt-6.2-sol"]
    A -->|"Clause Ledger C01..Cnn<br/>+ full spec"| B["Core Builder<br/>@core-builder<br/>Codex · gpt-6.2-sol"]
    A -->|"Parallel baseline<br/>+ simulator profiles"| O["Systems Optimizer<br/>@systems-optimizer<br/>Codex · gpt-6.2-sol"]
    A -->|"Clause Ledger +<br/>serial Docker slot"| Q["QA Verifier<br/>@qa-verifier<br/>OpenCode · DeepSeek v4.1 Flash"]
    B -->|"Un-squashed SHA"| O
    O -->|"Optimized SHA<br/>+ Docker metrics"| Q
    Q -->|"Formal REJECT<br/>(clause + repro)"| B
    Q -->|"Independent PASS<br/>(SHA + tree hashes)"| A
```

| Seat | Handle & Mandate | Harness & Model | Git Attribution | Owns |
| :--- | :--- | :--- | :--- | :--- |
| **Lead Architect** | `@lead-architect` · [`lead-architect.md`](mandates/lead-architect.md) | Codex · `gpt-6.2-sol` (`high`) | `Lead Architect <architect@factory.local>` | Line-by-line Clause Ledger (`C01..Cnn`), baseline stage copy, serial Docker lane mutex, tree-hash freeze enforcement, sign-off. *(Never writes service code.)* |
| **Core Builder** | `@core-builder` · [`core-builder.md`](mandates/core-builder.md) | Codex · `gpt-6.2-sol` (`high`) | `Core Builder <builder@factory.local>` | Service implementation, crash-safe journal, `Dockerfile`, `RUN.md`, conditional browser dashboard, clause-mapped unit tests. |
| **Systems Optimizer** | `@systems-optimizer` · [`systems-optimizer.md`](mandates/systems-optimizer.md) | Codex · `gpt-6.2-sol` (`high`) | `Systems Optimizer <optimizer@factory.local>` | External reference baseline, capped-Docker multi-profile benchmarks, iterative algorithmic tuning with soft wall-clock cutoffs. |
| **QA Verifier** | `@qa-verifier` · [`qa-verifier.md`](mandates/qa-verifier.md) | OpenCode · `mistral/deepseek-v4-1-flash-1017` (`high`) | *(Read-only on repo)* | Independent 1-to-1 black-box Clause Ledger suite outside repo, `--mode isolated` harness, real `SIGKILL` (`exit 137`) durability, Playwright UI audits, overshoot probes. |

---

## 2. Design Choices & Tradeoffs

| Choice | Why We Made It | Measured Payoff / Cost |
| :--- | :--- | :--- |
| **Cross-Model Adversarial QA** (`OpenCode · DeepSeek v4.1 Flash` verifies `Codex`) | Eliminates same-model blind spots and decouples QA from primary-provider rate limits. | Caught real contract defects builder tests missed (Stage 2 `B1` CSS `REJECT`); generated **56.2% of all factory output tokens** for only **`$2.40`** (`7.9%` of total spend). |
| **Clause Ledger (`C01..Cnn`) Spine** | Replaces loose prose handoffs with numbered 1-to-1 requirements shared across build and QA. | Scaled independent black-box coverage from `272` (S1) to `529` (S4) assertions; rejections cite exact clause IDs for single-commit surgical fixes. |
| **Serial Docker Lane + Tree-Hash Freeze** | Concurrent `2 vCPU / 3 GiB` containers distort latency and risk OOM; frozen stages must stay immutable. | `@lead-architect` grants one Docker slot at a time and checks `git rev-parse HEAD:stage-N` at every handoff — `0` lines altered in any frozen stage. |
| **Zero-Dep Stdlib + Profile-Gated Accelerator** | Avoids multi-language build bloat unless profiling proves Python hits the latency ceiling (`>400 ms`). | `10`-line `Dockerfile`, `~0.39 s` startup, `70–281 MiB` RAM, `TCP_NODELAY` + `request_queue_size=1024`, worst capped-Docker plan latency **`57.5–189.2 ms`** across `1.15M+` reqs. |
| **Bounded UI Self-Audit (Max 2 Passes)** | Delivers high-craft UI without trapping the builder in infinite Playwright pixel-tweaking loops. | Dual Light/Dark editorial dashboard, 2 reconciled SVG charts, **`838/838`** Playwright assertions, `0` external loads, completed cleanly in 1 build pass + 1 QA-driven fix. |

---

## 3. Measured Time & Model Spend

Measured directly from [`usage.json`](usage.json) (`12` Codex sessions at `$2/M` uncached input, `$0.10/M` cached read, `$10/M` output), OpenCode SQLite telemetry (`session_v2`, `6` Mistral API sessions), and [`room-1.json`](room-1.json)–[`room-4.json`](room-4.json) timestamps on an Apple Silicon macOS host (`2 vCPU / 3 GiB` Docker container caps).

### Work vs. Spend by Seat (All 4 Stages)

| Seat | Harness & Model | Sessions | Active Time | Uncached In | Cached Read | Output | Output % | API Spend | Spend % |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| **QA Verifier** | OpenCode · `mistral/deepseek-v4-1-flash-1017` | 6 | `173.7 min` | 1,050,140 | 178,943,616 | 693,765 | **56.2%** | `$2.40` | **7.9%** |
| **Systems Optimizer** | Codex · `gpt-6.2-sol` (`high`) | 4 | `269.4 min` | 944,781 | 115,621,856 | 297,366 | **24.1%** | `$16.43` | **54.3%** |
| **Core Builder** | Codex · `gpt-6.2-sol` (`high`) | 4 | `179.1 min` | 725,891 | 34,794,352 | 161,290 | **13.1%** | `$6.54` | **21.6%** |
| **Lead Architect** | Codex · `gpt-6.2-sol` (`high`) | 4 | `228.2 min` | 568,170 | 29,128,510 | 81,844 | **6.6%** | `$4.87` | **16.1%** |
| **Total** | **2 harnesses · 2 providers** | **18** | **`228.6m` chat / `265.9m` full** | **3,288,982** | **358,488,334** | **1,234,265** | **100%** | **`$30.24`** | **100%** |

### Time & Spend by Stage

| Stage | Room Log | Active Chat Span | Full Event Span | Human Msgs | Agent Turns | Tool Calls | Codex Spend | OpenCode QA | Total | Frozen SHA |
| :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | :--- |
| **Stage 1** | [`room-1.json`](room-1.json) | `41.2 min` | `41.3 min` | 1 | 34 | 566 | `$4.77` | `$0.42` (`23.3m`) | **`$5.19`** | `422447f` |
| **Stage 2** | [`room-2.json`](room-2.json) | `73.9 min` | `74.0 min` | 1 | 43 | 764 | `$7.72` | `$0.71` (`42.1m`) | **`$8.43`** | `787b56b` |
| **Stage 3** | [`room-3.json`](room-3.json) | `64.4 min` | `66.0 min` | 1 | 64 | 707 | `$7.78` | `$0.60` (`61.9m`) | **`$8.38`** | `70a36e3` |
| **Stage 4** | [`room-4.json`](room-4.json) | `49.2 min` | `84.6 min` | 1 | 27 | 762 | `$7.57` | `$0.67` (`46.3m`) | **`$8.24`** | `ba114fb` |
| **Total** | **4 rooms** | **`228.6 min`** | **`265.9 min`** | **4** | **168** | **2,799** | **`$27.84`** | **`$2.40`** | **`$30.24`** | **`4/4` PASS** |

> [!TIP]
> **Key Cost & Quota Takeaways**
> - **Balanced multi-seat workload:** `QA Verifier` produced **56.2% of all output tokens** (`693.8K`, 4 independent test suites + Playwright) while costing only **`$2.40`** on `DeepSeek v4.1 Flash` via Mistral API (~10× cheaper per token). `Core Builder` authored the service, journal, HTTP layer, dashboard (`833 LOC`), and unit tests; `Lead Architect` drove all 4 Clause Ledgers (`80` chat turns); `Systems Optimizer`'s higher dollar share (`$16.43`) reflects `$11.56` in cached-context reads while polling long 24–42 case Docker simulation matrices — not carrying other seats' work.
> - **Non-Codex QA accounting:** `harness usage` scans only Claude Code and Codex logs, so `QA Verifier` (`OpenCode` running `deepseek-v4-1-flash-1017` via Mistral API) is reported directly from OpenCode's `session_v2` database above (`6` sessions, `173.7 min`, `$2.40`).
> - **Provider quota resilience:** Running 3 concurrent Codex seats on a consumer subscription hits an empirical ~50M cached-token 5-hour threshold near the closing tail of long stages (Stages 2–4). Decoupling `QA Verifier` onto `DeepSeek v4.1 Flash` (Mistral API) and capping Stage 4 Optimizer tuning to `≤3` iterations (`-24%` output tokens) ensured every stage's frozen commit, capped-Docker gate, and independent `QA Verifier` `PASS` landed cleanly without interruption.

---

## 4. Real Defects Caught & Autonomous Recoveries

Every catch below is traceable directly in `room-1..4.json` and the un-squashed Git commit history:

| Stage | Defect Caught & Seat | Commit / Room Trail | Autonomous Recovery |
| :--- | :--- | :--- | :--- |
| **S1** | `4/4` `dense` stress timeouts (`600` adv × `3,000` rel) — `Systems Optimizer` | `e82701b → 3256956 → 422447f` ([`room-1.json`](room-1.json)) | Indexed advisory intervals + projected-loss prioritization → **`100.00%` loss reduction in `18–19 ms`**. |
| **S1** | Dirty working tree hazard — `QA Verifier` | `9f0f010 → 422447f` ([`room-1.json`](room-1.json)) | Refused unpinned verification; standardized all QA runs on detached `git worktree` checkouts pinned to exact SHAs. |
| **S2** | **Formal `REJECT` (`B1`)**: `dashboard.css:270` `text-transform: capitalize` broke `'open'` DOM match (`11/12`) — `QA Verifier` | `94e5339` (`REJECT`) → `787b56b` (`PASS`) ([`room-2.json`](room-2.json)) | `Core Builder` shipped surgical 1-line deletion (`787b56b`); `QA Verifier` re-verified from zero → `12/12` + `838/838` Playwright `PASS`. |
| **S2** | `docker kill -9` syntax bug — self-caught by `QA Verifier` | [`room-2.json`](room-2.json) | Upgraded to genuine `docker kill -s KILL` (`exit 137`); verified durable recovery on frozen S1 (`422447f`) & S2 (`787b56b`). |
| **S3** | Stage 1→3 vs. 2→3 `as_of` history-floor edge case (`C31`) — `Core Builder` & `Lead Architect` | `79fb78f → 960aff6` ([`room-3.json`](room-3.json)) | Preserved format-specific migration floors with dedicated `SIGKILL` floor durability tests. |
| **S3** | Rare `707–880 ms` spikes + superseded QA `PASS` — `Systems Optimizer` & `Lead Architect` | `a5cfee8 → 70a36e3` ([`room-3.json`](room-3.json)) | Architect withdrew superseded `a5cfee8` `PASS`; Optimizer bounded search + reused dependency proofs (**`189.2 ms` max**); QA re-certified `70a36e3`. |
| **S4** | Exiting QA container (`qa-stage4-88223`) detected before benchmark — `Systems Optimizer` | `ba114fb` ([`room-4.json`](room-4.json)) | Optimizer preflight aborted launch, alerted `@lead-architect` & `@qa-verifier`, and waited for zero-container confirmation before its 42-case matrix (`648,881` reqs, `0` failures). |

---

## 5. What We Tried That Failed (and How We Fixed the Factory)

| What Failed | Observed Cost / Risk | Factory Fix |
| :--- | :--- | :--- |
| **Unbounded Optimizer tuning (`12` passes in Stage 3)** | Burned `32.3M` cached reads & `94.3K` output for `+0.08%` marginal gain (`pass 1 → pass 12`). | Capped local refinement to **`≤3` iterations** in Stage 4 (`-24%` output tokens while still gaining `+4.7%` on `interrupted/largest`). |
| **Unserialized Docker execution** | Overlapping containers distort latency metrics and risk OOM on an 8 GB host. | `@lead-architect` holds sole Docker mutex + every run starts with a zero-container preflight check. |
| **Shared mutable checkout & `docker kill -9`** | Working-tree drift during parallel work (S1) and invalid Docker kill flag (S2). | Detached `git worktree` pinned to exact commit SHAs + genuine `docker kill -s KILL` (`exit 137`). |
| **Premature compiled C/Go solver** | Would bloat `Dockerfile`, build time, and cross-stage debugging before proving need. | **Profile-gated rule:** optimize stdlib Python first; add a compiled helper only if Docker p95/max breaches `400 ms` (never triggered: `≤189.2 ms`). |
| **Unbounded UI Playwright self-audits** | Risk of repetitive pixel-tweaking loops consuming context without real UX lift. | Hard-capped `@core-builder` visual self-audit to **max 2 passes** (initial capture + at most 1 targeted fix pass). |

---

## 6. Turnkey Setup (Copy-Paste)

Prerequisites: [Band CLI](https://band.ai) signed in, Codex CLI authenticated, OpenCode configured with Mistral API, and Docker running.

```bash
# 1. Create an isolated workspace (keeps `harness usage` scoped strictly to factory sessions)
mkdir -p ~/factory-workspace && cd ~/factory-workspace
git clone https://github.com/KaushalrajPuwar/mithril-dark-factory.git

# 2. Create the 4 role-named Band seats pointing at the generic mandates
band agent create --name "Lead Architect" --handle lead-architect \
  --cwd ~/factory-workspace --transport codex-app-server \
  --runtime-model gpt-6.2-sol --runtime-effort high \
  --git-author-name "Lead Architect" --git-author-email "architect@factory.local" \
  --instructions-file ~/factory-workspace/mithril-dark-factory/mandates/lead-architect.md

band agent create --name "Core Builder" --handle core-builder \
  --cwd ~/factory-workspace --transport codex-app-server \
  --runtime-model gpt-6.2-sol --runtime-effort high \
  --git-author-name "Core Builder" --git-author-email "builder@factory.local" \
  --instructions-file ~/factory-workspace/mithril-dark-factory/mandates/core-builder.md

band agent create --name "Systems Optimizer" --handle systems-optimizer \
  --cwd ~/factory-workspace --transport codex-app-server \
  --runtime-model gpt-6.2-sol --runtime-effort high \
  --git-author-name "Systems Optimizer" --git-author-email "optimizer@factory.local" \
  --instructions-file ~/factory-workspace/mithril-dark-factory/mandates/systems-optimizer.md

band agent create --name "QA Verifier" --handle qa-verifier \
  --cwd ~/factory-workspace --transport opencode \
  --runtime-model mistral/deepseek-v4-1-flash-1017 --runtime-effort high \
  --instructions-file ~/factory-workspace/mithril-dark-factory/mandates/qa-verifier.md

# 3. Create one room per stage with all 4 seats and post a single autonomous dispatch
band chat new --as <owner>/lead-architect \
  --with <owner>/core-builder --with <owner>/systems-optimizer --with <owner>/qa-verifier
band room add <CHAT_ID> <your-band-user-uuid>
band room send --mention <lead-architect-uuid> <CHAT_ID> \
  "Deliver Stage 1 inside ~/factory-workspace/mithril-dark-factory/stage-1 using spec <path> and scratch dir ~/factory-workspace/checks/stage-1. Do not ask for human input after dispatch."
```

Export each room unchanged from Band Console (`⋮ → Download → Download full session`) as `room-1.json`..`room-4.json`, then verify:

```bash
python -m harness usage ~/factory-workspace --out ~/factory-workspace/mithril-dark-factory/usage.json
python -m harness check ~/factory-workspace/mithril-dark-factory --track exposure
python -m harness run --track exposure --repo ~/factory-workspace/mithril-dark-factory --all --mode isolated
```

---

## 7. Pointing This Factory at Another Problem

All four mandates under [`mandates/`](mandates/) contain **zero Exposure-track vocabulary** (verified offline by `harness check` Gate 4 = `0` problems). To point Mithril Dark Factory at any other staged service, API, compiler, or optimization track:

1. **Reuse `mandates/` unchanged** — stand up the same four seats with the commands in [Section 6](#6-turnkey-setup-copy-paste).
2. **Swap only the room dispatch prompt** — supply the new problem's Stage 1 spec path, repository folder, and verification command.
3. **Built-in automatic adaptation:**
   - **No UI in spec?** `@core-builder`'s UI section stays dormant and `@qa-verifier` skips Playwright.
   - **No simulator/optimizer metric?** `@systems-optimizer` reports N/A cleanly and hands back to `@lead-architect`.
   - **CPU-bound workload (`>400 ms`)?** `@systems-optimizer`'s profile-gated compiled-accelerator rule activates automatically.
