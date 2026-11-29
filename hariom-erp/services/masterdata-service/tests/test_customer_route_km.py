"""Customer route km (transport R3, 29 Nov 2026): one way, plant to customer, optional; same API as the other details."""
import unittest

from tests import test_customer_details as base


class RouteKmTests(unittest.TestCase):
    setUp = base.CustomerApiTests.setUp
    tearDown = base.CustomerApiTests.tearDown

    def test_route_km_saves_reads_updates_and_clears(self):
        created = self.client.post("/master/customers/", json={"customer_code": "GSM", "name": "Garden Silk Mills", "address": "Jolva, Surat",
                                                               "route_km": 135})
        self.assertEqual(created.status_code, 200, created.text)
        row = created.json()
        self.assertEqual(row["route_km"], 135.0)
        self.assertIsNone(self.client.post("/master/customers/", json={"customer_code": "X", "name": "No km"}).json()["route_km"])
        moved = self.client.put(f"/master/customers/{row['id']}", json={"route_km": "142.46"})
        self.assertEqual(moved.json()["route_km"], 142.5)
        self.assertEqual(self.client.put(f"/master/customers/{row['id']}", json={"name": "Garden Silk Mills Ltd"}).json()["route_km"], 142.5)
        bad = self.client.put(f"/master/customers/{row['id']}", json={"route_km": -4})
        self.assertEqual(bad.status_code, 422)
        self.assertIn("between 0 and 5,000 km", bad.json()["detail"])
        self.assertIsNone(self.client.put(f"/master/customers/{row['id']}", json={"route_km": None}).json()["route_km"])


if __name__ == "__main__":
    unittest.main()
