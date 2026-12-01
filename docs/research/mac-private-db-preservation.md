# Mac private DB preservation

- Result: two SQLite snapshots were created in separate directories under a new owner-only persistent root.
- Access controls: root and snapshot directories are owner-only (`0700`); snapshot database files are owner read/write only (`0600`).
- Consistency: both inputs were opened read-only; the snapshot procedure compared pre/post fingerprints for the database and sidecars present at each respective check, and both snapshots passed SQLite `integrity_check`.
- Limitation: whether sidecars absent before the operation were also checked for newly appearing sidecars afterward was not independently recorded; this is unverified.
- Isolation: macOS Seatbelt sandbox was required and network access denied for each snapshot operation; tool output was suppressed.
- Scope: no source or existing data was deleted or modified; no code, tickets, ledger, or existing files were changed.
- Retention: partial results on failure are preserved, not treated as success. Both operations completed and post-creation permission checks passed.
