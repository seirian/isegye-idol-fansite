import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from batch_monitor_writer_budget import MAX_PREP_SECONDS, permit


class WriterAdmissionTests(unittest.TestCase):
    def test_boundary(self):
        self.assertTrue(permit('100', 100))
        self.assertTrue(permit('100', 100 + MAX_PREP_SECONDS - 1))
        self.assertFalse(permit('100', 100 + MAX_PREP_SECONDS))
        self.assertFalse(permit('100', 10000))

    def test_bad_clocks_do_not_authorize_a_write(self):
        for start in (None, '', '-1', '1.2', ' 1', '1234567890123', '101'):
            with self.subTest(start=start):
                self.assertFalse(permit(start, 100))

    def test_gate_precedes_credentialed_writer(self):
        text = (ROOT / '.github/workflows/batch-monitoring.yml').read_text()
        self.assertIn('timeout-minutes: 30', text)
        start = text.index('echo "MONITOR_JOB_START=')
        checkout = text.index('- uses: actions/checkout@')
        gate = text.index('run: python scripts/batch_monitor_writer_budget.py')
        writer = text.index('ISEGYE_SFTP_PASSWORD:')
        self.assertLess(start, checkout)
        self.assertLess(checkout, gate)
        self.assertLess(gate, writer)
        self.assertLess(writer, text.index('scripts/deploy_batch_monitor.py --refresh-only'))


if __name__ == '__main__':
    unittest.main()
