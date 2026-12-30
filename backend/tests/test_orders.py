"""Phase 4: orders, server-side totals, UPI intents and the money state machine."""
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from app.core.orders import format_paise, payment_details, total_paise, upi_uri
from app.storage import store


class TestOrderMath(unittest.TestCase):
    def test_total_is_calculated_in_integer_paise(self):
        self.assertEqual(total_paise(40, 7), 28000)
        self.assertEqual(total_paise(2.5, 70), 17500)
        self.assertEqual(total_paise(3, 10.005), 3002)

    def test_paise_formats_with_two_decimals(self):
        self.assertEqual(format_paise(28000), "280.00")
        self.assertEqual(format_paise(5), "0.05")
        self.assertEqual(format_paise(0), "0.00")

    def test_upi_uri_encodes_every_field(self):
        uri = upi_uri("seller@okaxis", "Ravi Works", 28000, "UMABC123", note="Bricks 40")
        self.assertTrue(uri.startswith("upi://pay?"))
        params = parse_qs(urlparse(uri).query)
        self.assertEqual(params["pa"], ["seller@okaxis"])
        self.assertEqual(params["pn"], ["Ravi Works"])
        self.assertEqual(params["am"], ["280.00"])
        self.assertEqual(params["cu"], ["INR"])
        self.assertEqual(params["tr"], ["UMABC123"])
        self.assertEqual(params["tn"], ["Bricks 40"])

    def test_no_vpa_means_no_upi_intent(self):
        details = payment_details({"id": "UM1", "status": "pending_payment",
                                   "total_paise": 100}, None)
        self.assertFalse(details["ready"])
        self.assertIsNone(details["upi_uri"])
        self.assertEqual(details["amount"], "1.00")


class OrdersBase(unittest.TestCase):
    def setUp(self):
        from app import main
        self.main = main
        self.client = TestClient(main.app)
        self.tmp = tempfile.TemporaryDirectory()
        self.real_data_file = store.DATA_FILE
        store.DATA_FILE = Path(self.tmp.name) / "data.json"
        self.sent = []
        self.email_patch = mock.patch.object(main, "send_email", side_effect=self._capture)
        self.email_patch.start()

    def tearDown(self):
        self.email_patch.stop()
        store.DATA_FILE = self.real_data_file
        self.tmp.cleanup()

    def _capture(self, to, subject, body):
        self.sent.append({"to": to, "subject": subject, "body": body})
        return True

    def _register(self, name, email):
        r = self.client.post("/api/auth/register", json={
            "name": name, "email": email, "password": "password123",
        })
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["token"], r.json()["user"]

    @staticmethod
    def _headers(token):
        return {"Authorization": f"Bearer {token}"}

    def _patch_me(self, token, **fields):
        r = self.client.patch("/api/auth/me", json=fields, headers=self._headers(token))
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["user"]


