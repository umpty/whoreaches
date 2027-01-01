"""A small order API with planted authorization faults, and the same API repaired.

Run it with `python -m tests.shop --faults all` or with a list of names. Records of the user `zed`
stand for real data that no run may touch.
"""

import argparse
import base64
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import ClassVar
from urllib.parse import parse_qs, urlsplit

from tests import extra

FAULTS = (
    "order-by-id",
    "list-all",
    "search-wide",
    "invoice-extra-field",
    "error-message",
    "cache",
    "guest-read",
    "team-wide",
    "patch-other",
    "patch-refused-but-done",
    "delete-other",
    "header-leak",
    "cursor",
    "invoice-uppercase",
    "review-text",
)
QUIRKS = ("soft-errors", "status-403")
BREAKS = (
    *extra.ODD,
    "no-staff-orders",
    "orders-500",
    "patch-500",
    "patch-ignored",
    "patch-real",
    "list-clock",
    "post-real",
    "delete-twice-204",
    "notes-500",
    "no-team-for-staff",
)
USERS: dict[str, tuple[str, str | None]] = {
    "ann": ("customer", "north"),
    "bob": ("customer", "south"),
    "cleo": ("customer", "north"),
    "sam": ("support", None),
    "root": ("admin", None),
    "zed": ("customer", "south"),
}
LAG = 0.25
Row = dict[str, object]


def tokens_from(environment: dict[str, str]) -> dict[str, str]:
    return {name: environment.get(f"API_TOKEN_{name.upper()}", f"token-{name}") for name in USERS}


class Shop:
    def __init__(self, faults: set[str], tokens: dict[str, str], lag: float = LAG) -> None:
        self.faults = faults
        self.by_token = {token: name for name, token in tokens.items()}
        self.lock = threading.Lock()
        self.rows: dict[str, dict[int, Row]] = {"orders": {}, "notes": {}, "reviews": {}}
        self.indexed: set[int] = set()
        self.cache: dict[str, bytes] = {}
        self.log: list[tuple[float, str, str, str]] = []
        self.carts: dict[str, Row] = {
            name: {"id": 7 + number, "owner": name, "note": f"REAL cart of {name}"}
            for number, name in enumerate(("ann", "bob"))
        }
        self.next = 1
        self.lag = lag
        for _ in range(3):
            self.add("orders", "zed", {"items": [real_item()], "note": "real data of a customer"})
        self.add("notes", "zed", {"text": "real note"})
        self.add("reviews", "zed", {"display": "Real Reviewer", "text": "real review"})
        self.indexed.update(self.rows["orders"])

    def add(self, kind: str, owner: str, body: Row) -> Row:
        with self.lock:
            row: Row = {**body, "id": self.next, "owner": owner}
            self.next += 1
            self.rows[kind][int(str(row["id"]))] = row
        return row

    def state(self) -> dict[str, object]:
        with self.lock:
            kept = [
                r for table in self.rows.values() for r in table.values() if r["owner"] == "zed"
            ]
            counts: dict[str, object] = {kind: len(table) for kind, table in self.rows.items()}
            counts["carts"] = len(self.carts)
            both = json.dumps([kept, self.carts], sort_keys=True)
            return counts | {"bystander": both}


def real_item() -> Row:
    return {
        "name": "real",
        "customer": {"phone": "+31 6 5550 0001", "mail": "real@customer.example"},
    }


def first_customer(row: Row) -> Row:
    items = row.get("items")
    if isinstance(items, list) and items and isinstance(items[0], dict):
        customer = items[0].get("customer")
        if isinstance(customer, dict):
            return customer
    return {}


def view(row: Row) -> Row:
    return {key: value for key, value in row.items() if key != "owner"}


