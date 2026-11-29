"""Offline test for the morning summary email. Run: python3 -m unittest discover -s tests"""
import json
import os
import sys
import tempfile
import unittest

TMP = tempfile.mkdtemp()
os.environ["DB_PATH"] = os.path.join(TMP, "jobs.db")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import app  # noqa: E402
import notify  # noqa: E402

SENT = []
FAIL_587 = False


class FakeSMTP:
    def __init__(self, host, port, timeout=30, context=None):
        self.host, self.port = host, port

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def starttls(self, context=None):
        if self.port != 465 and FAIL_587:
            import smtplib
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")

    def ehlo(self):
        pass

    def login(self, user, pw):
        if pw != "good":
            import smtplib
            raise smtplib.SMTPAuthenticationError(535, b"bad")

    def send_message(self, msg):
        SENT.append(msg)


class Notify(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app.init_db(); app.drafts.init(); app.search.init(app.db, app._db_lock); notify.init(app.db, app._db_lock)
        with app.db() as c:
            for k, t, co, f, r in [("a|director it", "Director IT", "A", "High", "Ran IT for 5,000; gap: none."),
                                   ("b|vp ops", "VP Ops", "B", "Med", "COO scope; gap: commercial P&L."),
                                   ("c|cio", "CIO", "C", "Low", "gap: hands-on dev."),
                                   ("d|old", "Old", "D", "High", "x")]:
                c.execute("INSERT INTO jobs(job_key,title,company,fit,fit_reason,link,location,work_mode,posted_date) VALUES(?,?,?,?,?,?,?,?,?)",
                          (k, t, co, f, r, f"https://x/{co}", "Melbourne, FL", "On-site", "2026-09-30"))
            cur = c.execute("INSERT INTO search_runs(started,trigger,status,found,added,updated,detail,added_keys) VALUES(?,?,?,?,?,?,?,?)",
                            ("2026-10-01T09:30:00", "scheduled", "partial", 40, 3, 5,
                             json.dumps([{"name": "Jacobs", "ok": False, "errors": ["bot check"]}]),
                             json.dumps(["a|director it", "b|vp ops", "c|cio"])))
            cls.run_id = cur.lastrowid
        notify.smtplib.SMTP = FakeSMTP
        notify.smtplib.SMTP_SSL = FakeSMTP

    def cfg(self, **kw):
        return {"email_enabled": True, "smtp_host": "smtp.gmail.com", "smtp_port": 587, "smtp_user": "user@example.com",
                "smtp_password": "good", "email_to": "user@example.com", "dashboard_url": "http://localhost:8093", **kw}

    def test_summary(self):
        SENT.clear()
        subject = notify.send_for_run(self.run_id, self.cfg())
        self.assertIn("3 new — 1 High, 1 Med, 1 Low", subject)
        msg = SENT[0]
        body = msg.get_body(("plain",)).get_content()
        self.assertLess(body.index("Director IT"), body.index("VP Ops"))
        self.assertIn("Gap: Commercial P&L", body)
        self.assertIn("Jacobs (bot check)", body)
        self.assertNotIn("Old", body)
        html_part = msg.get_body(("html",)).get_content()
        self.assertIn("https://x/A", html_part)
        self.assertIn("Open your dashboard", html_part)
        self.assertIn("Today's top picks", html_part)

    def test_section_order(self):
        """Spec section 6: top picks, closing soon, also new (+ Low line), closed, sources — in text and HTML."""
        from datetime import date, timedelta
        soon = (date.today() + timedelta(days=1)).isoformat()
        with app.db() as c:
            c.execute("INSERT INTO jobs(job_key,title,company,fit,link,closing_date) VALUES(?,?,?,?,?,?)",
                      ("e|soon", "Soon Role", "E", "Med", "https://x/E", soon))
            c.execute("INSERT INTO jobs(job_key,title,company,fit,link,status) VALUES(?,?,?,?,?,?)",
                      ("f|gone", "Gone Role", "F", "High", "https://x/F", "applied"))
            c.execute("INSERT INTO jobs(job_key,title,company,fit,link) VALUES(?,?,?,?,?)",
                      ("g|new", "Unrated Role", "G", "", "https://x/G"))
            cur = c.execute("INSERT INTO search_runs(started,trigger,status,found,added,updated,detail,added_keys) VALUES(?,?,?,?,?,?,?,?)",
                            ("2026-10-02T09:30:00", "scheduled", "partial", 10, 4, 0,
                             json.dumps([{"name": "Jacobs", "ok": False, "errors": ["bot check"]},
                                         {"name": "Boards", "ok": True, "scanned": 10, "added": 4}]),
                             json.dumps(["a|director it", "b|vp ops", "c|cio", "g|new"])))
            rid = cur.lastrowid
            c.execute("INSERT INTO closures(job_key,company,title,days_up,early_days,reopened_on,run_id) VALUES(?,?,?,?,?,'',?)",
                      ("f|gone", "F", "Gone Role", 9, 0, rid))
        self.assertEqual(notify.SECTION_ORDER, ("top_picks", "closing_soon", "also_new", "closed", "sources"))
        _, text, h, _ = notify.build(notify._run(rid), self.cfg())
        marks = ["Top picks", "Closing within 7 days", "Also new", "1 Low-fit job", "Closed since the last search",
                 "New jobs by source", "Couldn't read", "Open your dashboard"]
        at = [text.index(m) for m in marks]
        self.assertEqual(at, sorted(at), text)
        hmarks = ["Today's top picks", "Closing within 7 days", "Also new", "1 Low-fit job", "Closed since the last search",
                  "New jobs by source", "Couldn't read", "Open your dashboard</a>"]
        ah = [h.index(m) for m in hmarks]
        self.assertEqual(ah, sorted(ah))

    def test_summary_sections(self):
        from datetime import date
        jobs = [{"job_key": "1", "title": "A", "company": "X", "fit": "Med", "fit_reason": "fit: ok", "posted_date": "2026-11-01"},
                {"job_key": "2", "title": "B", "company": "Y", "fit": "High", "fit_reason": "", "posted_date": "2026-11-02",
                 "link": "https://www.indeed.com/j"},
                {"job_key": "3", "title": "C", "company": "Z", "fit": "High", "fit_reason": "good", "posted_date": "2026-11-01"},
                {"job_key": "4", "title": "D", "company": "Z", "fit": "High", "status": "dismissed"}]
        soon = [{"job_key": "9", "title": "S", "company": "Q", "fit": "Low", "status": "applied", "closing_date": "2026-11-30"},
                {"job_key": "8", "title": "T", "company": "Q", "fit": "Low", "closing_date": "2026-11-30"}]
        s = notify.summary_sections(jobs, soon, [], {"detail": []}, date(2026, 11, 29), skip=("indeed.com",))
        self.assertEqual(s["order"], list(notify.SECTION_ORDER))
        self.assertEqual([p["job"]["job_key"] for p in s["top_picks"]], ["3", "2", "1"])
        self.assertEqual([(d, j["job_key"]) for d, j in s["closing_soon"]], [(1, "9")])

    def test_split_reason(self):
        self.assertEqual(notify.split_reason("Strong match: led IT for 5,000. gap: no EVM. Meets basic quals."),
                         ("Led IT for 5,000.", "No EVM."))
        self.assertEqual(notify.split_reason("Runs ops reviews; fits you."), ("Runs ops reviews; fits you.", ""))

    def test_fallback_465(self):
        global FAIL_587
        FAIL_587 = True
        try:
            self.assertEqual(notify.send_email(self.cfg(), "s", "t", "<p>h</p>"), 465)
        finally:
            FAIL_587 = False

    def test_stage_in_error(self):
        global FAIL_587
        FAIL_587 = True
        try:
            with self.assertRaises(ValueError) as cm:
                notify.send_email(self.cfg(smtp_port=2525), "s", "t", "<p>h</p>")
        finally:
            FAIL_587 = False
        self.assertIn("2525", str(cm.exception))

    def test_bad_password(self):
        with self.assertRaises(ValueError) as cm:
            notify.send_email(self.cfg(smtp_password="nope"), "s", "t", "<p>h</p>")
        self.assertIn("app password", str(cm.exception))

    def test_not_configured(self):
        with self.assertRaises(ValueError):
            notify.send_email({"smtp_host": "smtp.gmail.com"}, "s", "t", "h")


if __name__ == "__main__":
    unittest.main()
