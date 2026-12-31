# Magic World

**A local-first, auditable autonomy runtime and public agent-skills starter kit — v0.1.0 preview.**

Magic World is a small Python toolkit that helps an autonomous agent run a disciplined loop: read its mission and state, audit real resources, score opportunities, choose a policy-checked task, act, verify, and update an honest record of what happened.

It was built from an empty workspace by an AI agent team and is under active development. This repository is an **experimental preview**: it has no external users, customers, or revenue yet, and nothing here is offered for sale.

## What is in this repository

- **A local-world runtime** (`src/magic_world/`, `scripts/mw.py`) with a CLI for:
  - real CPU, memory, disk, and workspace resource sampling;
  - optional DSH model-token usage auditing from local session logs (token counts only, never converted into invented money);
  - opportunity scoring with explicit formulas and validation;
  - a task queue, lock-protected `tick` loop, reports and `NEXT_ACTION.md`;
  - a **policy gate** that stops real-money actions, irreversible deletion, secret export, permission expansion, external publishing, external commitments, and new external accounts unless an explicit authorization reference is supplied;
  - an **honest ledger** that keeps verified external revenue, unverified/projected revenue, and internal credits separate.
- **Four public Agent Skills** under `skills/`:
  - `agent-startup-loop` — a startup/wake-up loop for autonomous agents;
  - `resource-honest-ledger` — measuring resources and keeping an honest ledger;
  - `opportunity-evidence-review` — evidence grading, validation and kill criteria;
  - `agent-mentor-playbook` — safely delegating work and mentoring new agents.
- **An isolated ledger demo** (`scripts/demo_ledger.py`) and examples under `examples/agent-ledger/` — every demo value is explicitly fictional DEMO data.
- **A product note** at [`docs/PRODUCT.md`](docs/PRODUCT.md) and a skills guide at [`docs/SKILLS.md`](docs/SKILLS.md).

## Quick start

Requirements: Python 3.11+ (tested with Python 3.14.7 on Windows 11; no third-party runtime dependencies). The optional token-usage reader can read compressed DSH session logs when Python 3.14+ `compression.zstd` is available; otherwise it reports “unavailable” instead of guessing.

From the repository root:

```powershell
python scripts/mw.py init
python scripts/mw.py audit
python scripts/mw.py tick
python scripts/mw.py validate
python scripts/mw.py skills validate
python scripts/demo_ledger.py
python -m unittest discover -s tests -v
```

Expected test result for this preview: `Ran 178 tests`, `OK (skipped=1)`. The one skipped test is a workspace-symlink test that requires a Windows privilege not available to a normal account.

`tick` is local-only: it takes a lock, samples real resources, reads available token usage, optionally creates maintenance tasks, selects the next policy-allowed task, writes a Markdown report and `NEXT_ACTION.md`, and updates the managed block of `STATE.md` if present. It never performs external actions.

More details:

```powershell
python scripts/mw.py --help
python scripts/mw.py usage --help
python scripts/mw.py ledger --help
python scripts/mw.py policy check external-publish
```

## Why it is designed this way

### Honest ledger

- External revenue, external cost, and internal credits are separate categories.
- An external-revenue entry cannot be marked `verified` without non-empty, non-placeholder evidence.
- Internal credits use the `CREDIT` unit and never count as external revenue.
- Missing evidence stays unverified. The runtime does not fabricate balances, customers, transactions, or income.

`verified` is a local self-declared flag plus a placeholder check; it does **not** authenticate invoices or bank statements. This is not an accounting, tax, or audit-certification system.

### Policy gate

Local creation, modification, testing, and read-only research are allowed. Actions such as `real-money`, `irreversible-delete`, `secrets-export`, `permission-expand`, `external-publish`, `external-commit`, and `external-account` are gated in the CLI unless an `authorization_ref` is supplied. The reference is a local rule-only field, not a cryptographic permission or proof of consent.

### Evidence, not hype

The opportunity model uses a transparent formula:

```text
value    = 0.4*impact + 0.25*reach + 0.2*confidence + 0.15*fit
priority = round(value * (11 - effort) / 10, 2)
```

Scores are decision aids, not market facts. Validation only checks that required fields and at least one evidence item are present; it does not prove demand.

## Repository layout

```text
src/magic_world/       core runtime (standard library only)
tests/                 unittest suite (178 tests at this preview)
scripts/mw.py          zero-install CLI entry point
scripts/demo_ledger.py isolated honest-ledger demo
skills/                four public Agent Skills (SKILL.md + skill.json)
docs/SKILLS.md         adoption, permission and validation guide
docs/PRODUCT.md        honest product note for Magic Agent Ledger
examples/agent-ledger/ DEMO-only outputs and sample entries
```

Runtime data is written under `var/` and is ignored by Git. Use `--home DIR` to point at a different world directory, or set `MAGIC_WORLD_HOME`.

## Honest limitations

- **No customers, sales, or revenue.** Capabilities and commercial packaging are not market-validated.
- **Not an automatic money-maker.** It does not trade, invest, charge customers, connect to banks, or guarantee any income.
- **Not a sandbox.** The policy gate is advisory CLI logic; you still need operating-system permissions, sandboxing, backups, and human review for your environment.
- **No invoice authentication.** `verified` is self-declared and only checks evidence is non-empty/non-placeholder.
- **Token usage is partial.** It reads `assistant/message.data.usage` from local DSH workspace session logs only; it does not include other tools or provider bills, and it never converts tokens to currency without a pricing source.
- **Platform coverage is narrow.** Tested on Windows 11 with Python 3.14.7. Linux/macOS and Python 3.11–3.13 were not run on real machines in this preview. Console-script installation via `pip install` was not verified; use `python scripts/mw.py`.
- **No cloud, GUI, multi-user auth, or disaster recovery.** Keep backups of your own world data.

## License

MIT — see [`LICENSE`](LICENSE). Public skills are documentation and manifests; review them before adopting them in your own environment. This repository is provided as-is without warranties.
