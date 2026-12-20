import unittest

from exposure.versions import version_key


class VersionTests(unittest.TestCase):
    def assert_order(self, ecosystem, *values):
        keys = [version_key(ecosystem, value) for value in values]
        self.assertTrue(all(key is not None for key in keys), values)
        for index, (first, second) in enumerate(zip(keys, keys[1:])):
            self.assertLess(first, second, values[index:index + 2])

    def assert_invalid(self, ecosystem, *values):
        for value in values:
            with self.subTest(ecosystem=ecosystem, value=value):
                self.assertIsNone(version_key(ecosystem, value))

    def test_c09_common_length_and_ascii_and_plain(self):
        self.assert_order("plain", "0.0.0", "1.9.0", "1.10.0", "999999999.0.0")
        self.assert_invalid("plain", "01.0.0", "1.0", "1.0.0.0", "1.0.0⁺", "1000000000.0.0", "1.0.0\n")
        for ecosystem in ("plain", "wren", "heron", "crane"):
            self.assert_invalid(ecosystem, "", "١.0.0", "1.0.0é", None, True, [])

    def test_c09_wren_orders_alphanumeric_before_numeric(self):
        self.assert_order(
            "wren", "1.0.0--", "1.0.0-A", "1.0.0-a", "1.0.0-a.3", "1.0.0-1", "1.0.0-2",
            "1.0.0-11", "1.0.0", "1.1.0-A",
        )
        self.assertEqual(version_key("wren", "1.0.0-a+000000000000"), version_key("wren", "1.0.0-a"))
        self.assertIsNotNone(version_key("wren", "1.0.0+" + "a" * 58))
        self.assert_invalid("wren", "1.0.0+" + "a" * 59, "1.0.0-01", "1.0.0-1000000000", "1.0.0-",
                            "1.0.0-a..b", "1.0.0+a..b", "1.0.0-a_1", "01.0.0")

    def test_c09_heron_compares_epochs_components_and_suffixes(self):
        self.assert_order(
            "heron", "1.dev9", "1.0a0", "1.0a12", "1.0b0", "1rc0", "1.0.0",
            "1.post1", "1.0.0.0.1.dev0", "1!0",
        )
        self.assertEqual(version_key("heron", "0!1.0.0.0.0"), version_key("heron", "1"))
        self.assert_invalid("heron", "01!1", "1.0.0.0.0.0", "1.a0", "1a01", "1.0RC0", "1a0.post2",
                            "1.post", "1..0", "0!01", "1!1000000000")

    def test_c09_crane_runs_terminators_and_punctuation(self):
        self.assert_order(
            "crane", "1~~", "1~", "1~a", "1", "1A", "1a", "1z", "1.", "1+", "2", "11", "1:0",
        )
        self.assert_order("crane", "1-~", "1-~1", "1", "1-2", "1-010", "1-A", "1-a", "1-.")
        self.assertEqual(version_key("crane", "0:01.0002-00"), version_key("crane", "1.2"))
        self.assertEqual(version_key("crane", "1.a"), version_key("crane", "1.a0"))
        self.assert_invalid("crane", "00:1", "a1", "1-", "1-1-2", "1:1:2", "1_2", "1.0000000000", "1-0000000000")
