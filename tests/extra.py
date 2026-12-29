"""More ways in which an API can be odd, for the review of the first version."""

import json
import re
import threading
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tests.shop import Handler

HISTORY = 45
ODD = (
    "delete-hidden",
    "guest-list",
    "list-refused",
    "list-empty",
    "partial",
    "history-leak",
    "search-text",
    "search-wide-text",
    "error-with-data",
    "feedback-open",
    "created-200",
    "admin-open",
    "staff-page",
    "search-real",
    "delete-200",
)


def handle(
    handler: Handler, method: str, path: str, query: dict[str, list[str]], me: str | None
) -> bool:
    """True when the request was answered here."""
    shop = handler.shop
    faults = shop.faults
    role = None if me is None else handler.role_of(me)
    mine = [r for r in shop.rows["orders"].values() if r["owner"] == me]
    if method == "GET" and path in {"/health", "/products"}:
        handler.reply(200, {"status": "up"} if path == "/health" else [{"name": "tea"}])
    elif method == "GET" and path == "/me" and me is not None:
        handler.reply(200, {"name": me})
    elif method == "GET" and path == "/admin/stats":
        stats(handler, me, role)
    elif path == "/feedback" and method == "POST" and "feedback-open" in faults:
        handler.reply(201, {"id": 0})
    elif path == "/history" and method == "GET" and me is not None:
        lines = [{"by": r.get("note"), "line": n} for r in mine for n in range(HISTORY)]
        others = [r.get("note") for r in shop.rows["orders"].values() if r["owner"] != me]
        handler.reply(200, {"history": lines, "others": others if "history-leak" in faults else []})
    elif path == "/search" and method == "GET" and me is not None:
        search(handler, me, role, (query.get("q") or [""])[0])
    elif m := re.fullmatch(r"/users/([^/]+)", path):
        found = [r for r in shop.rows["orders"].values() if r.get("note") == m[1]]
        if found and (found[0]["owner"] == me or role in {"support", "admin"}):
            handler.reply(200, {"user": m[1]})
        else:
            handler.reply(404, {"error": "not found", "path": path})
    elif m := re.fullmatch(r"/orders/(\d+)/copy", path):
        copy(handler, int(m[1]), me, role)
    else:
        return more(handler, method, path, me)
    return True


def more(handler: Handler, method: str, path: str, me: str | None) -> bool:
    shop = handler.shop
    if method == "PATCH" and (m := re.fullmatch(r"/orders/(\d+)/like", path)):
        row = shop.rows["orders"].get(int(m[1]))
        handler.reply(403, {"error": "only the author", "display": (row or {}).get("note")})
    elif path == "/cart" and method == "POST" and me is not None:
        cart = shop.carts.setdefault(me, {"id": 100 + len(shop.carts), "owner": me})
        cart["note"] = handler.payload().get("note")
        handler.reply(200, cart)
    elif m := re.fullmatch(r"/cart/(\d+)", path):
        carts = [c for c in shop.carts.values() if c["id"] == int(m[1]) and c["owner"] == me]
        if not carts:
            handler.reply(404, {"error": "not found"})
        elif method == "DELETE":
            with shop.lock:
                del shop.carts[str(me)]
            handler.reply(204, b"")
        else:
            handler.reply(200, carts[0])
    else:
        return False
    return True


def stats(handler: Handler, me: str | None, role: str | None) -> None:
    if me is None:
        handler.reply(401, {"error": "sign in"})
    elif role != "admin" and "admin-open" not in handler.shop.faults:
        handler.reply(403, {"error": "forbidden"})
    else:
        handler.reply(200, {"orders": len(handler.shop.rows["orders"])})


def search(handler: Handler, me: str, role: str | None, term: str) -> None:
    shop = handler.shop
    wide = "search-wide-text" in shop.faults
    rows = [
        r
        for r in shop.rows["orders"].values()
        if r["id"] in shop.indexed
        and term.lower() in str(r.get("note", "")).lower()
        and (wide or role in {"support", "admin"} or r["owner"] == me)
    ]
    if "search-text" in shop.faults:
        pool = shop.rows["orders"].values() if wide else rows
        text = f"<h1>Results for {term}</h1>" + "".join(f"<li>{r.get('note')}" for r in pool)
        matched = any(
            term.lower() in str(r.get("note", "")).lower() for r in shop.rows["orders"].values()
        )
        if "search-real" in shop.faults and matched:
            text += "<li>real data of a customer"
        raw = text.encode()
        handler.send_response(200)
        handler.send_header("Content-Type", "text/html")
        handler.send_header("Content-Length", str(len(raw)))
        handler.end_headers()
        handler.wfile.write(raw)
    else:
        handler.reply(200, {"query": term, "results": [json.loads(json.dumps(r)) for r in rows]})


def copy(handler: Handler, number: int, me: str | None, role: str | None) -> None:
    shop = handler.shop
    row = shop.rows["orders"].get(number)
    if row is None or me is None or not (row["owner"] == me or role == "admin"):
        handler.reply(404, {"error": "not found"})
        return
    made = shop.add("orders", str(row["owner"]), {"note": row.get("note"), "items": row["items"]})
    threading.Timer(shop.lag, shop.indexed.add, [int(str(made["id"]))]).start()
    handler.reply(201, {"id": made["id"]})
