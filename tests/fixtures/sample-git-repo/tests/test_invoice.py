import unittest

from invoice import calculate_total


class CalculateTotalTests(unittest.TestCase):
    def test_calculates_line_totals(self):
        items = [
            {"quantity": 2, "unit_price": 10.5},
            {"quantity": 1, "unit_price": 4},
        ]
        self.assertEqual(calculate_total(items), 25.0)


if __name__ == "__main__":
    unittest.main()
