import unittest
from architect.finance import calculate_unit_economics


class FinanceTests(unittest.TestCase):
    def test_calculates_margin_cac_payback_and_break_even(self):
        result = calculate_unit_economics(
            selling_price="100", variable_cost="25", monthly_fixed_cost="750",
            customer_acquisition_cost="150", monthly_contribution_per_customer="50",
            evidence_refs={"selling_price":"price-proof", "variable_cost":"quote-proof",
                           "monthly_fixed_cost":"expense-proof",
                           "customer_acquisition_cost":"cac-proof",
                           "monthly_contribution_per_customer":"contribution-proof"},
        )
        self.assertEqual(result["gross_margin_pct"], "75.00")
        self.assertEqual(result["cac_ceiling"], "75.00")
        self.assertEqual(result["payback_months"], "3.00")
        self.assertEqual(result["break_even_units_per_month"], 10)

    def test_requires_provenance_for_each_input(self):
        with self.assertRaisesRegex(ValueError, "evidence references"):
            calculate_unit_economics(selling_price=10, variable_cost=2,
                                     monthly_fixed_cost=20, evidence_refs={})

    def test_rejects_nonfinite_and_negative_values(self):
        for value in ("NaN", "Infinity", -1, True):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    calculate_unit_economics(
                        selling_price=value, variable_cost=2, monthly_fixed_cost=20,
                        evidence_refs={"selling_price":"p", "variable_cost":"q",
                                       "monthly_fixed_cost":"f"},
                    )

    def test_negative_contribution_has_no_break_even_volume(self):
        result = calculate_unit_economics(
            selling_price=10, variable_cost=12, monthly_fixed_cost=100,
            evidence_refs={"selling_price":"p", "variable_cost":"q",
                           "monthly_fixed_cost":"f"},
        )
        self.assertEqual(result["status"], "negative_unit_contribution")
        self.assertIsNone(result["break_even_units_per_month"])


if __name__ == "__main__":
    unittest.main()
