import unittest
from decimal import Decimal
class CalculationContract(unittest.TestCase):
    def test_examples(self):
        self.assertEqual(Decimal('620')*Decimal('78'),Decimal('48360'))
        self.assertEqual(Decimal('315')*Decimal('78'),Decimal('24570'))
