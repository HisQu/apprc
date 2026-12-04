# Design — Reclaim native test compiler scratch

- **Status:** Approved in Plan revision `cache-retention-v1`
- **Goal:** Reclaim fixture-owned compiler output before the next native build.
- **Specifics:** Give each fixture build a scoped temporary directory. Retain the published setups, checksums and compact reports. Use failed-session pytest retention and document placement of the temporary directory and reusable caches.
- **Acceptance:** Both native fixtures remain usable after the build directory is reclaimed. Failed native builds report diagnostics. Caller-owned Cargo and SDK caches stay outside fixture cleanup.
- **Boundaries:** This change affects development tests and documentation.
