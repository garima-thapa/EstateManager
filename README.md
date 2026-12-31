# Harborline Realty — Real Estate Management System

Flask + SQLite3 (built-in `sqlite3`) + Bootstrap 5 + Pandas + Plotly. No ORM, no JS framework, no AI/ML.

## Quick start
```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python app.py                                          # http://127.0.0.1:5000
```
On first run the database is created, the Admin is bootstrapped and demo data is loaded.
**The console prints the generated admin password once** (and the shared demo password).
Choose your own with environment variables:

| Variable | Default | Purpose |
|---|---|---|
| `INITIAL_ADMIN_USER` / `INITIAL_ADMIN_EMAIL` | `admin` / `admin@example.com` | first Admin |
| `INITIAL_ADMIN_PASS` | *random, printed once* | hashed immediately; if unset, the admin must change it at first login |
| `SEED_DEMO_DATA` | `true` | `false` = only the Admin account is created |
| `DEMO_USER_PASS` | *random, printed once* | password shared by seeded demo agents/customers |
| `SECRET_KEY` | dev value | **set in production** |
| `DATABASE_PATH`, `CURRENCY_SYMBOL`, `HOST`, `PORT`, `FLASK_DEBUG` | | misc |

Locked out? `flask --app app reset-password <username>`.
Production: `gunicorn "app:create_app()"` behind HTTPS with `SESSION_COOKIE_SECURE=true`.

## Roles
| Role | Access |
|---|---|
| Guest | storefront `/`, property pages, inquiry form, `/login`, `/register` |
| Customer | `/portal`: browse, request visit/booking, own visits, bookings, purchases, rentals, receipts. Must be approved first |
| Agent | own properties/visits/bookings/sales/rentals/payments, customers linked to them, own commissions, scoped reports. Cannot delete, approve users or pay commissions |
| Admin | everything: `/users` approval queue, suspend / reset password, agents, deletions, commission payouts |

Unauthorised access returns **403** (JSON for `/api`). Agents opening another agent's record also get 403.

## Business rules (all in `services/transaction_service.py`)
* Confirming a booking reserves the property; Sold/Rented/Reserved properties cannot be booked.
* A sale sets `remaining = price − paid`, marks the property **Sold**, creates the commission (price × rate / 100) and cannot be repeated. Cancelling frees the property and removes an unpaid commission.
* An Active rental marks the property **Rented**; Completed/Cancelled returns it to **Available**. Rental commission = rate % of total contract rent (monthly rent × months). Total due = deposit + rent × months.
* Payments reject zero/negative amounts and overpayments, and refresh the parent's `Unpaid/Partial/Paid` status. Initial sale/rental payments are written to the ledger too.
* Visits: an agent or property cannot have two *Scheduled* visits at the same date+time (checked in code **and** by partial unique indexes). The same pattern guards one confirmed booking / one completed sale / one active rental per property.
* Deals require the matching listing category (`For Sale` / `For Rent`).

## Layout
```
app.py config.py database.py seed_data.py requirements.txt
routes/    public auth portal dashboard properties owners customers agents visits bookings sales rentals payments commissions reports users api
services/  report_service (Pandas/Plotly)  commission_service  transaction_service
utils/     decorators validators helpers
templates/ base, _crud_list/_crud_form/_txn_detail (generic), public/ auth/ portal/ + one folder per module
static/    css/ js/ images/properties/
```

## REST API (session login; JSON writes need `Content-Type: application/json`)
`GET/POST /api/properties`, `GET/PUT/DELETE /api/properties/<id>` (DELETE = Admin), read-only `GET /api/{customers,owners,agents,sales,rentals,payments,bookings}[/<id>]`.
Pagination: `?page=&per_page=`. Guests get only Available listings with public fields.

## Notes / deliberate additions
* Extra columns: `users.full_name/phone/license_no` (kept so approval can create the profile), `customers.agent_id` (assigned agent), `commissions.paid_date`; extra table `inquiries` (storefront leads).
* CSRF tokens on every form; passwords hashed with Werkzeug; login throttling; uploads limited to image types with random filenames.
* Bootstrap, icons and fonts load from CDNs; plotly.js is served locally from the installed `plotly` package.
* Demo photos are generated SVG placeholders (`static/images/properties/demo_*.svg`).
