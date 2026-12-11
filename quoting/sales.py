"""Customers, sales status, sales orders and production batches.

A quote carries a sales status the fabricator can extend - Open, Awaiting
approval, Won, Closed by default. Marking it Won raises a sales order (SO00001
...) carrying the quote's bill; open orders are the live jobs, and only live
jobs are nested, one order at a time or several together as a batch.
"""

from __future__ import annotations

from datetime import datetime

from .db import DB


class SalesError(ValueError):
    pass


CUSTOMER_FIELDS = ("name", "contact", "email", "phone", "address", "status", "notes")


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


class Sales:
    def __init__(self, db: DB):
        self.db = db

    # -- customers ------------------------------------------------------------------

    def customers(self, q: str = "", status: str = "") -> list[dict]:
        sql = """SELECT c.*, (SELECT count(*) FROM quotes WHERE customer_id = c.id) AS quotes,
                 (SELECT count(*) FROM sales_orders WHERE customer_id = c.id) AS orders
                 FROM customers c WHERE 1=1"""
        args: list = []
        if q:
            sql += " AND (c.name LIKE ? OR c.contact LIKE ? OR c.email LIKE ?)"
            args += [f"%{q}%"] * 3
        if status:
            sql += " AND c.status = ?"
            args.append(status)
        rows = self.db.rows(sql + " ORDER BY c.name", args)
        for r in rows:
            r["locations"] = self.db.rows("SELECT * FROM locations WHERE customer_id = ? ORDER BY id", (r["id"],))
        return rows

    def customer(self, cid: int) -> dict:
        hit = next((c for c in self.customers() if c["id"] == int(cid)), None)
        if not hit:
            raise SalesError("No such customer.")
        return hit

    def save_customer(self, c: dict) -> dict:
        name = (c.get("name") or "").strip()
        if not name:
            raise SalesError("Enter the customer's name.")
        status = c.get("status") or "Open"
        if status not in ("Open", "Closed"):
            raise SalesError("A customer is Open or Closed.")
        vals = [name] + [(c.get(k) or "").strip() for k in ("contact", "email", "phone", "address")] \
            + [status, (c.get("notes") or "").strip()]
        with self.db.tx() as t:
            try:
                if c.get("id"):
                    t.execute("""UPDATE customers SET name=?, contact=?, email=?, phone=?, address=?,
                                 status=?, notes=?, updated=? WHERE id=?""", (*vals, _now(), int(c["id"])))
                    cid = int(c["id"])
                    t.execute("UPDATE quotes SET customer=? WHERE customer_id=?", (name, cid))
                else:
                    cid = t.execute("""INSERT INTO customers(name, contact, email, phone, address, status,
                                       notes, created, updated) VALUES(?,?,?,?,?,?,?,?,?)""",
                                    (*vals, _now(), _now())).lastrowid
            except Exception as exc:
                if "UNIQUE" in str(exc):
                    raise SalesError(f"There is already a customer called {name}.") from None
                raise
            if "locations" in c:
                t.execute("DELETE FROM locations WHERE customer_id = ?", (cid,))
                for L in c["locations"] or []:
                    label = (L.get("label") or "").strip()
                    if not label and not (L.get("address") or "").strip():
                        continue
                    t.execute("INSERT INTO locations(customer_id, label, address, contact, notes) VALUES(?,?,?,?,?)",
                              (cid, label or "Delivery", (L.get("address") or "").strip(),
                               (L.get("contact") or "").strip(), (L.get("notes") or "").strip()))
        return self.customer(cid)

    def ensure_customer(self, name: str) -> dict:
        hit = self.db.one("SELECT id FROM customers WHERE name = ?", (name.strip(),))
        return self.customer(hit["id"]) if hit else self.save_customer({"name": name})

    # -- quotes: search -------------------------------------------------------------

    def quotes(self, customer: str = "", month: str = "", status: str = "", q: str = "") -> list[dict]:
        sql, args = "SELECT * FROM quotes WHERE 1=1", []
        if customer:
            sql += " AND (customer_id = ? OR customer LIKE ?)"
            args += [customer if str(customer).isdigit() else -1, f"%{customer}%"]
        if month:
            sql += " AND month = ?"
            args.append(month)
        if status:
            sql += " AND sales_status = ?"
            args.append(status)
        if q:
            sql += " AND (number LIKE ? OR customer LIKE ? OR so_number LIKE ?)"
            args += [f"%{q}%"] * 3
        return self.db.rows(sql + " ORDER BY number DESC", args)

    # -- sales orders -----------------------------------------------------------------

    def _next_son(self) -> str:
        r = self.db.one("SELECT max(CAST(substr(son, 3) AS INTEGER)) AS n FROM sales_orders")
        return f"SO{(r['n'] or 0) + 1:05d}"

    def raise_order(self, number: str) -> dict:
        hit = self.db.one("SELECT * FROM sales_orders WHERE quote = ?", (number,))
        if hit:
            return hit
        q = self.db.one("SELECT * FROM quotes WHERE number = ?", (number,))
        if not q:
            raise SalesError(f"No quote {number}.")
        son = self._next_son()
        now = _now()
        with self.db.tx() as t:
            t.execute("""INSERT INTO sales_orders(son, quote, customer_id, customer, created, month, status,
                         total, currency) VALUES(?,?,?,?,?,?,?,?,?)""",
                      (son, number, q["customer_id"], q["customer"], now, now[:7], "Open",
                       q["total"], q["currency"]))
            t.execute("UPDATE quotes SET so_number = ? WHERE number = ?", (son, number))
        return self.db.one("SELECT * FROM sales_orders WHERE son = ?", (son,))

    def orders(self, customer: str = "", month: str = "", son: str = "", status: str = "",
               batch: str = "") -> list[dict]:
        sql = """SELECT o.*, b.name AS batch, q.steel_t, q.pieces, q.sales_status
                 FROM sales_orders o LEFT JOIN batches b ON b.id = o.batch_id
                 LEFT JOIN quotes q ON q.number = o.quote WHERE 1=1"""
        args: list = []
        if customer:
            sql += " AND (o.customer_id = ? OR o.customer LIKE ?)"
            args += [customer if str(customer).isdigit() else -1, f"%{customer}%"]
        if month:
            sql += " AND o.month = ?"
            args.append(month)
        if son:
            sql += " AND (o.son LIKE ? OR o.quote LIKE ?)"
            args += [f"%{son}%"] * 2
        if status:
            sql += " AND o.status = ?"
            args.append(status)
        if batch:
            sql += " AND o.batch_id = ?"
            args.append(int(batch))
        return self.db.rows(sql + " ORDER BY o.son DESC", args)

    def set_order(self, son: str, status: str | None = None, notes: str | None = None) -> dict:
        allowed = self.db.settings()["order_statuses"]
        if status is not None and status not in allowed:
            raise SalesError(f"An order's status is one of {', '.join(allowed)}.")
        with self.db.tx() as t:
            if status is not None:
                t.execute("UPDATE sales_orders SET status=? WHERE son=?", (status, son))
            if notes is not None:
                t.execute("UPDATE sales_orders SET notes=? WHERE son=?", (notes, son))
        hit = self.db.one("SELECT * FROM sales_orders WHERE son = ?", (son,))
        if not hit:
            raise SalesError(f"No order {son}.")
        return hit

    # -- batches --------------------------------------------------------------------

    def batches(self) -> list[dict]:
        rows = self.db.rows("SELECT * FROM batches ORDER BY id DESC")
        for b in rows:
            b["orders"] = [o["son"] for o in self.db.rows(
                "SELECT son FROM sales_orders WHERE batch_id = ? ORDER BY son", (b["id"],))]
        return rows

    def make_batch(self, name: str, sons: list[str]) -> dict:
        if not sons:
            raise SalesError("Choose the orders to put in the batch.")
        live = set(self.db.settings()["live_order_statuses"])
        found = self.db.rows(f"SELECT son, status FROM sales_orders WHERE son IN ({','.join('?' * len(sons))})", sons)
        if len(found) != len(set(sons)):
            raise SalesError("One of those orders does not exist.")
        dead = [o["son"] for o in found if o["status"] not in live]
        if dead:
            raise SalesError(f"Only live orders go into production: {', '.join(dead)} is not open.")
        with self.db.tx() as t:
            bid = t.execute("INSERT INTO batches(name, created) VALUES(?, ?)",
                            ((name or "").strip() or f"Batch {datetime.now():%d %b %H:%M}", _now())).lastrowid
            t.execute(f"UPDATE sales_orders SET batch_id = ? WHERE son IN ({','.join('?' * len(sons))})",
                      (bid, *sons))
        return next(b for b in self.batches() if b["id"] == bid)

    def release_from_batch(self, son: str) -> None:
        with self.db.tx() as t:
            t.execute("UPDATE sales_orders SET batch_id = NULL WHERE son = ?", (son,))

    # -- what nesting reads ---------------------------------------------------------

    def live_lines(self, sons: list[str] | None = None, batch: int | None = None,
                   any_status: bool = False) -> tuple[list[dict], list[str]]:
        live = self.db.settings()["live_order_statuses"]
        sql = f"SELECT son, quote FROM sales_orders WHERE status IN ({','.join('?' * len(live))})"
        args: list = list(live)
        if any_status:                  # a cut batch, shown as it was cut
            sql, args = "SELECT son, quote FROM sales_orders WHERE 1=1", []
        if batch is not None:
            sql += " AND batch_id = ?"
            args.append(int(batch))
        elif sons:
            sql += f" AND son IN ({','.join('?' * len(sons))})"
            args += sons
        else:
            raise SalesError("Choose orders or a batch to nest.")
        orders = self.db.rows(sql, args)
        if not orders:
            raise SalesError("None of those is a live order.")
        lines = []
        for o in orders:
            for r in self.db.rows("SELECT * FROM bill_lines WHERE quote = ? AND line = 'PART'", (o["quote"],)):
                lines.append({**r, "order": o["son"]})
        return lines, [o["son"] for o in orders]