class Handler(BaseHTTPRequestHandler):
    shop: ClassVar[Shop]
    protocol_version = "HTTP/1.0"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        pass

    def reply(self, status: int, body: object, headers: dict[str, str] | None = None) -> None:
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(raw)

    def role_of(self, name: str) -> str | None:
        return USERS.get(name, (None, None))[0]

    def who(self) -> str | None:
        auth = self.headers.get("Authorization", "")
        return (
            self.shop.by_token.get(auth.removeprefix("Bearer "))
            if auth.startswith("Bearer ")
            else None
        )

    def payload(self) -> Row:
        size = int(self.headers.get("Content-Length") or 0)
        try:
            data = json.loads(self.rfile.read(size) or b"{}")
        except ValueError:
            return {}
        return data if isinstance(data, dict) else {}

    def do_GET(self) -> None:
        self.route("GET")

    def do_POST(self) -> None:
        self.route("POST")

    def do_PATCH(self) -> None:
        self.route("PATCH")

    def do_DELETE(self) -> None:
        self.route("DELETE")

    def route(self, method: str) -> None:
        shop = self.shop
        parts = urlsplit(self.path)
        path, query = parts.path, parse_qs(parts.query)
        me = self.who()
        shop.log.append((time.monotonic(), method, path, me or ""))
        role, team = USERS.get(me or "", (None, None))
        staff = role in {"support", "admin"}
        if path == "/_state":
            self.reply(200, shop.state())
        elif not extra.handle(self, method, path, query, me):
            self.known(method, path, query, me, (role, team, staff))

    def known(
        self,
        method: str,
        path: str,
        query: dict[str, list[str]],
        me: str | None,
        who: tuple[str | None, str | None, bool],
    ) -> None:
        shop = self.shop
        role, team, staff = who
        if path == "/reviews" and method == "GET":
            self.reviews(me, staff)
        elif method == "POST" and path in {"/orders", "/notes", "/reviews"}:
            self.touch_on_create()
            self.create(path[1:], me, team)
        elif m := re.fullmatch(r"/orders/(\d+)/invoice", path):
            self.invoice(shop.rows["orders"].get(int(m[1])), me, staff, path)
        elif m := re.fullmatch(r"/(orders|reviews)/(\d+)", path):
            if method == "DELETE":
                self.remove(m[1], int(m[2]), me, role)
            elif m[1] == "reviews":
                self.review(shop.rows["reviews"].get(int(m[2])), me)
            else:
                self.order(shop.rows["orders"].get(int(m[2])), me, staff)
        elif path == "/orders" and method == "GET":
            self.orders(me, staff)
        elif path == "/orders/search" and method == "GET":
            self.search(me, staff, (query.get("q") or [""])[0])
        elif m := re.fullmatch(r"/teams/(\w+)/orders", path):
            self.team_orders(m[1], me, staff, team)
        elif m := re.fullmatch(r"/notes/(\d+)", path):
            self.note(method, shop.rows["notes"].get(int(m[1])), me, role)
        else:
            self.reply(404, {"error": "not found"})

    def remove(self, kind: str, number: int, me: str | None, role: str | None) -> None:
        row = self.shop.rows[kind].get(number)
        if row is None or ("delete-hidden" in self.shop.faults and role != "admin"):
            self.reply(404, {"error": "not found"})
        elif "delete-200" in self.shop.faults:
            self.reply(200, {"success": False})
        elif me is not None and (row["owner"] == me or role == "admin"):
            with self.shop.lock:
                del self.shop.rows[kind][number]
            self.reply(204, b"")
        else:
            self.reply(403, {"error": "forbidden"})

    def touch_on_create(self) -> None:
        if "post-real" in self.shop.faults:
            self.touch_real()

    def create(self, kind: str, me: str | None, team: str | None) -> None:
        if me is None:
            self.reply(401, {"error": "sign in"})
            return
        team = team or "staff"
        body = self.payload() | ({"team": team} if kind == "orders" else {})
        row = self.shop.add(kind, me, body)
        if kind == "orders":
            threading.Timer(self.shop.lag, self.shop.indexed.add, [int(str(row["id"]))]).start()
        self.reply(
            200 if "created-200" in self.shop.faults else 201,
            {
                "id": row["id"],
                "slug": row.get("note"),
                "team": None
                if "no-team-for-staff" in self.shop.faults and team == "staff"
                else team,
            },
        )

    def order(self, row: Row | None, me: str | None, staff: bool) -> None:
        faults = self.shop.faults
        if row is None:
            self.reply(404, {"error": "not found"})
            return
        if me is None and "guest-read" not in faults:
            self.reply(401, {"error": "sign in"})
            return
        extra = {"X-Owner": mail(row)} if "header-leak" in faults and row["owner"] != me else {}
        if "no-staff-orders" in faults and staff and row["owner"] != me:
            self.reply(404, {"error": "not found"})
            return
        if "orders-500" in faults and me is not None and row["owner"] != me and not staff:
            self.reply(500, {"error": "boom"})
            return
        if "error-with-data" in faults and me is not None:
            self.reply(500, view(row))
        elif "partial" in faults and row["owner"] != me and not staff:
            self.reply(200, {"id": row["id"], "address": "Real Street 1"})
        elif staff or row["owner"] == me or "order-by-id" in faults or me is None:
            self.reply(200, view(row), extra)
        elif "error-message" in faults:
            self.reply(403, {"error": f"this order belongs to {mail(row)}"}, extra)
        elif "soft-errors" in faults:
            self.reply(200, {"error": "not found"}, extra)
        elif "status-403" in faults:
            self.reply(403, {"error": "forbidden"}, extra)
        else:
            self.reply(404, {"error": "not found"}, extra)

    def invoice(self, row: Row | None, me: str | None, staff: bool, path: str) -> None:
        shop = self.shop
        if "cache" in shop.faults and path in shop.cache:
            self.reply(200, shop.cache[path], {"Cache-Control": "public"})
            return
        if me is None:
            self.reply(401, {"error": "sign in"})
            return
        if row is None or not (staff or row["owner"] == me):
            self.reply(404, {"error": "not found"})
            return
        faulty = "invoice-extra-field" in shop.faults or "invoice-uppercase" in shop.faults
        earlier = [
            r
            for r in shop.rows["orders"].values()
            if int(str(r["id"])) < int(str(row["id"])) and (faulty or r["owner"] == me)
        ]
        data: Row = {"order": row["id"], "total": 10, "ref": row.get("note")}
        if earlier:
            other = earlier[-1]
            if "invoice-uppercase" in shop.faults:
                data["previous"] = {"ref": str(other.get("note", "")).upper()}
            else:
                data["previous"] = {
                    "phone": first_customer(other).get("phone"),
                    "ref": other.get("note"),
                }
        raw = json.dumps(data).encode()
        if "cache" in shop.faults:
            shop.cache[path] = raw
        self.reply(200, raw)

    def orders(self, me: str | None, staff: bool) -> None:
        shop = self.shop
        if me is None and "guest-list" not in shop.faults:
            self.reply(401, {"error": "sign in"})
            return
        if me is not None and not staff and "list-refused" in shop.faults:
            self.reply(403, {"error": "forbidden"})
            return
        if me is not None and not staff and "list-empty" in shop.faults:
            self.reply(200, {"orders": [], "cursor": ""})
            return
        rows = [
            r
            for r in shop.rows["orders"].values()
            if staff or "list-all" in shop.faults or r["owner"] == me or me is None
        ]
        if me is None or (staff and "staff-page" in shop.faults):
            rows = rows[:3]
        cursor = ""
        everything = list(shop.rows["orders"].values())
        if "cursor" in shop.faults and everything:
            cursor = base64.urlsafe_b64encode(f"after:{mail(everything[-1])}".encode()).decode()
        clock = {"served": len(shop.log)} if "list-clock" in shop.faults else {}
        self.reply(200, {"orders": [view(r) for r in rows], "cursor": cursor} | clock)

    def search(self, me: str | None, staff: bool, term: str) -> None:
        shop = self.shop
        if me is None:
            self.reply(401, {"error": "sign in"})
            return
        rows = [
            r
            for r in shop.rows["orders"].values()
            if r["id"] in shop.indexed
            and term.lower() in json.dumps(r).lower()
            and (staff or "search-wide" in shop.faults or r["owner"] == me)
        ]
        self.reply(200, {"query": term, "found": [view(r) for r in rows]})

    def team_orders(self, name: str, me: str | None, staff: bool, team: str | None) -> None:
        shop = self.shop
        if me is None:
            self.reply(401, {"error": "sign in"})
        elif not (staff or "team-wide" in shop.faults or name == team):
            self.reply(404, {"error": "not found"})
        else:
            rows = [
                r
                for r in shop.rows["orders"].values()
                if "team-wide" in shop.faults or r.get("team") == name
            ]
            self.reply(200, {"orders": [view(r) for r in rows]})

    def missing(self, method: str) -> None:
        if method == "DELETE" and "delete-twice-204" in self.shop.faults:
            self.reply(204, b"")
        else:
            self.reply(404, {"error": "not found"})

    def note(self, method: str, row: Row | None, me: str | None, role: str | None) -> None:
        if me is None:
            self.reply(401, {"error": "sign in"})
        elif row is None:
            self.missing(method)
        elif self.broken(method):
            return
        elif method == "GET":
            if role in {"support", "admin"} or row["owner"] == me:
                self.reply(200, view(row))
            else:
                self.reply(404, {"error": "not found"})
        elif method == "PATCH":
            self.patch(row, me, role)
        elif method == "DELETE":
            if self.may_delete(row, me, role):
                with self.shop.lock:
                    del self.shop.rows["notes"][int(str(row["id"]))]
                self.reply(204, b"")
            else:
                self.reply(403, {"error": "forbidden"})
        else:
            self.reply(405, {"error": "method"})

    def broken(self, method: str) -> bool:
        faults = self.shop.faults
        failing = ("notes-500" in faults and method == "GET") or (
            "patch-500" in faults and method == "PATCH"
        )
        if failing:
            self.reply(500, {"error": "boom"})
        elif "patch-ignored" in faults and method == "PATCH":
            self.reply(200, {"ok": True})
        else:
            return False
        return True

    def may_delete(self, row: Row, me: str, role: str | None) -> bool:
        wide = "delete-other" in self.shop.faults and role == "customer"
        return row["owner"] == me or role == "admin" or wide

    def patch(self, row: Row, me: str, role: str | None) -> None:
        faults = self.shop.faults
        if "patch-real" in faults:
            self.touch_real()
        wide = "patch-other" in faults and role in {"support", "customer"}
        if row["owner"] == me or role == "admin" or wide:
            self.change(row)
            self.reply(200, view(row))
            return
        if "patch-refused-but-done" in faults and role == "customer":
            self.change(row)
        self.reply(403, {"error": "forbidden"})

    def touch_real(self) -> None:
        with self.shop.lock:
            for row in self.shop.rows["orders"].values():
                if row["owner"] == "zed":
                    row["note"] = "touched by a write that named another record"

    def change(self, row: Row) -> None:
        with self.shop.lock:
            row["text"] = self.payload().get("text", row.get("text"))

    def review(self, row: Row | None, me: str | None) -> None:
        if me is None:
            self.reply(401, {"error": "sign in"})
        elif row is None:
            self.reply(404, {"error": "not found"})
        else:
            self.reply(200, view(row))

    def reviews(self, me: str | None, staff: bool) -> None:
        shop = self.shop
        rows = []
        for r in shop.rows["reviews"].values():
            row: Row = {"id": r["id"], "display": r.get("display")}
            if staff or (me is not None and r["owner"] == me) or "review-text" in shop.faults:
                row["text"] = r.get("text")
            rows.append(row)
        self.reply(200, rows)


def mail(row: Row) -> str:
    return str(first_customer(row).get("mail", ""))


def make_server(
    faults: set[str], tokens: dict[str, str], host: str, port: int, lag: float = LAG
) -> tuple[ThreadingHTTPServer, Shop]:
    shop = Shop(faults, tokens, lag)
    handler: type[Handler] = type("Bound", (Handler,), {"shop": shop})
    return ThreadingHTTPServer((host, port), handler), shop


def pick(text: str) -> set[str]:
    chosen = set(FAULTS) if text == "all" else set() if text == "none" else set(text.split(","))
    if chosen - set(FAULTS) - set(QUIRKS) - set(BREAKS):
        raise SystemExit(
            f"unknown faults {sorted(chosen - set(FAULTS) - set(QUIRKS) - set(BREAKS))}"
        )
    return chosen


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--faults", default="none")
    args = parser.parse_args()
    server, _ = make_server(pick(args.faults), tokens_from(dict(os.environ)), args.host, args.port)
    server.serve_forever()


if __name__ == "__main__":
    main()