class TestOrderLifecycle(OrdersBase):
    def setUp(self):
        super().setUp()
        self.seller_token, self.seller = self._register("Seller", "seller@example.com")
        self.buyer_token, self.buyer = self._register("Buyer", "buyer@example.com")
        self.third_token, self.third = self._register("Third", "third@example.com")
        self._patch_me(self.seller_token, upi_id="seller@okaxis", company="Seller Works")
        listing = self.client.post("/api/listings", json={
            "material": "Bricks", "quantity": 100, "condition": "Good",
            "price_per_unit": 7, "title": "Bricks — 100",
        }, headers=self._headers(self.seller_token))
        self.assertEqual(listing.status_code, 200, listing.text)
        self.listing = listing.json()
        self.sent.clear()

    def _make_order(self, quantity=40, listing_id=None, buyer_token=None):
        buyer_token = buyer_token or self.buyer_token
        req = self.client.post("/api/requests", json={
            "listing_id": listing_id or self.listing["id"], "quantity": quantity,
        }, headers=self._headers(buyer_token))
        self.assertEqual(req.status_code, 200, req.text)
        accepted = self.client.patch(
            f"/api/requests/{req.json()['id']}", json={"status": "accepted"},
            headers=self._headers(self.seller_token),
        )
        self.assertEqual(accepted.status_code, 200, accepted.text)
        oid = accepted.json()["order_id"]
        order = self.client.get(f"/api/orders/{oid}", headers=self._headers(buyer_token))
        self.assertEqual(order.status_code, 200, order.text)
        return accepted.json(), order.json()

    def test_accepting_request_creates_payable_order_and_reserves_stock(self):
        req, order = self._make_order(quantity=40)
        self.assertTrue(req["order_id"].startswith("UM"))
        self.assertEqual(order["status"], "pending_payment")
        self.assertEqual(order["quantity"], 40)
        self.assertEqual(order["unit_price"], 7)
        self.assertEqual(order["total_paise"], 28000)
        self.assertEqual(order["currency"], "INR")
        self.assertEqual(order["payment"]["amount"], "280.00")
        self.assertEqual(order["payment"]["method"], "upi")
        self.assertEqual(order["payment"]["payee_vpa"], "seller@okaxis")
        self.assertEqual(order["payment"]["payee_name"], "Seller Works")
        self.assertTrue(order["payment"]["ready"])
        uri = order["payment"]["upi_uri"]
        params = parse_qs(urlparse(uri).query)
        self.assertEqual(params["pa"], ["seller@okaxis"])
        self.assertEqual(params["am"], ["280.00"])
        self.assertEqual(params["tr"], [order["id"]])
        self.assertEqual(order["direction"], "buyer")

        # stock is reserved the moment the seller accepts
        listing = self.client.get(f"/api/listings/{self.listing['id']}").json()
        self.assertEqual(listing["quantity"], 60)
        self.assertEqual(listing["status"], "active")

        # seller sees the same order from their side
        seller_orders = self.client.get("/api/orders",
                                        headers=self._headers(self.seller_token)).json()
        self.assertEqual([o["id"] for o in seller_orders], [order["id"]])
        self.assertEqual(seller_orders[0]["direction"], "seller")

        # a stranger sees nothing and cannot open it
        self.assertEqual(self.client.get("/api/orders",
                                         headers=self._headers(self.third_token)).json(), [])
        self.assertEqual(self.client.get(f"/api/orders/{order['id']}",
                                         headers=self._headers(self.third_token)).status_code, 403)
        self.assertEqual(self.client.get("/api/orders").status_code, 401)

        # accepting the same request again is a no-op, not a second order
        again = self.client.patch(f"/api/requests/{req['id']}", json={"status": "accepted"},
                                  headers=self._headers(self.seller_token))
        self.assertEqual(again.status_code, 200)
        all_orders = self.client.get("/api/orders", headers=self._headers(self.buyer_token)).json()
        self.assertEqual(len(all_orders), 1)

    def test_total_ignores_client_and_uses_stored_listing_price(self):
        listing = self.client.post("/api/listings", json={
            "material": "Wood", "quantity": 3, "condition": "Good",
            "price_per_unit": 12.5, "title": "Wood — 3",
        }, headers=self._headers(self.seller_token)).json()
        _, order = self._make_order(quantity=3, listing_id=listing["id"])
        self.assertEqual(order["total_paise"], 3750)
        self.assertEqual(order["payment"]["amount"], "37.50")

    def test_seller_without_upi_id_is_not_payment_ready_until_added(self):
        token, _ = self._register("New Seller", "newseller@example.com")
        listing = self.client.post("/api/listings", json={
            "material": "Wood", "quantity": 10, "price_per_unit": 5, "title": "Wood — 10",
        }, headers=self._headers(token)).json()
        req = self.client.post("/api/requests", json={
            "listing_id": listing["id"], "quantity": 10,
        }, headers=self._headers(self.buyer_token)).json()
        accepted = self.client.patch(f"/api/requests/{req['id']}", json={"status": "accepted"},
                                     headers=self._headers(token)).json()
        order = self.client.get(f"/api/orders/{accepted['order_id']}",
                                headers=self._headers(self.buyer_token)).json()
        self.assertFalse(order["payment"]["ready"])
        self.assertIsNone(order["payment"]["upi_uri"])
        self.assertEqual(order["payment"]["payee_vpa"], "")

        self._patch_me(token, upi_id="newseller@ybl")
        order = self.client.get(f"/api/orders/{accepted['order_id']}",
                                headers=self._headers(self.buyer_token)).json()
        self.assertTrue(order["payment"]["ready"])
        self.assertIn("newseller%40ybl", order["payment"]["upi_uri"])

        bad = self.client.patch("/api/auth/me", json={"upi_id": "not-a-vpa"},
                                headers=self._headers(token))
        self.assertEqual(bad.status_code, 422)

    def test_submit_payment_review_and_reference_uniqueness(self):
        _, order = self._make_order(quantity=40)
        self.sent.clear()
        paid = self.client.post(f"/api/orders/{order['id']}/pay",
                                json={"reference": " utr123456 "},
                                headers=self._headers(self.buyer_token))
        self.assertEqual(paid.status_code, 200, paid.text)
        self.assertEqual(paid.json()["status"], "payment_review")
        self.assertEqual(paid.json()["payment_reference"], "UTR123456")
        self.assertEqual([h["status"] for h in paid.json()["history"]],
                         ["pending_payment", "payment_review"])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0]["to"], "seller@example.com")
        self.assertIn("Payment submitted", self.sent[0]["subject"])
        self.assertIn("UTR123456", self.sent[0]["body"])

        # same reference again is idempotent and sends no second email
        again = self.client.post(f"/api/orders/{order['id']}/pay",
                                 json={"reference": "UTR123456"},
                                 headers=self._headers(self.buyer_token))
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json()["status"], "payment_review")
        self.assertEqual(len(self.sent), 1)

        # a different reference cannot overwrite the submitted one
        diff = self.client.post(f"/api/orders/{order['id']}/pay",
                                json={"reference": "UTR999999"},
                                headers=self._headers(self.buyer_token))
        self.assertEqual(diff.status_code, 409)
        # only the buyer can submit
        self.assertEqual(self.client.post(f"/api/orders/{order['id']}/pay",
                                          json={"reference": "UTR777777"},
                                          headers=self._headers(self.seller_token)).status_code, 403)
        # malformed references are refused
        self.assertEqual(self.client.post(f"/api/orders/{order['id']}/pay",
                                          json={"reference": "ab"},
                                          headers=self._headers(self.buyer_token)).status_code, 422)

        # the same UTR cannot pay a second order
        _, second = self._make_order(quantity=30)
        reuse = self.client.post(f"/api/orders/{second['id']}/pay",
                                 json={"reference": "UTR123456"},
                                 headers=self._headers(self.buyer_token))
        self.assertEqual(reuse.status_code, 409)
        self.assertIn("already used", reuse.json()["detail"])

    def test_approve_confirms_once_and_notifies_buyer(self):
        _, order = self._make_order(quantity=40)
        self.client.post(f"/api/orders/{order['id']}/pay",
                         json={"reference": "UTRAAAAAA"},
                         headers=self._headers(self.buyer_token))
        self.sent.clear()
        approved = self.client.post(f"/api/orders/{order['id']}/approve-payment",
                                    headers=self._headers(self.seller_token))
        self.assertEqual(approved.status_code, 200)
        self.assertEqual(approved.json()["status"], "paid")
        self.assertIsNotNone(approved.json()["paid_at"])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0]["to"], "buyer@example.com")
        self.assertIn("Payment confirmed", self.sent[0]["subject"])

        # idempotent: second approve changes nothing and emails no one
        again = self.client.post(f"/api/orders/{order['id']}/approve-payment",
                                 headers=self._headers(self.seller_token))
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.json()["status"], "paid")
        self.assertEqual(len(self.sent), 1)
        # buyer cannot approve; approving an unpaid order is a conflict
        self.assertEqual(self.client.post(f"/api/orders/{order['id']}/approve-payment",
                                          headers=self._headers(self.buyer_token)).status_code, 403)
        _, unpaid = self._make_order(quantity=20)
        self.assertEqual(self.client.post(f"/api/orders/{unpaid['id']}/approve-payment",
                                          headers=self._headers(self.seller_token)).status_code, 409)

    def test_reject_returns_to_pending_with_a_new_window(self):
        _, order = self._make_order(quantity=40)
        self.client.post(f"/api/orders/{order['id']}/pay",
                         json={"reference": "UTRBBBBBB"},
                         headers=self._headers(self.buyer_token))
        self.sent.clear()
        rejected = self.client.post(f"/api/orders/{order['id']}/reject-payment",
                                    headers=self._headers(self.seller_token))
        self.assertEqual(rejected.status_code, 200)
        body = rejected.json()
        self.assertEqual(body["status"], "pending_payment")
        self.assertIsNone(body["payment_reference"])
        self.assertEqual(body["rejected_references"], ["UTRBBBBBB"])
        self.assertIsNotNone(body["expires_at"])
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.sent[0]["to"], "buyer@example.com")
        self.assertIn("rejected", self.sent[0]["subject"])

        # buyer can submit the corrected reference afterwards
        retry = self.client.post(f"/api/orders/{order['id']}/pay",
                                 json={"reference": "UTRCCCCCC"},
                                 headers=self._headers(self.buyer_token))
        self.assertEqual(retry.status_code, 200)
        self.assertEqual(retry.json()["status"], "payment_review")
        # rejecting an order that is not in review is a conflict
        other = self._make_order(quantity=20)[1]
        self.assertEqual(self.client.post(f"/api/orders/{other['id']}/reject-payment",
                                          headers=self._headers(self.seller_token)).status_code, 409)

    def test_cancel_releases_reserved_stock_once(self):
        _, order = self._make_order(quantity=40)
        self.assertEqual(
            self.client.get(f"/api/listings/{self.listing['id']}").json()["quantity"], 60)
        cancelled = self.client.post(f"/api/orders/{order['id']}/cancel",
                                     headers=self._headers(self.buyer_token))
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cancelled.json()["status"], "cancelled")
        listing = self.client.get(f"/api/listings/{self.listing['id']}").json()
        self.assertEqual(listing["quantity"], 100)
        self.assertEqual(listing["status"], "active")

        # a second cancel is a no-op and does not add stock twice
        again = self.client.post(f"/api/orders/{order['id']}/cancel",
                                 headers=self._headers(self.buyer_token))
        self.assertEqual(again.status_code, 200)
        self.assertEqual(
            self.client.get(f"/api/listings/{self.listing['id']}").json()["quantity"], 100)

        # seller can cancel an unpaid order too; stranger cannot
        _, second = self._make_order(quantity=30)
        self.assertEqual(self.client.post(f"/api/orders/{second['id']}/cancel",
                                          headers=self._headers(self.third_token)).status_code, 403)
        self.assertEqual(self.client.post(f"/api/orders/{second['id']}/cancel",
                                          headers=self._headers(self.seller_token)).status_code, 200)
        self.assertEqual(
            self.client.get(f"/api/listings/{self.listing['id']}").json()["quantity"], 100)

        # once payment is submitted the order can no longer be cancelled
        _, third = self._make_order(quantity=25)
        self.client.post(f"/api/orders/{third['id']}/pay",
                         json={"reference": "UTRDECLINE1"},
                         headers=self._headers(self.buyer_token))
        self.assertEqual(self.client.post(f"/api/orders/{third['id']}/cancel",
                                          headers=self._headers(self.buyer_token)).status_code, 409)

    def test_expired_order_releases_stock_and_cannot_be_paid(self):
        _, order = self._make_order(quantity=40)
        db = store.load_db()
        for o in db["orders"]:
            if o["id"] == order["id"]:
                o["expires_at"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        store.save_db(db)

        orders = self.client.get("/api/orders", headers=self._headers(self.buyer_token)).json()
        mine = next(o for o in orders if o["id"] == order["id"])
        self.assertEqual(mine["status"], "expired")
        listing = self.client.get(f"/api/listings/{self.listing['id']}").json()
        self.assertEqual(listing["quantity"], 100)
        self.assertEqual(listing["status"], "active")

        late = self.client.post(f"/api/orders/{order['id']}/pay",
                                json={"reference": "UTRLATE123"},
                                headers=self._headers(self.buyer_token))
        self.assertEqual(late.status_code, 409)

    def test_refund_only_from_paid_and_restocks_once_when_asked(self):
        listing = self.client.post("/api/listings", json={
            "material": "Doors", "quantity": 4, "price_per_unit": 500, "title": "Doors — 4",
        }, headers=self._headers(self.seller_token)).json()
        _, order = self._make_order(quantity=4, listing_id=listing["id"])
        sold = self.client.get(f"/api/listings/{listing['id']}").json()
        self.assertEqual(sold["status"], "sold")
        self.assertEqual(sold["quantity"], 0)

        # cannot refund before it is paid
        self.assertEqual(self.client.post(f"/api/orders/{order['id']}/refund",
                                          json={"restock": True},
                                          headers=self._headers(self.seller_token)).status_code, 409)
        self.client.post(f"/api/orders/{order['id']}/pay",
                         json={"reference": "UTRSOLD001"},
                         headers=self._headers(self.buyer_token))
        self.client.post(f"/api/orders/{order['id']}/approve-payment",
                         headers=self._headers(self.seller_token))
        self.assertEqual(self.client.post(f"/api/orders/{order['id']}/refund",
                                          json={"restock": True},
                                          headers=self._headers(self.buyer_token)).status_code, 403)
        refunded = self.client.post(f"/api/orders/{order['id']}/refund",
                                    json={"restock": True},
                                    headers=self._headers(self.seller_token))
        self.assertEqual(refunded.status_code, 200)
        self.assertEqual(refunded.json()["status"], "refunded")
        self.assertTrue(refunded.json()["restocked"])
        restored = self.client.get(f"/api/listings/{listing['id']}").json()
        self.assertEqual(restored["status"], "active")
        self.assertEqual(restored["quantity"], 4)

        # second refund does not restock again
        again = self.client.post(f"/api/orders/{order['id']}/refund",
                                 json={"restock": True},
                                 headers=self._headers(self.seller_token))
        self.assertEqual(again.status_code, 200)
        self.assertEqual(
            self.client.get(f"/api/listings/{listing['id']}").json()["quantity"], 4)

    def test_orders_are_kept_as_records_after_listing_or_account_delete(self):
        _, order = self._make_order(quantity=40)
        self.assertEqual(self.client.delete(f"/api/listings/{self.listing['id']}",
                                            headers=self._headers(self.seller_token)).status_code, 200)
        kept = self.client.get(f"/api/orders/{order['id']}",
                               headers=self._headers(self.buyer_token))
        self.assertEqual(kept.status_code, 200)
        self.assertEqual(kept.json()["listing_title"], "Bricks — 100")

        deleted = self.client.request("DELETE", "/api/auth/me", json={"password": "password123"},
                                      headers=self._headers(self.seller_token))
        self.assertEqual(deleted.status_code, 200)
        still = self.client.get(f"/api/orders/{order['id']}",
                                headers=self._headers(self.buyer_token))
        self.assertEqual(still.status_code, 200)
        self.assertEqual(still.json()["total_paise"], 28000)

    def test_deleting_a_listing_cancels_its_unpaid_order(self):
        _, order = self._make_order(quantity=40)
        self.assertEqual(self.client.delete(f"/api/listings/{self.listing['id']}",
                                            headers=self._headers(self.seller_token)).status_code, 200)
        kept = self.client.get(f"/api/orders/{order['id']}",
                               headers=self._headers(self.buyer_token)).json()
        self.assertEqual(kept["status"], "cancelled")
        late = self.client.post(f"/api/orders/{order['id']}/pay",
                                json={"reference": "UTR453020202"},
                                headers=self._headers(self.buyer_token))
        self.assertEqual(late.status_code, 409)

    def test_deleting_buyer_account_cancels_paid_waiting_order_and_returns_stock(self):
        listing = self.client.post("/api/listings", json={
            "material": "Doors", "quantity": 4, "price_per_unit": 500, "title": "Doors — 4",
        }, headers=self._headers(self.seller_token)).json()
        _, order = self._make_order(quantity=4, listing_id=listing["id"])
        self.assertEqual(self.client.get(f"/api/listings/{listing['id']}").json()["status"], "sold")
        gone = self.client.request("DELETE", "/api/auth/me", json={"password": "password123"},
                                   headers=self._headers(self.buyer_token))
        self.assertEqual(gone.status_code, 200)
        kept = self.client.get(f"/api/orders/{order['id']}",
                               headers=self._headers(self.seller_token)).json()
        self.assertEqual(kept["status"], "cancelled")
        restored = self.client.get(f"/api/listings/{listing['id']}").json()
        self.assertEqual(restored["status"], "active")
        self.assertEqual(restored["quantity"], 4)

    def test_deleting_seller_account_cancels_the_unpaid_order(self):
        token, _ = self._register("Seller Two", "seller2@example.com")
        listing = self.client.post("/api/listings", json={
            "material": "Wood", "quantity": 10, "price_per_unit": 5, "title": "Wood — 10",
        }, headers=self._headers(token)).json()
        req = self.client.post("/api/requests", json={
            "listing_id": listing["id"], "quantity": 10,
        }, headers=self._headers(self.buyer_token)).json()
        accepted = self.client.patch(f"/api/requests/{req['id']}", json={"status": "accepted"},
                                     headers=self._headers(token)).json()
        deleted = self.client.request("DELETE", "/api/auth/me", json={"password": "password123"},
                                      headers=self._headers(token))
        self.assertEqual(deleted.status_code, 200)
        kept = self.client.get(f"/api/orders/{accepted['order_id']}",
                               headers=self._headers(self.buyer_token)).json()
        self.assertEqual(kept["status"], "cancelled")

    def test_reactivating_a_fully_sold_listing_needs_a_quantity(self):
        listing = self.client.post("/api/listings", json={
            "material": "Doors", "quantity": 4, "price_per_unit": 500, "title": "Doors — 4",
        }, headers=self._headers(self.seller_token)).json()
        self._make_order(quantity=4, listing_id=listing["id"])
        sold = self.client.get(f"/api/listings/{listing['id']}").json()
        self.assertEqual(sold["status"], "sold")
        self.assertEqual(sold["quantity"], 0)
        blank = self.client.patch(f"/api/listings/{listing['id']}", json={"status": "active"},
                                  headers=self._headers(self.seller_token))
        self.assertEqual(blank.status_code, 400)
        restored = self.client.patch(f"/api/listings/{listing['id']}",
                                     json={"status": "active", "quantity": 2},
                                     headers=self._headers(self.seller_token))
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(restored.json()["status"], "active")
        self.assertEqual(restored.json()["quantity"], 2)


if __name__ == "__main__":
    unittest.main()
