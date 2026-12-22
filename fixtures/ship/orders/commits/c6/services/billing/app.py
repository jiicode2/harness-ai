"""Billing service: issues one invoice per order, once it is paid, and announces it.

    consumes  order.created, order.paid
    publishes invoice.issued
    GET /invoices[?order_id=...]            200, {"invoices": [...]}
    GET /invoices?page=...                  200, {"invoices": [...], "next": the next page, or null}
    GET /invoices/{number}                  200, the invoice

What it answers and what it publishes is described in contracts/ (api/invoice,
events/invoice.issued); test_contract.py holds the service to it.
"""
from __future__ import annotations

import os
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Any, Callable
from urllib.parse import parse_qs, urlsplit

from services.billing.ledger import Ledger
from shared.bus import Bus, Event, connect, envelope

Response = tuple[int, dict[str, Any]]
PAGE_SIZE = 50


class BillingApp:
    def __init__(self, bus: Bus, clock: Callable[[], datetime]) -> None:
        self.bus = bus
        self.clock = clock
        self.ledger = Ledger()
        bus.subscribe("order.created", self.on_order_created)
        bus.subscribe("order.paid", self.on_order_paid)

    def on_order_created(self, event: Event) -> None:
        if event["payload"].get("payment_status") != "awaiting_transfer":
            self._invoice(event["payload"])

    def on_order_paid(self, event: Event) -> None:
        self._invoice(event["payload"])

    def _invoice(self, order: dict[str, Any]) -> None:
        invoice = self.ledger.issue(order["order_id"], order["customer_email"], order["total_cents"], self.clock())
        if invoice is None:
            return  # delivered again: this order is already invoiced
        payload = {"invoice_number": invoice.number, "order_id": invoice.order_id,
                   "customer_email": invoice.customer_email, "total_cents": invoice.total_cents,
                   "issued_at": invoice.issued_at}
        self.bus.publish(envelope("invoice.issued", f"invoice.issued:{invoice.number}", invoice.issued_at, payload))

    def handle(self, method: str, path: str, body: Any = None) -> Response:
        url = urlsplit(path)
        if method == "GET" and url.path == "/invoices":
            return self.list_invoices(parse_qs(url.query))
        if method == "GET" and url.path.startswith("/invoices/"):
            invoice = self.ledger.by_number(url.path[len("/invoices/"):])
            if invoice is None:
                return 404, {"error": "invoice_not_found"}
            return 200, asdict(invoice)
        return 404, {"error": "not_found"}

    def list_invoices(self, query: dict[str, list[str]]) -> Response:
        wanted = query.get("order_id")
        invoices = [asdict(invoice) for invoice in self.ledger.all() if not wanted or invoice.order_id in wanted]
        if "page" not in query:
            return 200, {"invoices": invoices}
        page = query["page"][0]
        if not page.isdecimal() or int(page) < 1:
            return 422, {"error": "invalid_page"}
        end = int(page) * PAGE_SIZE
        return 200, {"invoices": invoices[end - PAGE_SIZE:end], "next": int(page) + 1 if end < len(invoices) else None}


def create_app(bus: Bus, clock: Callable[[], datetime] | None = None) -> BillingApp:
    return BillingApp(bus, clock or (lambda: datetime.now(timezone.utc)))


if __name__ == "__main__":
    from shared.http import serve

    serve(create_app(connect()), int(os.environ.get("PORT", "8002")))
