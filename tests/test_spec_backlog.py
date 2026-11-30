"""Rules written into the shared spec as pure functions (spec 0.28.0). No change in behavior: each test checks the
pure function against what the app already did (the old SQL, the browser code in static/index.html)."""
import json
import os
import random
import sys
import tempfile
import unittest

TMP = tempfile.mkdtemp()
os.environ.setdefault("DB_PATH", os.path.join(TMP, "jobs.db"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import app  # noqa: E402
import closures  # noqa: E402
import drafts  # noqa: E402
import insight  # noqa: E402
import listview as L  # noqa: E402
import search  # noqa: E402
import sources  # noqa: E402

with open(os.path.join(os.path.dirname(__file__), "..", "static", "index.html"), encoding="utf-8") as _f:
    HTML = _f.read()


class StatusTap(unittest.TestCase):
    def test_same_goes_back_to_new(self):
        self.assertEqual(L.status_after_tap("applied", "applied"), "")
        self.assertEqual(L.status_after_tap("", "applied"), "applied")
        self.assertEqual(L.status_after_tap(None, "interested"), "interested")
        self.assertEqual(L.status_after_tap("interested", "dismissed"), "dismissed")

    def test_index_html_rule(self):
        self.assertIn("const next = j.status===t.dataset.s ? '' : t.dataset.s;", HTML)
        self.assertIn(".actions .st[data-s=dismissed]{grid-column:1 / -1}", HTML)


class ExportCsv(unittest.TestCase):
    def test_header_quoting_crlf(self):
        out = L.export_csv([{"title": 'Director, "IT"', "company": "Acme", "notes": "line1\nline2", "extra": "x",
                             "fit": None}])
        lines = out.split("\r\n")
        self.assertEqual(lines[0], ",".join(L.EXPORT_FIELDS))
        self.assertTrue(out.endswith("\r\n"))
        self.assertIn('"Director, ""IT"""', out)
        self.assertIn('"line1\nline2"', out)
        self.assertNotIn("extra", out.splitlines()[0])

    def test_app_uses_it(self):
        app.DB_PATH = os.path.join(tempfile.mkdtemp(), "jobs.db")
        app.init_db()
        search.init(app.db, app._db_lock)
        closures.init(app.db, app._db_lock)
        self.assertEqual(app.export_csv(), L.export_csv(app.list_jobs()))


class SetupBar(unittest.TestCase):
    STEPS = [{"id": "ai", "done": True, "view": "settings", "label": "Add your Claude API key"},
             {"id": "profile", "done": False, "view": "profile", "label": "Fill in your Profile"},
             {"id": "run", "done": False, "view": "search", "label": "Run your first search"}]

    def test_bar(self):
        self.assertIsNone(L.setup_bar(self.STEPS, "jobs"))
        self.assertIsNone(L.setup_bar([dict(s, done=True) for s in self.STEPS], "search"))
        b = L.setup_bar(self.STEPS, "profile")
        self.assertEqual(b["done"], "1 of 3 done.")
        self.assertEqual(b["next"]["id"], "profile")
        self.assertTrue(b["this_page"])
        self.assertFalse(L.setup_bar(self.STEPS, "search")["this_page"])

    def test_strings_in_index_html(self):
        self.assertIn("&larr; Back to Getting started", HTML)
        self.assertIn("${n} of ${s.steps.length} done.", HTML)
        self.assertIn("'Next: '", HTML)
        self.assertIn("</b> (this page)", HTML)
        self.assertIn("if(S.view==='jobs'){ bar.hidden = true; return; }", HTML)


class TemplateChoice(unittest.TestCase):
    def test_pick_then_saved(self):
        names = ["A.docx", "B.docx"]
        self.assertEqual(drafts.template_choice("B.docx", "A.docx", names), "B.docx")
        self.assertEqual(drafts.template_choice("Gone.docx", "A.docx", names), "A.docx")
        self.assertEqual(drafts.template_choice("", "A.docx", names), "A.docx")
        self.assertEqual(drafts.template_choice("", None, []), "")
        self.assertEqual(drafts.template_choice("", "Old.docx", names), "Old.docx")   # as saved


class Preview(unittest.TestCase):
    def test_counts_and_cap(self):
        old = sources.Context({"title_include": "director"}, {})
        new = sources.Context({"title_include": "director\nmanager"}, {})
        rows = [["Acme careers", f"Manager {i}", "title", ""] for i in range(10)] + \
               [["USAJOBS", "Manager X", "title", ""], ["Acme careers", "Director of IT", "kept", ""],
                ["JSearch", "director of it", "kept", ""]]
        p = insight.preview_from("2026-11-30T06:00:00", rows, old, new)
        self.assertEqual((p["before"], p["after"]), (1, 11))
        self.assertEqual(len(p["gained"]), insight.PREVIEW_MAX_EXAMPLES)
        self.assertEqual(p["gained"][0], "Manager 0 (Acme careers)")
        self.assertIsNone(insight.preview_from("x", [["A", "Clerk", "title", ""]], old, new))


class NationwideNote(unittest.TestCase):
    def test_text(self):
        self.assertEqual(sources.NOTE_NATIONWIDE.format(n=2), " 2 nationwide posting(s) kept — relocation required.")


def _old_summary(conn):
    """closures.summary before it became summary_from (the SQL it ran), kept as the oracle."""
    by = dict(conn.execute("SELECT detected_by, COUNT(*) FROM closures WHERE reopened_on='' GROUP BY detected_by").fetchall())
    reposts = conn.execute("SELECT COUNT(*) FROM closures WHERE reopened_on!=''").fetchone()[0]
    names = dict(conn.execute("SELECT lower(company), MAX(company) FROM closures GROUP BY lower(company)").fetchall())
    reasons = {}
    for (rs,) in conn.execute("SELECT reasons FROM passes"):
        for r in json.loads(rs or "[]"):
            reasons[r] = reasons.get(r, 0) + 1
    rows = conn.execute("SELECT lower(company), days_up FROM closures WHERE reopened_on='' AND days_up IS NOT NULL").fetchall()
    speed = closures.speed_from(rows)
    top = sorted(([names.get(c, c), s["n"], s["median"]] for c, s in speed.items() if s["n"] >= closures.MIN_CLOSURES),
                 key=lambda x: x[2])
    return {"by": by, "reposts": reposts, "employers": top[:15], "reasons": reasons,
            "min_closures": closures.MIN_CLOSURES, "fast_days": closures.FAST_DAYS}


class ClosuresSummary(unittest.TestCase):
    def test_same_as_old_sql(self):
        rnd = random.Random(7)
        for _ in range(30):
            app.DB_PATH = os.path.join(tempfile.mkdtemp(), "jobs.db")
            app.init_db()
            search.init(app.db, app._db_lock)
            closures.init(app.db, app._db_lock)
            cos = ["Acme", "ACME", "acme", "Beta Co", "Gamma", "Delta", "Épsilon", "épsilon", None]
            with app.db() as c:
                for _ in range(rnd.randint(0, 120)):
                    c.execute("INSERT INTO closures (company, detected_by, days_up, reopened_on) VALUES (?,?,?,?)",
                              (rnd.choice(cos), rnd.choice(["employer", "usajobs", "link", "you", "", None]),
                               rnd.choice([None, 0, 1, 3, 4, 7, 12, 30]), rnd.choice(["", "", "", "2026-11-20", None])))
                for _ in range(rnd.randint(0, 10)):
                    c.execute("INSERT INTO passes (job_key, reasons) VALUES (?,?)",
                              ("k", json.dumps(rnd.sample(list(closures.REASONS) + ["junk"], rnd.randint(0, 3)))))
                old = _old_summary(c)
            new = closures.summary()
            self.assertEqual(json.dumps(new), json.dumps(old))


if __name__ == "__main__":
    unittest.main()
