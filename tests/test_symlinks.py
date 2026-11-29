"""
test_symlinks.py - Unit Tests for Rules and Skills loader integration.
"""

import unittest
from unittest.mock import patch
from pathlib import Path
import tempfile
import shutil
from agx.symlinks import get_system_rules, load_skills, build_skills_summary

class TestSymlinksAndSkills(unittest.TestCase):
    def setUp(self):
        self.test_dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_get_system_rules_reads_file(self):
        fake_rules = Path(self.test_dir) / "Rules.md"
        fake_rules.write_text("# Core AI Working Rules\n1. Always test code.", encoding="utf-8")

        with patch("agx.symlinks.RULES_FILE", fake_rules):
            content = get_system_rules()
            self.assertIn("Core AI Working Rules", content)
            self.assertIn("Always test code.", content)

    def test_get_system_rules_missing_fallback(self):
        fake_rules = Path(self.test_dir) / "NonExistentRules.md"
        with patch("agx.symlinks.RULES_FILE", fake_rules):
            content = get_system_rules()
            self.assertEqual(content, "No rules file found.")

    def test_load_skills_and_summary(self):
        skill_dir = Path(self.test_dir) / "test-skill"
        skill_dir.mkdir(parents=True)
        skill_md = skill_dir / "SKILL.md"
        skill_md.write_text(
            "---\nname: test-skill\ndescription: A sample skill for unit tests\n---\n# Instructions\nDo test stuff.",
            encoding="utf-8"
        )

        with patch("agx.symlinks.SKILLS_DIR", Path(self.test_dir)):
            with patch("pathlib.Path.home", return_value=Path(self.test_dir)):
                skills = load_skills()
                self.assertTrue(any(s["name"] == "test-skill" for s in skills))

                summary = build_skills_summary()
                self.assertIn("Available skills:", summary)
                self.assertIn("test-skill", summary)

    def test_dynamic_skills_router_categorization(self):
        # Create multiple skills to trigger dynamic router
        names = ["writing-plans", "agent-browser", "yahoo-finance", "frontend-design", "obsidian-markdown", "skill-a", "skill-b"]
        for n in names:
            s_dir = Path(self.test_dir) / n
            s_dir.mkdir(parents=True, exist_ok=True)
            (s_dir / "SKILL.md").write_text(f"---\nname: {n}\ndescription: Test description for {n}\n---\n# Content", encoding="utf-8")

        with patch("agx.symlinks.SKILLS_DIR", Path(self.test_dir)):
            with patch("pathlib.Path.home", return_value=Path(self.test_dir)):
                # Default query (core skills active)
                summary_def = build_skills_summary()
                self.assertIn("writing-plans", summary_def)
                self.assertIn("On-Demand Specialized Skills", summary_def)

                # Contextual query for browser
                summary_web = build_skills_summary(context_query="web sitesini tara ve linkleri topla")
                self.assertIn("agent-browser", summary_web)

                # Contextual query for finance
                summary_fin = build_skills_summary(context_query="borsa hisse fiyatlarını analiz et")
                self.assertIn("yahoo-finance", summary_fin)

if __name__ == "__main__":
    unittest.main()
