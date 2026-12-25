"""Shop Bill System — Phase 1 server (Python standard library only).

Run:  python3 server.py            -> http://127.0.0.1:8765
      PORT=9000 python3 server.py  -> custom port
Demo login: owner/owner123 , staff/staff123  (test data only)
"""
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import db

BASE = Path(__file__).resolve().parent
DB_PATH = os.environ.get("SHOP_BILL_DB", str(BASE / "shop_bill.db"))


def get_conn():
    conn = db.connect(DB_PATH)
    db.init_db(conn)
    db.seed_demo(conn)
    return conn


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    # -- helpers --
    def send_json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return {}
        return json.loads(self.rfile.read(length) or b"{}")

    def current_user(self, conn):
        auth = self.headers.get("Authorization") or ""
        token = auth[7:] if auth.startswith("Bearer ") else ""
        return db.user_for_token(conn, token)

    # -- routes --
    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            body = (BASE / "static" / "index.html").read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        conn = get_conn()
        try:
            user = self.current_user(conn)
            if not user:
                return self.send_json({"error": "Login required"}, 401)
            if path == "/api/me":
                return self.send_json(user)
            if path == "/api/dashboard":
                return self.send_json(db.dashboard(conn))
            if path == "/api/customers":
                return self.send_json(db.list_customers(conn))
            if path.startswith("/api/customers/"):
                detail = db.customer_detail(conn, int(path.rsplit("/", 1)[1]))
                if not detail:
                    return self.send_json({"error": "Customer not found"}, 404)
                return self.send_json(detail)
            if path == "/api/items":
                return self.send_json(db.list_items(conn))
            if path == "/api/entries":
                return self.send_json(db.list_entries(conn))
            return self.send_json({"error": "Not found"}, 404)
        finally:
            conn.close()

    def do_POST(self):
        path = urlparse(self.path).path
        conn = get_conn()
        try:
            data = self.read_json()
            if path == "/api/login":
                result = db.login(conn, data.get("username", ""),
                                  data.get("password", ""))
                if not result:
                    return self.send_json({"error": "Wrong username or password"}, 401)
                return self.send_json(result)
            user = self.current_user(conn)
            if not user:
                return self.send_json({"error": "Login required"}, 401)
            if path == "/api/customers":
                cid = db.add_customer(conn, data.get("name"), data.get("phone", ""))
                return self.send_json({"id": cid}, 201)
            if path == "/api/sites":
                sid = db.add_site(conn, data["customer_id"], data.get("name"))
                return self.send_json({"id": sid}, 201)
            if path == "/api/items":
                iid = db.add_item(conn, user, data.get("name"),
                                  data.get("unit", "pcs"), data.get("rate"),
                                  data.get("stock", 0))
                return self.send_json({"id": iid}, 201)
            if path == "/api/entries":
                eid = db.create_entry(
                    conn, user, type=data.get("type"),
                    customer_id=data.get("customer_id"),
                    site_id=data.get("site_id") or None,
                    item_id=data.get("item_id") or None,
                    item_name=data.get("item_name", ""),
                    qty=data.get("qty"), rate=data.get("rate"),
                    rate_pending=bool(data.get("rate_pending")),
                    amount=data.get("amount"),
                    person_name=data.get("person_name", ""),
                    entry_date=data.get("entry_date") or None,
                    note=data.get("note", ""))
                return self.send_json({"id": eid}, 201)
            if path.startswith("/api/entries/") and path.endswith("/fix-rate"):
                entry_id = int(path.split("/")[3])
                amount = db.fix_pending_rate(conn, user, entry_id, data.get("rate"))
                return self.send_json({"id": entry_id, "amount": amount})
            if path == "/api/spot-bill":
                result = db.spot_bill(
                    conn, user, customer_id=data.get("customer_id") or None,
                    customer_name=data.get("customer_name", ""),
                    lines=data.get("lines") or [],
                    person_name=data.get("person_name", ""),
                    entry_date=data.get("entry_date") or None)
                return self.send_json(result, 201)
            return self.send_json({"error": "Not found"}, 404)
        except PermissionError as e:
            return self.send_json({"error": str(e)}, 403)
        except (ValueError, KeyError) as e:
            return self.send_json({"error": str(e)}, 400)
        finally:
            conn.close()

    def do_PATCH(self):
        path = urlparse(self.path).path
        conn = get_conn()
        try:
            user = self.current_user(conn)
            if not user:
                return self.send_json({"error": "Login required"}, 401)
            data = self.read_json()
            if path.startswith("/api/items/"):
                db.update_item(conn, user, int(path.rsplit("/", 1)[1]),
                               rate=data.get("rate"), stock=data.get("stock"))
                return self.send_json({"ok": True})
            return self.send_json({"error": "Not found"}, 404)
        except PermissionError as e:
            return self.send_json({"error": str(e)}, 403)
        except (ValueError, KeyError) as e:
            return self.send_json({"error": str(e)}, 400)
        finally:
            conn.close()


def main():
    port = int(os.environ.get("PORT", "8765"))
    host = os.environ.get("HOST", "0.0.0.0")
    get_conn().close()  # create + seed demo data on first run
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"Shop Bill System running at http://{host}:{port}")
    print("Demo login: owner/owner123  |  staff/staff123")
    server.serve_forever()


if __name__ == "__main__":
    main()
