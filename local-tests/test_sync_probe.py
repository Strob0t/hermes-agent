"""Probe test of the upstream sync workflow: the merged tree must still import.

The probe branch sync-test/clean is v0.23.4 plus the fork files of the sync. After the workflow
merged the target release, this test is the "local-tests pass" condition of the push step.
"""
import unittest


class SyncProbeTest(unittest.TestCase):
    def test_hermes_cli_imports(self):
        import hermes_cli

        self.assertTrue(hermes_cli.__file__)


if __name__ == "__main__":
    unittest.main()
