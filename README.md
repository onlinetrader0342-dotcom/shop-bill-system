# Shop Bill System — Phase 1 MVP

Azhar ki dukan (Imran Electric Store) ke liye naya bill/khata system.
Approved plan: `~/workspace/goals/karobar-billing-app-bana-kar-bechna/hidden_files/bill-system-plan-2026-12-25.md`
Karobar app se bilkul alag hai; us ko haath nahi lagaya gaya.

## Chalana

```bash
cd ~/workspace/shop-bill-system
python3 server.py
```

Phir browser me: http://127.0.0.1:8765
Port badalna ho to: `PORT=9000 python3 server.py`
Server `0.0.0.0:$PORT` par bind hota hai (Render ke liye tayyar);
`render.yaml` bhi mojood hai. Render free par SQLite har deploy/restart
par wipe hogi — wahan sirf demo/try ke liye hai, asal khata nahi.

Koi install nahi chahiye — sirf Python 3 standard library + SQLite.
Data `shop_bill.db` file me save hota hai (pehli dafa demo data seed hota hai).

## Demo login (sirf test data)

- Owner: `owner` / `owner123`
- Staff: `staff` / `staff123`

Demo data: Ahmed (Demo) ka site khata (balance Rs 15,300, 1 rate-pending
entry), Bilal Contractor (Demo), Walk-in Customer, 5 items stock ke sath.
Asal khata is me nahi hai.

## Phase 1 me kya hai

- Owner/staff login. Staff entry kare, rate dikhe lekin badal na sake;
  rate sirf owner lagaye/badlay, pending rate bhi sirf owner fix kare.
- Customer khata + har kaam/site ka alag khata (dono option).
- Item saved list se select (rate pehle se) ya haath se naam.
  Staff ka haath se likha item hamesha rate-pending rahega.
- Entries: Saman Gaya / Wapsi / Payment. Har entry me date, khata,
  site (optional), kaun le gaya (taken by).
- Rate usi din fix ya pending (final bill par). Pending entry balance
  me nahi ginti, alag se dikhti hai.
- Stock auto: saman gaya = kam, wapsi = wapas zyada.
- Spot bill: mauqe par bill + full payment, balance clear (net 0).
  Abhi UI me ek item per spot bill (API multi-line support karti hai).
- Mobile-first UI, English labels, PKR, GST nahi.
- Hisab saara deterministic code me (`db.py`), model se nahi.

## Tests

```bash
cd ~/workspace/shop-bill-system
python3 -m unittest discover -s tests -v
```

11 tests: seed balance/stock, issue se stock kam, wapsi se stock wapas +
hisab minus, partial payment, staff rate nahi badal sakta, hand-typed
item pending + owner fix, pending rate balance se bahar, spot bill net 0,
site khata alag, login, HTTP smoke (page + login + dashboard).

## Baqi phases (abhi nahi bana)

- Phase 2: final bill date-wise + item-total print, entry slip/WhatsApp,
  supplier kharid + supplier dena, spot bill multi-item UI.
- Phase 3: mobile + computer sync (online database), offline entry +
  sync, purana khata/stock import, backup.
- Phase 4: agentic hisa — Munshi roz report, bol kar entry draft,
  bill draft, supplier bill photo se kharid draft.
- Deploy nahi hua; abhi sirf local chalta hai.
