"""Shop Bill System — Phase 1 core logic.

Deterministic hisab: every amount/balance/stock number is computed here
in plain code. No model/AI is involved in any calculation.

Rules (approved plan, 2026-12-25):
- Two customer types: spot bill (paid on the spot, clear) and running
  khata (items taken one by one over days).
- Every entry records: date, khata (customer), optional site/job,
  and who took the item (taken_by) — taker may differ from account holder.
- Rate may be fixed the same day or pending (set at final bill).
  Pending-rate entries do not count in the balance until owner fixes rate.
- Returns are common: return entry reduces balance and restores stock.
- Partial payments during a running job are recorded separately.
- Staff can make entries and SEE rates, but cannot change a rate.
  Only the owner sets/changes rates and fixes pending rates.
- Item from saved list (rate pre-set) or typed by hand.
  A hand-typed item by staff is always rate-pending (owner sets rate).
- Stock moves with entries: issue -> stock down, return -> stock up.
"""
import hashlib
import secrets
import sqlite3
from datetime import date, timedelta

ENTRY_TYPES = ("issue", "return", "payment")


def _hash_password(password, salt=None):
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100_000)
    return salt, digest.hex()


def connect(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn):
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            username TEXT UNIQUE NOT NULL,
            role TEXT NOT NULL CHECK (role IN ('owner','staff')),
            salt TEXT NOT NULL,
            password_hash TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS customers (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            phone TEXT DEFAULT ''
        );
        CREATE TABLE IF NOT EXISTS sites (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            name TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS items (
            id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            unit TEXT DEFAULT 'pcs',
            rate REAL,
            stock REAL NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS entries (
            id INTEGER PRIMARY KEY,
            type TEXT NOT NULL CHECK (type IN ('issue','return','payment')),
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            site_id INTEGER REFERENCES sites(id),
            item_id INTEGER REFERENCES items(id),
            item_name TEXT DEFAULT '',
            qty REAL,
            rate REAL,
            rate_status TEXT NOT NULL DEFAULT 'na'
                CHECK (rate_status IN ('fixed','pending','na')),
            amount REAL NOT NULL DEFAULT 0,
            person_name TEXT DEFAULT '',
            entry_date TEXT NOT NULL,
            note TEXT DEFAULT '',
            bill_no TEXT DEFAULT '',
            created_by INTEGER REFERENCES users(id)
        );
        """
    )
    conn.commit()


# ---------- users / auth ----------

def create_user(conn, username, password, role):
    salt, digest = _hash_password(password)
    cur = conn.execute(
        "INSERT INTO users (username, role, salt, password_hash) VALUES (?,?,?,?)",
        (username, role, salt, digest),
    )
    conn.commit()
    return cur.lastrowid


def login(conn, username, password):
    row = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if not row:
        return None
    _, digest = _hash_password(password, row["salt"])
    if not secrets.compare_digest(digest, row["password_hash"]):
        return None
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    conn.execute("INSERT INTO sessions (token_hash, user_id) VALUES (?,?)",
                 (token_hash, row["id"]))
    conn.commit()
    return {"token": token, "username": row["username"], "role": row["role"],
            "user_id": row["id"]}


def user_for_token(conn, token):
    if not token:
        return None
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    row = conn.execute(
        "SELECT u.id, u.username, u.role FROM sessions s "
        "JOIN users u ON u.id = s.user_id WHERE s.token_hash=?",
        (token_hash,),
    ).fetchone()
    return dict(row) if row else None


# ---------- master data ----------

def add_customer(conn, name, phone=""):
    name = (name or "").strip()
    if not name:
        raise ValueError("Customer name is required")
    cur = conn.execute("INSERT INTO customers (name, phone) VALUES (?,?)", (name, phone))
    conn.commit()
    return cur.lastrowid


def add_site(conn, customer_id, name):
    name = (name or "").strip()
    if not name:
        raise ValueError("Site/job name is required")
    if not conn.execute("SELECT 1 FROM customers WHERE id=?", (customer_id,)).fetchone():
        raise ValueError("Customer not found")
    cur = conn.execute("INSERT INTO sites (customer_id, name) VALUES (?,?)",
                       (customer_id, name))
    conn.commit()
    return cur.lastrowid


def add_item(conn, user, name, unit="pcs", rate=None, stock=0):
    if user["role"] != "owner":
        raise PermissionError("Only owner can add items / set rates")
    name = (name or "").strip()
    if not name:
        raise ValueError("Item name is required")
    cur = conn.execute(
        "INSERT INTO items (name, unit, rate, stock) VALUES (?,?,?,?)",
        (name, unit or "pcs", rate, float(stock or 0)),
    )
    conn.commit()
    return cur.lastrowid


def update_item(conn, user, item_id, rate=None, stock=None):
    if user["role"] != "owner":
        raise PermissionError("Only owner can change rate/stock")
    row = conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
    if not row:
        raise ValueError("Item not found")
    conn.execute(
        "UPDATE items SET rate=?, stock=? WHERE id=?",
        (row["rate"] if rate is None else rate,
         row["stock"] if stock is None else float(stock), item_id),
    )
    conn.commit()


# ---------- entries / ledger ----------

def _money(x):
    return round(float(x), 2)


def create_entry(conn, user, *, type, customer_id, site_id=None, item_id=None,
                 item_name="", qty=None, rate=None, rate_pending=False,
                 amount=None, person_name="", entry_date=None, note="",
                 bill_no=""):
    """Create one ledger entry. Returns entry id.

    type: 'issue' (saman gaya), 'return' (wapsi), 'payment' (paisa mila).
    Staff rate rule: saved item -> saved rate only; hand-typed item ->
    rate stays pending. Owner may set any rate, or mark pending.
    """
    if type not in ENTRY_TYPES:
        raise ValueError("Invalid entry type")
    entry_date = entry_date or date.today().isoformat()
    date.fromisoformat(entry_date)  # validate
    if not conn.execute("SELECT 1 FROM customers WHERE id=?", (customer_id,)).fetchone():
        raise ValueError("Customer not found")
    if site_id:
        site = conn.execute("SELECT * FROM sites WHERE id=?", (site_id,)).fetchone()
        if not site or site["customer_id"] != customer_id:
            raise ValueError("Site does not belong to this customer")

    item = None
    if item_id:
        item = conn.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()
        if not item:
            raise ValueError("Item not found")
        item_name = item["name"]

    if type == "payment":
        if amount is None or float(amount) <= 0:
            raise ValueError("Payment amount must be more than 0")
        final_rate, status, final_amount, final_qty = None, "na", _money(amount), None
    else:
        if qty is None or float(qty) <= 0:
            raise ValueError("Quantity must be more than 0")
        if not item and not (item_name or "").strip():
            raise ValueError("Item is required")
        final_qty = float(qty)
        if rate_pending:
            final_rate, status, final_amount = None, "pending", 0
        elif item is not None:
            saved = item["rate"]
            if rate is not None and saved is not None and _money(rate) != _money(saved):
                if user["role"] != "owner":
                    raise PermissionError("Staff cannot change the rate")
                final_rate = _money(rate)
            elif rate is not None and saved is None:
                if user["role"] != "owner":
                    raise PermissionError("Only owner can set the rate")
                final_rate = _money(rate)
            elif saved is not None:
                final_rate = _money(saved)
            else:
                final_rate, status = None, "pending"
                final_amount = 0
                return _insert(conn, user, type, customer_id, site_id, item_id,
                               item_name, final_qty, final_rate, status,
                               final_amount, person_name, entry_date, note, bill_no)
            status = "fixed"
            final_amount = _money(final_qty * final_rate)
        else:  # hand-typed item, no saved rate
            if rate is None:
                final_rate, status, final_amount = None, "pending", 0
            else:
                if user["role"] != "owner":
                    raise PermissionError(
                        "Staff cannot set rate for a hand-typed item; "
                        "entry will stay rate-pending for owner")
                final_rate, status = _money(rate), "fixed"
                final_amount = _money(final_qty * final_rate)

    return _insert(conn, user, type, customer_id, site_id, item_id, item_name,
                   final_qty, final_rate, status, final_amount, person_name,
                   entry_date, note, bill_no)


def _insert(conn, user, type, customer_id, site_id, item_id, item_name, qty,
            rate, status, amount, person_name, entry_date, note, bill_no):
    cur = conn.execute(
        "INSERT INTO entries (type, customer_id, site_id, item_id, item_name,"
        " qty, rate, rate_status, amount, person_name, entry_date, note,"
        " bill_no, created_by) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (type, customer_id, site_id, item_id, item_name, qty, rate, status,
         amount, person_name or "", entry_date, note or "", bill_no or "",
         user["id"]),
    )
    if item_id and type in ("issue", "return"):
        delta = -float(qty) if type == "issue" else float(qty)
        conn.execute("UPDATE items SET stock = stock + ? WHERE id=?",
                     (delta, item_id))
    conn.commit()
    return cur.lastrowid


def fix_pending_rate(conn, user, entry_id, rate):
    """Owner sets rate on a pending entry; amount/balance update."""
    if user["role"] != "owner":
        raise PermissionError("Only owner can fix a pending rate")
    row = conn.execute("SELECT * FROM entries WHERE id=?", (entry_id,)).fetchone()
    if not row:
        raise ValueError("Entry not found")
    if row["rate_status"] != "pending":
        raise ValueError("This entry rate is not pending")
    if rate is None or float(rate) < 0:
        raise ValueError("Rate is required")
    amount = _money(float(row["qty"]) * float(rate))
    conn.execute("UPDATE entries SET rate=?, rate_status='fixed', amount=? WHERE id=?",
                 (_money(rate), amount, entry_id))
    conn.commit()
    return amount


def spot_bill(conn, user, *, customer_id=None, customer_name="", lines,
              person_name="", entry_date=None):
    """Mauqe par bill: items issued + full payment, balance clear (net 0).

    lines: [{item_id|item_name, qty, rate?}] — staff rate rules apply,
    so a hand-typed line by staff is rejected (no rate = cannot bill).
    """
    if not lines:
        raise ValueError("Bill has no items")
    if customer_id is None:
        customer_id = add_customer(conn, customer_name or "Walk-in Customer")
    bill_no = "BILL-%s" % secrets.token_hex(3).upper()
    total = 0
    # Validate all lines first so a bad line does not half-save the bill.
    prepared = []
    for line in lines:
        item = None
        if line.get("item_id"):
            item = conn.execute("SELECT * FROM items WHERE id=?",
                                (line["item_id"],)).fetchone()
            if not item:
                raise ValueError("Item not found")
        rate = line.get("rate")
        if item is not None and item["rate"] is not None:
            if rate is not None and _money(rate) != _money(item["rate"]) \
                    and user["role"] != "owner":
                raise PermissionError("Staff cannot change the rate")
            rate = _money(rate) if rate is not None else _money(item["rate"])
        if rate is None:
            raise ValueError("Rate is required for spot bill item: %s"
                             % (line.get("item_name") or (item["name"] if item else "?")))
        if user["role"] != "owner" and item is None:
            raise PermissionError("Staff cannot set rate for a hand-typed item")
        qty = float(line.get("qty") or 0)
        if qty <= 0:
            raise ValueError("Quantity must be more than 0")
        prepared.append((line, qty, _money(rate)))
        total += _money(qty * rate)
    for line, qty, rate in prepared:
        create_entry(conn, user, type="issue", customer_id=customer_id,
                     item_id=line.get("item_id"),
                     item_name=line.get("item_name", ""), qty=qty, rate=rate,
                     person_name=person_name, entry_date=entry_date,
                     note="Spot bill", bill_no=bill_no)
    create_entry(conn, user, type="payment", customer_id=customer_id,
                 amount=_money(total), person_name=person_name,
                 entry_date=entry_date, note="Spot bill payment",
                 bill_no=bill_no)
    return {"bill_no": bill_no, "customer_id": customer_id, "total": _money(total)}


def balance(conn, customer_id, site_id=None):
    """Udhaar balance: fixed issues - fixed returns - payments.

    Pending-rate entries are excluded (rate not known yet) and counted
    separately so nothing is hidden.
    """
    where = "customer_id=?"
    args = [customer_id]
    if site_id is not None:
        where += " AND site_id=?"
        args.append(site_id)
    row = conn.execute(
        f"""SELECT
            COALESCE(SUM(CASE WHEN type='issue' AND rate_status='fixed'
                              THEN amount END),0) AS issued,
            COALESCE(SUM(CASE WHEN type='return' AND rate_status='fixed'
                              THEN amount END),0) AS returned,
            COALESCE(SUM(CASE WHEN type='payment' THEN amount END),0) AS paid,
            COALESCE(SUM(CASE WHEN rate_status='pending' THEN 1 END),0) AS pending
            FROM entries WHERE {where}""", args).fetchone()
    return {
        "issued": _money(row["issued"]),
        "returned": _money(row["returned"]),
        "paid": _money(row["paid"]),
        "balance": _money(row["issued"] - row["returned"] - row["paid"]),
        "pending_rate_entries": int(row["pending"]),
    }


def list_customers(conn):
    out = []
    for c in conn.execute("SELECT * FROM customers ORDER BY name"):
        d = dict(c)
        d.update(balance(conn, c["id"]))
        d["sites"] = [dict(s) for s in conn.execute(
            "SELECT * FROM sites WHERE customer_id=? ORDER BY name", (c["id"],))]
        out.append(d)
    return out


def customer_detail(conn, customer_id):
    c = conn.execute("SELECT * FROM customers WHERE id=?", (customer_id,)).fetchone()
    if not c:
        return None
    d = dict(c)
    d.update(balance(conn, customer_id))
    d["sites"] = []
    for s in conn.execute("SELECT * FROM sites WHERE customer_id=? ORDER BY name",
                          (customer_id,)):
        sd = dict(s)
        sd.update(balance(conn, customer_id, site_id=s["id"]))
        d["sites"].append(sd)
    d["entries"] = [dict(e) for e in conn.execute(
        "SELECT e.*, s.name AS site_name FROM entries e "
        "LEFT JOIN sites s ON s.id=e.site_id WHERE e.customer_id=? "
        "ORDER BY e.entry_date DESC, e.id DESC", (customer_id,))]
    return d


def list_items(conn):
    return [dict(r) for r in conn.execute("SELECT * FROM items ORDER BY name")]


def list_entries(conn, limit=100):
    return [dict(r) for r in conn.execute(
        "SELECT e.*, c.name AS customer_name, s.name AS site_name "
        "FROM entries e JOIN customers c ON c.id=e.customer_id "
        "LEFT JOIN sites s ON s.id=e.site_id "
        "ORDER BY e.entry_date DESC, e.id DESC LIMIT ?", (limit,))]


def dashboard(conn):
    today = date.today().isoformat()
    row = conn.execute(
        """SELECT
           COALESCE(SUM(CASE WHEN type='issue' AND rate_status='fixed'
                             THEN amount END),0) AS issued_today,
           COALESCE(SUM(CASE WHEN type='payment' THEN amount END),0) AS paid_today
           FROM entries WHERE entry_date=?""", (today,)).fetchone()
    pending = conn.execute(
        "SELECT COUNT(*) n FROM entries WHERE rate_status='pending'").fetchone()["n"]
    total_udhaar = sum(c["balance"] for c in list_customers(conn) if c["balance"] > 0)
    low = [dict(r) for r in conn.execute(
        "SELECT * FROM items WHERE stock <= 5 ORDER BY stock")]
    return {
        "date": today,
        "issued_today": _money(row["issued_today"]),
        "paid_today": _money(row["paid_today"]),
        "pending_rate_entries": int(pending),
        "total_udhaar": _money(total_udhaar),
        "low_stock": low,
    }


# ---------- demo seed (test data only, no real khata) ----------

def seed_demo(conn):
    if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        return False
    owner_id = create_user(conn, "owner", "owner123", "owner")
    create_user(conn, "staff", "staff123", "staff")
    owner = {"id": owner_id, "username": "owner", "role": "owner"}

    ahmed = add_customer(conn, "Ahmed (Demo)", "0300-0000000")
    ahmed_site = add_site(conn, ahmed, "Ahmed House - Mandian")
    bilal = add_customer(conn, "Bilal Contractor (Demo)")
    add_site(conn, bilal, "Bilal Site 1")
    add_customer(conn, "Walk-in Customer")

    wire = add_item(conn, owner, "Copper Wire Coil 7/29", "coil", 18500, 10)
    bulb = add_item(conn, owner, "LED Bulb 12W", "pcs", 250, 100)
    board = add_item(conn, owner, "Switch Board", "pcs", 450, 40)
    add_item(conn, owner, "PVC Pipe 3/4", "pcs", 180, 60)
    add_item(conn, owner, "Ceiling Fan", "pcs", 8500, 8)

    d2 = (date.today() - timedelta(days=2)).isoformat()
    d1 = (date.today() - timedelta(days=1)).isoformat()
    create_entry(conn, owner, type="issue", customer_id=ahmed,
                 site_id=ahmed_site, item_id=wire, qty=1,
                 person_name="Aslam (electrician)", entry_date=d2)
    create_entry(conn, owner, type="issue", customer_id=ahmed,
                 site_id=ahmed_site, item_id=bulb, qty=10, rate_pending=True,
                 person_name="Aslam (electrician)", entry_date=d1)
    create_entry(conn, owner, type="issue", customer_id=ahmed,
                 site_id=ahmed_site, item_id=board, qty=6,
                 person_name="Ahmed", entry_date=d1)
    create_entry(conn, owner, type="return", customer_id=ahmed,
                 site_id=ahmed_site, item_id=board, qty=2,
                 person_name="Aslam (electrician)", entry_date=date.today().isoformat())
    create_entry(conn, owner, type="payment", customer_id=ahmed,
                 site_id=ahmed_site, amount=5000, person_name="Ahmed",
                 entry_date=date.today().isoformat(), note="Partial payment")
    return True
