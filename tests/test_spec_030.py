"""Spec 0.30.0: the Veterans' preference help text, the same words in both apps.
Run: python3 -m unittest discover -s tests"""
import os
import sys
import tempfile
import unittest

TMP = tempfile.mkdtemp()
os.environ.setdefault("DB_PATH", os.path.join(TMP, "jobs.db"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import apply  # noqa: E402
import fit  # noqa: E402
import military as M  # noqa: E402
import resume  # noqa: E402

with open(os.path.join(os.path.dirname(__file__), "..", "static", "index.html"), encoding="utf-8") as _f:
    HTML = _f.read()


class VetPreferenceHelp(unittest.TestCase):
    def test_page_shows_the_constant_under_the_field(self):
        field = HTML.index("${sel('vet_preference',\"Veterans' preference\"")
        hint = HTML.index(M.VET_PREFERENCE_HELP)
        self.assertLess(field, hint)
        self.assertLess(hint, HTML.index("${sel('disability_30'"))

    def test_wording(self):
        h = M.VET_PREFERENCE_HELP
        for must in ("5-point", "10-point", "Purple Heart", "DD-214", "SF-15", "If unsure, leave it at None.",
                     "Never sent to the AI"):
            self.assertIn(must, h)
        self.assertNotIn("—", h)   # no em dashes in UI text
        for ch in "<>&`$":
            self.assertNotIn(ch, h)     # typed into the page as is: nothing HTML or the template would change

    def test_field_still_never_in_a_prompt(self):
        p = {"full_name": "Pat Doe", "mil_branch": "Army", "mil_rank": "Captain (O-3)", "mil_status": "separated",
             "vet_preference": "10", "levels": "Manager", "lanes": "IT", "work_modes": "Remote"}
        job = {"title": "IT Manager", "company": "Acme", "location": "Remote", "work_mode": "Remote"}
        for text in (fit.system_prompt(p, "", []), "\n".join(resume.build_resume_prompt(p, "", [], job, "Lead IT.")),
                     "\n".join(apply.build_app_prompt(p, "", [], job, "Lead IT.", []))):
            self.assertNotIn("preference", text.lower())
            self.assertNotIn(M.VET_PREFERENCE_HELP[:40], text)


if __name__ == "__main__":
    unittest.main()
