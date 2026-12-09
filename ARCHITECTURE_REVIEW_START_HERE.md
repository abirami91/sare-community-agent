# Architecture review start here

This guide is a reading map only. It does not claim that an architectural
review has been completed.

1. Read [README.md](README.md) for the resident-confirmation, mock-by-default
   translation, and no-delivery boundaries.
2. Read `app/main.py` for the FastAPI contracts: legacy compatibility, draft
   intake/review/confirmation, voice preview, notification preview, and the
   resident page/static mount.
3. Read `app/database.py` for additive SQLite initialization, complaint/draft
   separation, lifecycle transitions, and queue uniqueness.
4. Read `app/followup.py` for the pure 24/48-hour decision rules, then
   `app/followup_worker.py` for explicit dry-run/queue-only orchestration.
5. Read `app/notifications.py` for deterministic English/Tamil queue snapshots.
6. Read `app/translation.py` and `app/speech.py` for the opt-in Google text
   adapter, local speech adapter, and their review-first error boundaries.
7. Read `app/static/index.html`, `styles.css`, and `app.js` for the minimal
   resident flow; it must be assessed separately from API authorization and
   privacy because this MVP has neither authentication nor a public deployment.
8. Finish with `tests/test_followup_worker.py`, `tests/test_resident_ui.py`,
   and the pre-existing workflow/intake/notification tests as executable
   behavior documentation.

Review questions for the next session:

- Should confirmed complaints have an explicit provenance flag if legacy and
  explicit-confirmation records need different follow-up policy?
- What authentication, data retention, consent, and access controls are needed
  before the resident page is exposed beyond local development?
- What scheduler ownership, observability, and delivery consent model are
  required before a real notification provider is considered?
- How should resident-verified multilingual text provenance be represented
  before free-form Tamil notification details are included?
