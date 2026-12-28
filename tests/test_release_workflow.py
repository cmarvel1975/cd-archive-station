"""Release workflow ordering must keep activated installs ahead of public release."""
import unittest
from pathlib import Path


class ReleaseWorkflowTests(unittest.TestCase):
    def test_staff_portal_is_live_before_public_github_release(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/release.yml").read_text(encoding="utf-8")
        build = workflow.index("- name: Build MSI and fallback installer")
        portal = workflow.index("- name: Publish to the staff portal")
        public = workflow.index("- name: Publish release")
        self.assertLess(build, portal)
        self.assertLess(portal, public)
        self.assertIn("if: steps.exists.outputs.found == 'false'", workflow[portal:public])
        self.assertIn("if: steps.exists.outputs.found == 'false'", workflow[public:])

    def test_missing_optional_rpm_does_not_block_portal_publication(self):
        workflow = (Path(__file__).resolve().parents[1] / ".github/workflows/release.yml").read_text(encoding="utf-8")
        portal = workflow[workflow.index("- name: Publish to the staff portal"):workflow.index("- name: Publish release")]
        self.assertIn('if [ -f "$rpm" ]; then', portal)
        self.assertIn('files+=("$rpm")', portal)
        self.assertIn('"${files[@]}"', portal)


if __name__ == "__main__":
    unittest.main()
