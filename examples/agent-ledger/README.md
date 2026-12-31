# Magic Agent Ledger demo — fictional data only

**Every value in this demo is fictional.** It does not represent real transactions, customers, balances, or income.

Run the isolated demo from the repository root:

```powershell
python scripts/demo_ledger.py
```

The script creates a temporary world outside the repository, invokes the real CLI with `--home <temp>`, and cleans up automatically. It shows:

1. A credential-free `verified` external-revenue entry being rejected by the ledger rules and not written.
2. One DEMO-only verified external cost, one unverified/projected external revenue entry, and one internal credit entry being recorded separately.
3. `ledger summary` reporting verified external revenue as empty and `has_verified_external_revenue=false`, while internal credits stay separate.
4. `tick` and `validate` both succeeding in the isolated world.

Included here:

- `expected-output.txt` — a real run captured on 2026-12-31 from the preview code on Windows 11 / Python 3.14.7, with machine-specific path prefixes replaced by `<TEMP>`, `<USER_HOME>`, and `<WORKSPACE-SLUG>`.
- `demo-ledger-entries.jsonl` — three DEMO-only entries illustrating the record shape.

The demo does not use real credentials, customers, personal data, or external accounts, and it does not touch the real world's `var/` directory. The `verified` flag is self-declared and only checks that evidence is non-empty/non-placeholder; it does not validate real invoices or bank statements.
