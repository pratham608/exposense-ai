# ExpoSenseAI – Deployment, Backup and Final Checklist (Phase 10)

## 1. Before you put the app online

1. Run all tests: `python -m tests.run_all` (every file must pass).
2. Create your real `.env` (never commit it; it is already in `.gitignore`):

```
APP_BASE_URL=https://your-public-address      # QR codes will point here
DEBUG_MODE=false                              # hides the developer System Status page
WHATSAPP_API_TOKEN=                           # empty = mock mode (nothing is sent)
WHATSAPP_PHONE_NUMBER_ID=
WHATSAPP_TEMPLATE_NAME=                       # approved template, see below
```

3. **`APP_BASE_URL` must be the address customers can open.** A QR code printed
   with `http://localhost:8501` only works on your own computer. After changing it,
   publish the form again to get QR codes with the new address.
4. Use **HTTPS** for a real deployment (phone cameras and browsers expect it, and
   passwords must not travel in plain text).

## 2. Where can it run?

| Option | Good for | Warning |
|---|---|---|
| Your laptop (`streamlit run app.py`) | Development, viva demo on the same Wi-Fi | Customers outside your network cannot open it |
| A public tunnel to your laptop (for a live demo) | Showing QR scanning from a real phone | Only while your laptop and the tunnel are running |
| Streamlit Community Cloud | Quick public demo | **The disk is temporary: the SQLite database and QR files can be reset when the app restarts.** Fine for a demo with fake data, NOT for real customer data |
| A small server / VPS with a persistent disk | Real use | You must set up HTTPS (reverse proxy), restarts and backups yourself |

Run command on a server (from the project folder, inside the virtual environment):

```
pip install -r requirements.txt
streamlit run app.py --server.port 8501
```

`.streamlit/config.toml` already switches on headless mode, XSRF protection and
turns off usage statistics.

## 3. Backups

The database `data/exposenseai.db` holds all customer data.

```
python -m scripts.backup_db            # one backup into the backups/ folder
python -m scripts.backup_db --keep 14  # same, but keep only the newest 14
```

Schedule it daily (Windows Task Scheduler or Linux `cron`). Copy backups to a
second place and keep them private. To restore: stop the app, copy a backup file
over `data/exposenseai.db`, start the app again.

## 4. Real WhatsApp messages

1. Create a WhatsApp Business app in Meta for Developers and copy the access token
   and the Phone Number ID into `.env`.
2. Restart the app. **Notifications** page now says "Real mode".
3. An owner who has not written to your business number in the last 24 hours can
   only receive an approved **template**. Create a template with 4 body variables
   (customer name, phone, email, intent) and put its name in `WHATSAPP_TEMPLATE_NAME`.
4. Press "Send a test notification" on the Notifications page first.
   "Accepted by WhatsApp API" means WhatsApp took the message; it does not prove delivery.

## 5. Security measures in the project

* Passwords: salted bcrypt hashes, minimum strength rules.
* Login: after 5 wrong passwords an email is paused for 15 minutes.
* Public form: at most 120 submissions per form per 10 minutes (spam / WhatsApp flooding).
* Every database query is filtered by `business_id`; tests try to break this (`tests/test_security.py`).
* SQL: only parameterised queries; sortable columns come from a fixed list.
* No screen renders customer text as raw HTML.
* `.env`, the database, QR images and trained models are git-ignored.

## 6. Known limitations (be honest about these in your report)

* The AI models are trained on **synthetic demo data**. Probabilities and the lead
  score are for ranking leads, not forecasts of real sales. Next best action is rule-based.
* The login and form limits live in the app's memory: they reset on restart and are
  not shared between several app copies. A big deployment needs a shared store (e.g. Redis).
* SQLite handles one writer at a time. It is right for a project and small business;
  a busy public service should move to PostgreSQL.
* No e-mail verification or "forgot password" yet.
* Sending WhatsApp happens while the customer waits (at most 8 seconds). A larger
  system would send it in a background job.
* Real WhatsApp sending must be tested by you with your own credentials.

## 7. Final end-to-end check (use this for your viva demo)

1. Register a business with your WhatsApp number → create a form → add intent options.
2. Publish → download the QR → scan it with a phone (or open the link).
3. Submit the form → see the confirmation → the lead appears in **Leads Dashboard**.
4. Open the lead: score, category, conversion estimate, inferred intent, next best action.
5. **Notifications**: a log entry for that lead (simulated in mock mode).
6. **Analytics**: charts and numbers change when you add leads or change statuses.
7. Download the CSV report; run `python -m tests.run_all`.
