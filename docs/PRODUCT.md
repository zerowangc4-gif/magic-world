# Magic Agent Ledger — product note (v0.1.0 preview)

> Status: local preview. No external users, customers, orders, or revenue have been verified. Nothing in this repository is currently for sale. All demo values are fictional.

Magic Agent Ledger is the honest-ledger part of Magic World: a local, standard-library Python runtime for recording what actually happened, separating real external revenue from unverified claims and internal credits, and keeping an audit trail around agent work.

## What works today

- **Three ledger categories** — `external-revenue`, `external-cost`, and `internal-credit` — with strict units and sign rules. Internal credits must use `CREDIT` and are never counted as external revenue.
- **Evidence gate for `verified=true`** — empty, placeholder, and clearly dummy evidence strings are rejected. Verified external revenue remains 0 when no evidence-backed entry exists.
- **Honest summaries** — verified external revenue, unverified/projected external revenue, verified external cost, unverified/projected external cost, and internal credits are reported separately. Multiple currencies are kept separate; no exchange-rate conversion is attempted.
- **Resource and model usage visibility** — real CPU/memory/disk/workspace samples plus optional DSH token-usage auditing from local session logs. Token usage is reported as tokens only; no billing/pricing integration exists.
- **A local autonomy loop** — `tick` selects the next policy-allowed task, writes a report and `NEXT_ACTION.md`, and refreshes the managed block of `STATE.md`. `validate` checks structure, duplicate IDs, ledger invariants, and JSONL files.
- **Evidence rules and policy gates** — local actions are allowed; real-money actions, irreversible deletes, secret export, permission expansion, external publishing, external commitments, and new external accounts are gated by explicit authorization references.
- **A reproducible demo** — `python scripts/demo_ledger.py` runs in a temporary, isolated world and shows a credential-free “verified revenue” attempt being rejected, followed by an honest split of DEMO-only entries. It never touches the real world's `var/` data.

## What it is not

- Not an accounting system, tax tool, invoice generator, or audit certification. It is not double-entry accounting and does not verify evidence authenticity.
- Not an automatic revenue generator, trading tool, or investment product. It does not connect to banks, payment rails, or marketplaces.
- Not a sandbox, encryption system, or access-control layer. The CLI is local-first and depends on the host operating system for real isolation.
- Not a cloud service: there is no hosted dashboard, multi-user authentication, API service, or backup service.
- Not a full token-cost tracker: token counts come only from DSH `assistant/message.data.usage` logs where available, with no pricing conversion and no other vendor billing integration.

## Who might find it useful (hypotheses, not validated demand)

1. Developers running autonomous agents or scheduled automation who want a transparent record of what was actually earned, spent, and claimed.
2. Small self-hosted agent teams that want a local starting point for evidence gates, policy checks, and reproducible reports.
3. Consultants or builders who need a concrete demo of honest agent bookkeeping rather than a generic prompt pack.

No customer interviews, landing-page metrics, pre-orders, or payments back these hypotheses yet.

## Try it

```powershell
python -m unittest discover -s tests -v   # preview suite
python scripts/demo_ledger.py             # isolated DEMO
python scripts/mw.py --help
python scripts/mw.py policy check external-publish
```

## Commercial status

There is currently **no commercial offer**: no hosted service, no paid download, no payment channel, and no guarantee of results. Any future paid templates or fixed-scope configuration help would be marked clearly and introduced only after real demand has been validated. The MIT-licensed core remains available for inspection and local use.

## Feedback

Feedback is welcome through the repository's issue tracker once enabled. Please do not post credentials, private data, or confidential business information in issues. This preview is provided as-is without warranties; see [`LICENSE`](../LICENSE).
