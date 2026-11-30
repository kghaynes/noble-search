"""Spec 0.29.0: the CSV formula guard (the Apple app's rule, adopted here) and the disability hiring path as an
explicit choice. Run: python3 -m unittest discover -s tests"""
import os
import sys
import tempfile
import unittest
from datetime import date

TMP = tempfile.mkdtemp()
os.environ.setdefault("DB_PATH", os.path.join(TMP, "jobs.db"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import apply  # noqa: E402
import fit  # noqa: E402
import listview as L  # noqa: E402
import military as M  # noqa: E402
import profile_store as ps  # noqa: E402
import resume  # noqa: E402
import sources  # noqa: E402
import suggest  # noqa: E402

with open(os.path.join(os.path.dirname(__file__), "..", "static", "index.html"), encoding="utf-8") as _f:
    HTML = _f.read()
T = date(2026, 11, 25)


class FormulaGuard(unittest.TestCase):
    def test_triggers_always_guarded(self):
        for c in ("=", "@", "\t", "\r"):
            for col in ("title", "notes"):
                self.assertEqual(L.guard_formula(c + "SUM(A1)", col), "'" + c + "SUM(A1)", (c, col))

    def test_sign_guarded_unless_plain_number(self):
        for v in ("-Senior", "+SUM(A1)", "-1+2", "- 5", "-5 x", "-0X1", "-nan(abc)", "-1_000", "-５"):
            self.assertEqual(L.guard_formula(v, "title"), "'" + v, v)
        for v in ("-5", "+3.2", "-.5", "-5.", "-1e5", "+1E-05", "-0x1p3", "-inf", "+Infinity", "-NaN", "-snan(0x1)",
                  "-5 ", "-5\t", "-5 ", "-5​", "-5\u0000x", "-", "+"):
            self.assertEqual(L.guard_formula(v, "title"), v, repr(v))

    def test_notes_keep_signs(self):
        self.assertEqual(L.guard_formula("- called the recruiter", "notes"), "- called the recruiter")
        self.assertEqual(L.guard_formula("+1 321 555 0100", "notes"), "+1 321 555 0100")
        self.assertEqual(L.guard_formula("=HYPERLINK(1)", "notes"), "'=HYPERLINK(1)")

    def test_empty_none_and_numbers(self):
        self.assertEqual(L.guard_formula("", "title"), "")
        self.assertEqual(L.guard_formula(None, "title"), "")
        self.assertEqual(L.guard_formula(-5, "title"), "-5")
        self.assertEqual(L.guard_formula("Director", "title"), "Director")

    def test_export_guards_cells_not_header(self):
        out = L.export_csv([{"title": '=HYPERLINK("http://x","y")', "company": "-Acme, Inc", "salary": "-5",
                             "notes": "- note", "fit": None}])
        head, row, end = out.split("\r\n")
        self.assertEqual(head, ",".join(L.EXPORT_FIELDS))
        self.assertEqual(end, "")
        self.assertIn('"\'=HYPERLINK(""http://x"",""y"")"', row)
        self.assertIn('"\'-Acme, Inc"', row)
        self.assertIn(",-5,", row)
        self.assertTrue(row.startswith(",- note,"))


class DisabilityPath(unittest.TestCase):
    def paths(self, **p):
        return M.derive({"mil_status": "retired", **p}, T)["hiring_paths"]

    def test_needs_both(self):
        self.assertEqual(self.paths(), ["vet"])
        self.assertEqual(self.paths(disability_30="true"), ["vet"])        # rating alone: no longer sent
        self.assertEqual(self.paths(disability_path="true"), ["vet"])      # choice without the rating
        self.assertEqual(self.paths(disability_30="true", disability_path="true"), ["vet", "disability"])
        self.assertEqual(self.paths(disability_30="1", disability_path="ON"), ["vet", "disability"])
        self.assertEqual(self.paths(disability_30="true", disability_path=""), ["vet"])
        self.assertEqual(self.paths(disability_30="true", disability_path="false"), ["vet"])

    def test_search_context_follows(self):
        class Ctx:
            home_city, radius, allow_local, allow_remote = "Melbourne, FL", 35, True, False
        for chosen, want in (("", "vet"), ("true", "vet;disability")):
            Ctx.hiring_paths = M.derive({"mil_status": "retired", "disability_30": "true", "disability_path": chosen}, T)["hiring_paths"]
            qs, _ = sources.usajobs_queries({}, Ctx())
            self.assertEqual({q.get("_hiring_path") for q in qs if q.get("_hiring_path")}, {want})

    def test_profile_field_default_off_and_saved(self):
        self.assertEqual(ps.PROFILE_DEFAULTS["disability_path"], "")
        old = ps.PROFILE_JSON
        try:
            ps.PROFILE_JSON = os.path.join(tempfile.mkdtemp(), "profile.json")
            self.assertEqual(ps.get_profile()["disability_path"], "")
            self.assertEqual(ps.save_profile({"disability_30": "true", "disability_path": "true"})["disability_path"], "true")
        finally:
            ps.PROFILE_JSON = old

    def test_federal_fields(self):
        self.assertEqual(M.FEDERAL_FIELDS, ("vet_preference", "disability_30", "disability_path"))
        for k in M.FEDERAL_FIELDS:
            self.assertIn(k, ps.PROFILE_DEFAULTS)

    def test_never_in_any_prompt(self):
        p = {"full_name": "A. Vet", "home_location": "Melbourne, FL", "mil_branch": "U.S. Army", "mil_rank": "Colonel (O-6)",
             "mil_status": "retired", "vet_preference": "10", "disability_30": "true", "disability_path": "true",
             "levels": "Director", "lanes": "IT", "work_modes": "Remote"}
        job = {"title": "CIO", "company": "Acme", "location": "Remote", "work_mode": "Remote"}
        texts = {"fit": fit.system_prompt(p, "", []),
                 "resume": "\n".join(resume.build_resume_prompt(p, "", [], job, "Lead IT.")),
                 "application": "\n".join(apply.build_app_prompt(p, "", [], job, "Lead IT.", [])),
                 "towns": "\n".join(suggest.towns_prompt(p)), "agencies": "\n".join(suggest.agencies_prompt(p)),
                 "titles": "\n".join(suggest.titles_prompt(p, "")), "searches": "\n".join(suggest.searches_prompt(p, ""))}
        for kind, text in texts.items():
            self.assertNotIn("disab", text.lower(), kind)
            self.assertNotIn("disability_path", text, kind)

    def test_index_html(self):
        self.assertIn('data-pf="disability_path"', HTML)
        self.assertIn(M.DISABILITY_PATH_TEXT["label"], HTML)
        self.assertIn(M.DISABILITY_PATH_TEXT["help"], HTML)
        self.assertIn("${isOn(d.profile.disability_30)?'':'disabled'}", HTML)
        self.assertIn("c.disabled = !isOn(e.target.value)", HTML)
        self.assertIn("el.type==='checkbox' ? (el.checked ? 'true' : '') : el.value", HTML)
        self.assertIn("function isOn(v){ return ['1','true','yes','on'].includes(", HTML)
        self.assertEqual(M.TRUE_VALUES, ("1", "true", "yes", "on"))


if __name__ == "__main__":
    unittest.main()
