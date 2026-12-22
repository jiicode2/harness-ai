import unittest
from datetime import datetime, timezone

from services.orders.app import create_app
from shared.bus import InMemoryBus

NOON = datetime(2026, 6, 2, 12, 0, tzinfo=timezone.utc)
TWO_SHIRTS = {"customer_email": "ana@example.test", "sku": "TSHIRT-M", "quantity": 2}


def make():
    bus = InMemoryBus()
    numbers = iter(range(1, 100))
    return create_app(bus, clock=lambda: NOON, new_id=lambda: f"{next(numbers):04d}"), bus


class CreateOrderTest(unittest.TestCase):
    def test_an_order_is_priced_from_the_catalog(self):
        app, _bus = make()
        status, order = app.handle("POST", "/orders", TWO_SHIRTS)
        self.assertEqual(status, 201)
        self.assertEqual(order, {"id": "o-0001", "customer_email": "ana@example.test", "sku": "TSHIRT-M",
                                 "quantity": 2, "total_cents": 3980, "created_at": "2026-06-02T12:00:00+00:00",
                                 "payment_status": "paid"})

    def test_the_tote_bag_can_be_ordered(self):
        app, _bus = make()
        status, order = app.handle("POST", "/orders", {**TWO_SHIRTS, "sku": "TOTE-BAG"})
        self.assertEqual((status, order["total_cents"]), (201, 2400))

    def test_an_accepted_order_is_announced_once_with_a_stable_id(self):
        app, bus = make()
        app.handle("POST", "/orders", TWO_SHIRTS)
        events = bus.published("order.created")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["id"], "order.created:o-0001")
        self.assertEqual(events[0]["payload"], {"order_id": "o-0001", "customer_email": "ana@example.test",
                                                "sku": "TSHIRT-M", "quantity": 2, "total_cents": 3980, "payment_status": "paid"})
        self.assertEqual(events[0]["occurred_at"], "2026-06-02T12:00:00+00:00")

    def test_an_invalid_order_is_refused_and_announces_nothing(self):
        cases = {
            "no e-mail": {**TWO_SHIRTS, "customer_email": "ana"},
            "unknown article": {**TWO_SHIRTS, "sku": "UMBRELLA"},
            "zero quantity": {**TWO_SHIRTS, "quantity": 0},
            "fractional quantity": {**TWO_SHIRTS, "quantity": 1.5},
            "true is not a quantity": {**TWO_SHIRTS, "quantity": True},
            "unknown payment": {**TWO_SHIRTS, "payment": "cheque"},
            "not an object": ["TSHIRT-M"],
        }
        for name, body in cases.items():
            with self.subTest(name):
                app, bus = make()
                status, answer = app.handle("POST", "/orders", body)
                self.assertEqual((status, answer["error"]), (422, "invalid_order"))
                self.assertEqual(bus.published(), [])

    def test_every_problem_of_an_order_is_listed(self):
        app, _bus = make()
        _status, answer = app.handle("POST", "/orders", {"sku": "UMBRELLA", "quantity": 0})
        self.assertEqual(len(answer["details"]), 3)


class TransferTest(unittest.TestCase):
    def test_an_order_by_transfer_is_accepted_and_announced_before_the_money(self):
        app, bus = make()
        status, order = app.handle("POST", "/orders", {**TWO_SHIRTS, "payment": "transfer"})
        self.assertEqual((status, order["payment_status"]), (201, "awaiting_transfer"))
        self.assertEqual(bus.published("order.created")[0]["payload"]["payment_status"], "awaiting_transfer")

    def test_the_arrival_of_the_transfer_is_announced_once(self):
        app, bus = make()
        app.handle("POST", "/orders", {**TWO_SHIRTS, "payment": "transfer"})
        for _ in range(2):
            status, order = app.handle("POST", "/orders/o-0001/payment")
            self.assertEqual((status, order["payment_status"]), (200, "paid"))
        self.assertEqual([event["id"] for event in bus.published("order.paid")], ["order.paid:o-0001"])

    def test_a_transfer_for_an_unknown_order_is_404(self):
        app, _bus = make()
        self.assertEqual(app.handle("POST", "/orders/o-9999/payment"), (404, {"error": "order_not_found"}))


class ReadOrderTest(unittest.TestCase):
    def test_an_order_reads_back_as_it_was_answered(self):
        app, _bus = make()
        _status, created = app.handle("POST", "/orders", TWO_SHIRTS)
        self.assertEqual(app.handle("GET", f"/orders/{created['id']}"), (200, created))

    def test_an_unknown_order_and_an_unknown_route_are_404(self):
        app, _bus = make()
        self.assertEqual(app.handle("GET", "/orders/o-9999"), (404, {"error": "order_not_found"}))
        self.assertEqual(app.handle("DELETE", "/orders/o-0001")[0], 404)


if __name__ == "__main__":
    unittest.main()
