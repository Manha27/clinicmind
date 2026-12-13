# Set up (not yet cleared for real patient data: see checklist)
1. Upload `api/ web/ app/ migrations/ scripts/ vercel.json` to the repo.
2. Create a Postgres database (with pgvector), then from your computer, with `DATABASE_URL` and `WEBHOOK_SECRET` set:
   `alembic upgrade head` and `python -m scripts.add_staff you@clinic.com "Clinic name"`
3. In Vercel set `DATABASE_URL`, `WEBHOOK_SECRET`, `SESSION_SECRET` (32+ random characters), `GEMINI_API_KEY`. Deploy.

# Before real patient data
- [ ] Paid Gemini API (free-tier data may be used by Google); review Google's data terms
- [ ] Paid Vercel plan (Hobby is non-commercial); database backups on, restore tested
- [ ] Lawyer review of India's DPDP Act duties, consent wording and data location
- [ ] Independent security review; test with made-up patients first
- [ ] Add MFA, staff roles, password reset, data export
- [ ] Clinic sign-off: record-keeping aid only, not for diagnosis or treatment decisions
