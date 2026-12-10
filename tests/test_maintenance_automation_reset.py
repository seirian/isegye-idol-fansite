"""Safe maintenance: only manual dispatcher can enter failed writer/control workflows."""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
MANUAL_ONLY = {
    "albums-daily.yml", "batch-manual.yml", "batch-monitoring-health.yml",
    "batch-monitoring.yml", "batch-watchdog-wakeup.yml", "batch-watchdog.yml",
    "production-lock-recovery.yml", "production.yml", "schedule-refresh.yml",
    "music-daily.yml", "playground-daily.yml", "video-catalog.yml", "history-monthly.yml",
}
RETAIN_SCHEDULE = {
    "melon-chart-capture.yml",
}

def events(name):
    content = (ROOT / ".github/workflows" / name).read_text()
    block = content.split("on:\n", 1)[1].split("permissions:", 1)[0]
    return re.findall(r"^  ([a-z_]+):", block, re.M), content

class MaintenanceAutomationReset(unittest.TestCase):
    def test_failed_writer_and_control_planes_are_manual_only(self):
        for name in MANUAL_ONLY:
            with self.subTest(workflow=name):
                triggers, source = events(name)
                self.assertEqual(triggers, ["workflow_dispatch"])
                self.assertIn("github.ref == 'refs/heads/main'", source)

    def test_independent_evidence_and_content_schedules_retained(self):
        for name in RETAIN_SCHEDULE:
            with self.subTest(workflow=name):
                triggers, _ = events(name)
                self.assertIn("schedule", triggers)
                self.assertIn("workflow_dispatch", triggers)

    def test_video_catalog_cannot_dispatch_automatic_production(self):
        _, source = events('video-catalog.yml')
        self.assertNotIn('production.yml/dispatches', source)

    def test_recovery_requires_explicit_manual_audit_confirmation(self):
        _, source = events("production-lock-recovery.yml")
        self.assertIn("allow_recovery_on_rerun:", source)
        self.assertIn("default: false", source)
        self.assertIn("environment: production", source)

if __name__ == "__main__":
    unittest.main()
