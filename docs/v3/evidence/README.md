# Evidence Directory

This directory holds raw, dated evidence for claims made in v3 documentation.

Rules:

1. One file per run: `YYYY-MM-DD-<subject>.md`, with the raw log or JSON beside it.
2. Each file records commit, date, hardware, dataset, exact command, environment
   profile/flags, results, and caveats.
3. A number in a README, post, or release note must link to a file here.
4. Failed and partial runs are kept. Deleting an inconvenient run is a process
   violation.
5. No secrets, tokens, customer data, or full dataset rows (PII) are stored here.

No v3 benchmark evidence exists yet. The only current evidence is the audit
report (`../REPOSITORY_AUDIT.md`) and the tracker (`../IMPLEMENTATION_TRACKER.md`),
which cite test and timing results rather than benchmark claims.
