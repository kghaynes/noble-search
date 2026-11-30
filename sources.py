"""Job readers that run on this server — no cloud service needed.

Each reader pulls openings straight from an employer's own hiring system
(Workday, Greenhouse, Lever, Ashby, SmartRecruiters, BambooHR, Eightfold, iCIMS, or a
career site's sitemap) or from the USAJOBS API, then keeps only postings that:
  * match the title rules (level words such as Director / VP / Chief), and
  * are near home (a listed town) or remote, and
  * were posted within the age window.
Stdlib only.
"""
import html
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/140.0 Safari/537.36")
PAUSE = 0.25  # seconds between requests to the same site

# --------------------------------------------------------------------------- defaults
DEFAULT_TITLE_INCLUDE = """director
vice president
\\bvp\\b
\\bsvp\\b|\\bevp\\b
\\bchief\\b
head of
\\bcio\\b|\\bciso\\b|\\bcto\\b|\\bcoo\\b
general manager
senior manager|sr\\.? manager|sr\\.? mgr
manager (3|4|5|iii|iv)\\b
\\bl[5-7]\\b
principal,|principal (program|project|it|capture)
deputy
executive officer"""

TITLE_PRESETS = {
    "executive": ("Executive & senior leadership", DEFAULT_TITLE_INCLUDE),
    "manager": ("Manager & senior professional", """manager
director
\\blead\\b
principal
senior
\\bsr\\b
supervisor
chief
head of
program manager|project manager"""),
    "all": ("Any title (use with care — many results)", "*"),
}

# Seniority levels people can pick ("all" is the "Require a seniority word" switch turned off).
SENIORITY_LEVELS = [k for k in TITLE_PRESETS if k != "all"]
DEFAULT_LEVEL = "executive"


def _split_alternatives(line):
    """Split a pattern line at its top-level '|' (not inside parentheses or after a backslash)."""
    parts, cur, depth, i = [], "", 0, 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and i + 1 < len(line):
            cur += line[i:i + 2]
            i += 2
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "|" and depth == 0:
            parts.append(cur)
            cur = ""
            i += 1
            continue
        cur += ch
        i += 1
    parts.append(cur)
    return [p.strip() for p in parts]


def _plain_alternative(alt):
    """'\\bvp\\b' -> 'vp', 'senior manager' -> 'senior manager'; None if it needs pattern characters."""
    exact = alt.startswith("\\b") and alt.endswith("\\b")
    word = alt[2:-2] if exact else alt
    if not re.fullmatch(r"[a-z0-9]+(?: [a-z0-9]+)*", word):
        return None
    if exact and len(word) > 3:
        return None   # a plain word this long would also match endings ("chief" -> "chiefs"), so keep it exact
    return word


def readable_lines(text):
    """A title list as people read it: one plain word or phrase per line. '\\bcio\\b|\\bcto\\b' becomes
    'cio' and 'cto'; lines that still need pattern characters ('sr\\.? manager') are kept as they are.
    Keeps and drops the same titles as the original list (tests/test_seniority.py checks this)."""
    out = []
    for line in str(text or "").splitlines():
        s = line.strip()
        if not s:
            continue
        if not PATTERN_CHARS.search(s):
            out.append(s)
            continue
        alts = _split_alternatives(s)
        plain = [_plain_alternative(a) for a in alts]
        if any(p is None and not PATTERN_CHARS.search(a) for p, a in zip(plain, alts)):
            out.append(s)          # a piece like "principal," only works inside the whole pattern
            continue
        out += [p if p is not None else a for p, a in zip(plain, alts)]
    return "\n".join(out)


def _list_key(text):
    return [l.strip().lower() for l in str(text or "").splitlines() if l.strip() and not l.strip().startswith("#")]


def same_list(a, b):
    """True when two title lists hold the same lines (ignoring blank lines, case and spacing)."""
    return _list_key(a) == _list_key(b)


def preset_for(text):
    """The level whose default list this text is (raw or readable form), else None."""
    for k, (_, inc) in TITLE_PRESETS.items():
        if same_list(text, inc) or same_list(text, readable_lines(inc)):
            return k
    return None


def migrate_title_include(text):
    """Settings from before the seniority switch: one 'title_include' list -> switch, level, per-level edits.
    Behavior stays exactly the same."""
    text = str(text or "")
    if not text.strip():
        return {"title_seniority_on": True, "title_level": DEFAULT_LEVEL, "title_include_by_level": {}}
    if any(l.strip() == "*" for l in text.splitlines()):
        return {"title_seniority_on": False, "title_level": DEFAULT_LEVEL, "title_include_by_level": {}}
    k = preset_for(text)
    if k:
        return {"title_seniority_on": True, "title_level": k, "title_include_by_level": {}}
    return {"title_seniority_on": True, "title_level": DEFAULT_LEVEL, "title_include_by_level": {DEFAULT_LEVEL: text}}


def effective_include(cfg):
    """The title list searches use. Switch off -> '*' (any title). Otherwise the level's edited list if it has
    one, else that level's default list exactly. Configs from before the switch use their 'title_include'."""
    cfg = cfg or {}
    if not any(k in cfg for k in ("title_seniority_on", "title_level", "title_include_by_level")):
        return cfg.get("title_include") or DEFAULT_TITLE_INCLUDE
    if cfg.get("title_seniority_on") is False:
        return "*"
    level = cfg.get("title_level") if cfg.get("title_level") in SENIORITY_LEVELS else DEFAULT_LEVEL
    edited = (cfg.get("title_include_by_level") or {}).get(level) or ""
    return edited if edited.strip() else TITLE_PRESETS[level][1]


INTERNAL_ONLY = re.compile(r"\binternal (candidates?|applicants?|employees?|to (the )?department)( only)?\b|\binternal only\b|\bcurrent employees only\b", re.I)

DEFAULT_TITLE_EXCLUDE = """internal (candidates|applicants|to department) only|internal only
assistant
\\bintern\\b|internship
coordinator
technician
art director|creative director|medical director|nursing|pharmacy
physician|medical officer|\\bnurse\\b|dentist|pharmacist|veterinar|psychologist|chaplain|attorney|\\blaw clerk
director of (sales|business development) - (retail|consumer)"""

DEFAULT_PLACES = ""  # filled per user ("Suggest towns" on the Search page, or typed in)

# Each user adds their own employers (Search page → "Add an employer by name").
DEFAULT_BOARDS = []

READER_LABELS = {
    "workday": "Workday", "greenhouse": "Greenhouse", "lever": "Lever", "ashby": "Ashby",
    "smartrecruiters": "SmartRecruiters", "bamboohr": "BambooHR", "eightfold": "Eightfold", "icims": "iCIMS",
    "sitemap": "Career site", "off": "Not readable",
}

STATES = {
    "AL": "alabama", "AK": "alaska", "AZ": "arizona", "AR": "arkansas", "CA": "california",
    "CO": "colorado", "CT": "connecticut", "DE": "delaware", "DC": "district of columbia",
    "FL": "florida", "GA": "georgia", "HI": "hawaii", "ID": "idaho", "IL": "illinois",
    "IN": "indiana", "IA": "iowa", "KS": "kansas", "KY": "kentucky", "LA": "louisiana",
    "ME": "maine", "MD": "maryland", "MA": "massachusetts", "MI": "michigan", "MN": "minnesota",
    "MS": "mississippi", "MO": "missouri", "MT": "montana", "NE": "nebraska", "NV": "nevada",
    "NH": "new hampshire", "NJ": "new jersey", "NM": "new mexico", "NY": "new york",
    "NC": "north carolina", "ND": "north dakota", "OH": "ohio", "OK": "oklahoma", "OR": "oregon",
    "PA": "pennsylvania", "RI": "rhode island", "SC": "south carolina", "SD": "south dakota",
    "TN": "tennessee", "TX": "texas", "UT": "utah", "VT": "vermont", "VA": "virginia",
    "WA": "washington", "WV": "west virginia", "WI": "wisconsin", "WY": "wyoming",
}
FOREIGN = re.compile(r"\b(australia|united kingdom|england|scotland|canada|india|japan|germany|france|"
                     r"mexico|singapore|poland|saudi|emirates|uae|korea|israel|italy|spain|netherlands|"
                     r"uk|philippines|brazil|norway|qatar|kuwait|bahrain|jpn|aus|gbr|can|mex|ind|deu)\b")
NORM_SPLIT = r"[-_/|~+]"
STATE_ABBR_IN_RAW = r"(,\s*|\bus[a]?\s|\bus\b\s?|^){ab}\b"   # a state abbreviation in the raw location text
REMOTE_RE = re.compile(r"\bremote\b|\btelework|\bwork from home\b|\bwfh\b|\bvirtual\b|\banywhere\b")


# --------------------------------------------------------------------------- helpers
class ReaderError(Exception):
    pass


STOP = threading.Event()   # set by "Stop search"; every reader's network calls end quickly


def http(url, data=None, headers=None, timeout=30, as_json=True, retries=2):
    if STOP.is_set():
        raise ReaderError("Stopped by you")
    body = None
    hdrs = {"User-Agent": UA, "Accept": "application/json" if as_json else "text/html,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9"}
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        hdrs["Content-Type"] = "application/json"
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=body, headers=hdrs, method="POST" if data is not None else "GET")
    last = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
            text = raw.decode("utf-8", "replace")
            time.sleep(PAUSE)
            return json.loads(text) if as_json else text
        except urllib.error.HTTPError as e:
            last = f"HTTP {e.code} from {urllib.parse.urlparse(url).netloc}"
            if e.code in (400, 401, 403, 404, 410):
                break
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = f"Can't reach {urllib.parse.urlparse(url).netloc}: {getattr(e, 'reason', e)}"
        except json.JSONDecodeError:
            last = f"{urllib.parse.urlparse(url).netloc} did not return JSON"
            break
        if attempt + 1 < retries:
            time.sleep(2)
    raise ReaderError(last)


_BLOCK = re.compile(r"</?(p|div|br|li|ul|ol|h[1-6]|tr|section)\b[^>]*>", re.I)


def html_to_text(s):
    if not s:
        return ""
    s = html.unescape(s) if "&lt;" in s[:500] else s
    s = re.sub(r"<(script|style)\b.*?</\1>", " ", s, flags=re.S | re.I)
    s = re.sub(r"<li\b[^>]*>", "\n• ", s, flags=re.I)
    s = _BLOCK.sub("\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s).replace("\xa0", " ")
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r"\n\s*\n\s*(\n\s*)+", "\n\n", s)
    return "\n".join(line.strip() for line in s.split("\n")).strip()


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def parse_date(v):
    """Return YYYY-MM-DD or '' from the many date shapes hiring systems use."""
    if v is None or v == "":
        return ""
    if isinstance(v, (int, float)):
        ts = v / 1000 if v > 1e11 else v
        return datetime.fromtimestamp(ts, timezone.utc).date().isoformat()
    s = str(v).strip()
    m = re.match(r"(\d{4})-(\d{1,2})-(\d{1,2})", s)
    if m:
        try:
            return date(int(m[1]), int(m[2]), int(m[3])).isoformat()
        except ValueError:
            return ""
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", s)                                   # 09/30/2026
    if m:
        try:
            return date(int(m[3]), int(m[1]), int(m[2])).isoformat()
        except ValueError:
            return ""
    for m in re.finditer(r"\b(\d{1,2})\s+([A-Za-z]{3})[a-z]*\.?\s+(\d{4})", s):             # 30 Sep 2026
        mi = _MONTHS.get(m[2][:3].lower())
        if mi:
            try:
                return date(int(m[3]), mi, int(m[1])).isoformat()
            except ValueError:
                pass
    for m in re.finditer(r"\b([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2}),?\s+(?:\d{1,2}:\d{2}(?::\d{2})?\s+\w+\s+)?(\d{4})", s):
        mi = _MONTHS.get(m[1][:3].lower())                                              # Sep 15, 2026 / Tue Sep 15 07:00:00 UTC 2026
        if mi:
            try:
                return date(int(m[3]), mi, int(m[2])).isoformat()
            except ValueError:
                pass
    return ""


def workday_age(posted_on):
    """'Posted Today' -> 0, 'Posted 3 Days Ago' -> 3, 'Posted 30+ Days Ago' -> None (too old / unknown)."""
    s = (posted_on or "").lower()
    if "today" in s:
        return 0
    if "yesterday" in s:
        return 1
    if "+" in s:
        return None
    m = re.search(r"(\d+)\s+day", s)
    return int(m.group(1)) if m else None


_SAL = re.compile(r"\$\s?\d{2,3}(?:,\d{3})+(?:\.\d{2})?(?:\s*(?:-|–|—|to)\s*\$?\s?\d{2,3}(?:,\d{3})+(?:\.\d{2})?)?"
                  r"|\$\s?\d{2,3}(?:\.\d)?\s?[kK]\s*(?:-|–|to)\s*\$?\s?\d{2,3}(?:\.\d)?\s?[kK]")


def find_salary(text):
    m = _SAL.search(text or "")
    return re.sub(r"\s+", " ", m.group(0)).replace(".00", "") if m else ""


def find_clearance(text):
    t = text or ""
    if re.search(r"TS\s*/\s*SCI[^.\n]{0,60}poly", t, re.I):
        return "TS/SCI with polygraph"
    if re.search(r"TS\s*/\s*SCI", t, re.I):
        return "TS/SCI"
    if re.search(r"\btop secret\b|\b(active|current)\s+TS\b|\bTS\s+clearance", t, re.I):
        return "Top Secret"
    if re.search(r"\bsecret\b[^.\n]{0,40}clearance|clearance[^.\n]{0,40}\bsecret\b", t, re.I):
        return "Secret"
    if re.search(r"public trust", t, re.I):
        return "Public Trust"
    return ""


def employment(v):
    s = str(v or "").lower()
    if "contract" in s or "temp" in s:
        return "Contract"
    if "part" in s:
        return "W2 (part-time)"
    return "W2"


# --------------------------------------------------------------------------- matching context
# ---- title words: plain words for everyone, patterns for advanced users ----------------------------
# A line with any of these characters is treated as a regular expression (advanced; old lists keep working).
PATTERN_CHARS = re.compile(r"[\\|()\[\]^$*?{}]")
# Words that commonly start compound words ("cyber" -> "cybersecurity").
PREFIX_WORDS = {"cyber", "aero", "astro", "bio", "geo", "info", "tele", "micro"}
FILLER = r"[\s,&.]+(?:(?:of|and|for|the|&)[\s,.]+)?"   # "director it" ~ "Director of IT"; "sr director" ~ "Sr. Director"


def _word_pattern(w):
    """One plain word -> pattern that also matches its plural and common endings.
    'program' ~ programs, 'operations' ~ operation, 'security' ~ securities, 'engineer' ~ engineering.
    Words of 3 letters or fewer (it, ai, vp, cio) must match exactly."""
    w = w.lower()
    e = re.escape
    if w in PREFIX_WORDS:
        return e(w) + r"\w*"
    if len(w) <= 3 or not w.isalpha():
        return e(w)
    if w.endswith("ies") and len(w) > 4:
        return e(w[:-3]) + "(?:y|ies)"
    if w.endswith("y") and w[-2] not in "aeiou":
        return e(w[:-1]) + "(?:y|ies)"
    if w.endswith(("ses", "xes", "ches", "shes")):
        w = w[:-2]
    elif w.endswith("s") and not w.endswith(("ss", "us", "is")):
        w = w[:-1]
    return e(w) + "(?:s|es|ing|ed|er|ers|ship|ships)?"


def term_pattern(line):
    """Compile one list line. Plain words -> whole-word, any-case, plural-aware match; a line with
    pattern characters (\\ | ( ) [ ] ...) -> used as a regular expression."""
    line = line.strip()
    if PATTERN_CHARS.search(line):
        try:
            return re.compile(line, re.I)
        except re.error:
            pass   # not a valid pattern: fall back to plain words
    words = re.findall(r"[a-z0-9#+]+", _norm(line))
    if not words:
        return re.compile(re.escape(line), re.I)
    return re.compile(r"(?<![a-z0-9])" + FILLER.join(_word_pattern(w) for w in words) + r"(?![a-z0-9])", re.I)


def is_pattern_line(line):
    return bool(PATTERN_CHARS.search(line or ""))


def _compile_lines(text):
    """[(original line, compiled pattern)] for every non-empty, non-comment line."""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line == "*":
            continue
        out.append((line, term_pattern(line)))
    return out


def first_match(terms, text):
    """The first list line that matches the text (normalized), else None."""
    t = _norm(text)
    for line, rx in terms:
        if rx.search(t):
            return line
    return None


def show_term(line):
    """A list line as a person would read it ('\\bit\\b' -> 'it')."""
    return re.sub(r"\\b", "", line).replace("|", " / ")


def _norm(s):
    s = urllib.parse.unquote(str(s or ""))
    return re.sub(r"\s+", " ", re.sub(NORM_SPLIT, " ", s)).strip().lower()


# ---- search plan rules (spec rules/search.json) ----
SEARCH_DEFAULT_MODES = "On-site, Hybrid, Remote"
SEARCH_LOCAL_WORDS = ("site", "hybrid", "office")
SEARCH_REMOTE_WORD = "remote"
SEARCH_NEAR_QUERY = "{phrase} in {place}"
SEARCH_REMOTE_QUERY = "{phrase} remote"
SEARCH_NO_HOME_NOTE = "Near-home searches skipped: add your home town on the Profile page."
KM_PER_MILE = 1.609344
RADIUS_KM_MIN, RADIUS_KM_MAX = 1, 500


def search_areas(profile, home=""):
    """Other places to search besides home: one per line (or ';'), trimmed, repeats and home removed (any case)."""
    seen = {home.strip().lower()} if home.strip() else set()
    out = []
    for a in re.split(r"[\n;]", str((profile or {}).get("search_areas") or "")):
        a = a.strip()
        if a and a.lower() not in seen:
            seen.add(a.lower())
            out.append(a)
    return out


def radius_km(miles):
    """Profile radius (miles) as the job board takes it (km), rounded half up; None when outside 1-500 km."""
    try:
        km = int(float(miles) * KM_PER_MILE + 0.5)
    except (TypeError, ValueError):
        return None
    return km if RADIUS_KM_MIN <= km <= RADIUS_KM_MAX else None


def home_town(profile):
    """The profile's home town as 'Town, ST' — from Home location, else from City, State. '' if neither can be read."""
    c = Context.__new__(Context)
    for k in ("home_location", "city_state"):
        v = Context._home_city(c, (profile or {}).get(k) or "")
        if v:
            return v
    return ""


class Context:
    """Title/location/age rules shared by every reader, plus per-run counters."""

    def __init__(self, cfg, profile):
        inc = effective_include(cfg)
        self.any_title = any(l.strip() == "*" for l in inc.splitlines())
        self.include = _compile_lines("\n".join(l for l in inc.splitlines() if l.strip() != "*"))
        self.exclude = _compile_lines(cfg["title_exclude"] if "title_exclude" in cfg else DEFAULT_TITLE_EXCLUDE)
        self.fields = _compile_lines(cfg.get("title_fields") or "")   # optional: title must also name the field
        self.max_age = int(cfg.get("max_age_days") or 30)
        self.today = date.today()
        modes = (str(profile.get("work_modes") or "").strip() or SEARCH_DEFAULT_MODES).lower()
        self.allow_remote = SEARCH_REMOTE_WORD in modes
        self.allow_local = any(w in modes for w in SEARCH_LOCAL_WORDS) or not self.allow_remote
        places = []
        for line in (cfg.get("local_places") or DEFAULT_PLACES).splitlines():
            line = line.strip()
            if not line:
                continue
            name, _, st = line.partition(",")
            st = st.strip().upper()[:2]
            places.append((_norm(name), st, line))
        self.home_city = home_town(profile) or (places[0][2] if places else "")
        # The home town always counts as near home, listed or not (spec section 12): it goes first.
        if self.home_city:
            name, _, st = self.home_city.partition(",")
            if not any(p[0] == _norm(name) for p in places):
                places.insert(0, (_norm(name), st.strip().upper()[:2], self.home_city))
        self.places = places
        states = [p[1] for p in places if p[1]]
        # most common state among the places; a tie goes to the one first in the list (the home town's state)
        self.home_state = max(states, key=states.count) if states else ""
        self.home_state_name = STATES.get(self.home_state, "")
        self.radius = int(profile.get("radius_miles") or 30)
        self.radius_km = radius_km(self.radius)
        # Other areas: searched like home, and a result naming one of them counts as local
        self.areas = search_areas(profile, self.home_city)
        for a in self.areas:
            name, _, st = a.partition(",")
            if _norm(name) and not any(p[0] == _norm(name) for p in self.places):
                self.places.append((_norm(name), st.strip().upper()[:2], a))
        self.detail_cap = int(cfg.get("detail_cap") or 60)
        self.max_pages = int(cfg.get("max_pages") or 150)
        # USAJOBS hiring paths beyond the public one (spec section 24): veterans, Guard/Reserve, disability
        import military
        self.hiring_paths = military.derive(profile, date.today())["hiring_paths"]
        self.log = []
        # optional record of every title checked (for "Why didn't I see this job?"); search.run turns it on
        self.recording, self.source, self.seen, self._cur, self._per_source = False, "", [], None, {}

    def _home_city(self, loc):
        """'123 Main St, Springfield, IL 62701' / 'Springfield, Illinois' / 'Springfield IL 62701' -> 'Springfield, IL'."""
        loc = re.sub(r"\s+", " ", str(loc or "")).strip()
        loc = re.sub(r",?\s*(USA|United States( of America)?|US)\.?$", "", loc, flags=re.I).strip()
        names = {v.lower(): k for k, v in STATES.items()}
        parts = [p.strip() for p in loc.split(",") if p.strip()]
        if len(parts) >= 2:
            last = re.sub(r"\s*\d{5}(-\d{4})?$", "", parts[-1]).strip()
            ab = last.upper() if last.upper() in STATES else names.get(last.lower())
            if ab:
                return f"{parts[-2]}, {ab}"
        words = re.sub(r"\s*\d{5}(-\d{4})?$", "", parts[-1] if parts else "").split()
        for n in (3, 2, 1):   # "Salt Lake City UT", "Melbourne Florida", "Charleston West Virginia"
            if len(words) > n:
                tail = " ".join(words[-n:])
                ab = tail.upper() if n == 1 and tail.upper() in STATES else names.get(tail.lower())
                if ab:
                    return f"{' '.join(words[:-n])}, {ab}"
        return ""

    def field_ok(self, title):
        """True when no field words are set, or the title names one of them."""
        return not self.fields or first_match(self.fields, title) is not None

    def explain_title(self, title, senior=False):
        """Walk the title rules. Returns {ok, reason, seniority, field, skip, internal}.
        senior=True: a senior federal grade stands in for the seniority word."""
        t = _norm(title)
        out = {"ok": False, "reason": "", "seniority": None, "field": None, "skip": None, "internal": False}
        if INTERNAL_ONLY.search(t):
            out.update(internal=True, reason="Open only to current employees")
            return out
        out["skip"] = first_match(self.exclude, title)
        if out["skip"]:
            out["reason"] = f"Skip word “{show_term(out['skip'])}” is in the title"
            return out
        if not (senior or self.any_title):
            out["seniority"] = first_match(self.include, title)
            if not out["seniority"]:
                out["reason"] = "No seniority word in the title (e.g. director, VP, head of)"
                return out
        if self.fields:
            out["field"] = first_match(self.fields, title)
            if not out["field"]:
                out["reason"] = "No field word in the title (e.g. IT, cyber, program)"
                return out
        out["ok"] = True
        out["reason"] = "Title matches your rules"
        return out

    def _record_title(self, title, ex):
        if not self.recording:
            return
        n = self._per_source.get(self.source, 0)
        if n >= 8000:   # cap per source, so a huge source can't crowd out the others
            self._cur = None
            return
        self._per_source[self.source] = n + 1
        e = {"s": self.source, "t": str(title or "")[:160], "ok": ex["ok"], "why": ex["reason"]}
        self.seen.append(e)
        self._cur = e if ex["ok"] else None

    def title_allowed(self, title):
        """Not excluded (skip list or internal-only) and in the user's field — used where a senior
        federal grade stands in for a seniority word."""
        ex = self.explain_title(title, senior=True)
        self._record_title(title, ex)
        return ex["ok"]

    def title_ok(self, title):
        ex = self.explain_title(title)
        self._record_title(title, ex)
        return ex["ok"]

    def where(self, text, remote_flag=False, loose_remote=True):
        """Return 'local', 'remote' or None for a location string."""
        w = self._where(text, remote_flag, loose_remote)
        if self._cur is not None and self.recording:
            self._cur["loc"], self._cur["w"] = str(text or "")[:120], w
        return w

    def _where(self, text, remote_flag=False, loose_remote=True):
        raw = str(text or "")
        t = _norm(raw)
        foreign = bool(FOREIGN.search(t)) and not re.search(r"\b(united states|usa|us)\b", t)
        hs = self.home_state
        home_state_hit = bool(hs) and (re.search(rf"\b{hs.lower()}\b", t) is not None or
                                       (self.home_state_name and self.home_state_name in t))
        other_state = False
        for ab, nm in STATES.items():
            if ab == hs:
                continue
            if re.search(STATE_ABBR_IN_RAW.format(ab=ab), raw) or re.search(rf"\b{nm}\b", t):
                other_state = True
                break
        if self.allow_local:
            for name, st, _ in self.places:
                if name and re.search(rf"\b{re.escape(name)}\b", t):
                    # the place's own state counts too (an area in another state, e.g. Huntsville, AL)
                    own_state = bool(st) and st in STATES and st != hs and (
                        re.search(STATE_ABBR_IN_RAW.format(ab=re.escape(st)), raw) is not None or
                        re.search(rf"\b{STATES[st]}\b", t) is not None)
                    if home_state_hit or own_state or (not other_state and not foreign):
                        return "local"
        if self.allow_remote and (remote_flag or (loose_remote and REMOTE_RE.search(t))) and not foreign:
            return "remote"
        return None

    def age_ok(self, iso):
        ok = True
        if iso:
            try:
                ok = (self.today - date.fromisoformat(iso)).days <= self.max_age
            except ValueError:
                ok = True
        if not ok and self._cur is not None and self.recording:
            self._cur["old"] = iso
        return ok


def make_row(ctx, *, company, title, location, where, link, posted, description="", salary="",
             clearance="", employment_type="W2", closing="", source="", work_mode=""):
    desc = (description or "").strip()
    return {
        "company": company.strip(), "title": re.sub(r"\s+", " ", title or "").strip(),
        "location": location.strip() if where != "remote" or location.strip() else "Remote (US)",
        "work_mode": work_mode or ("Remote" if where == "remote" else "On-site"),
        "employment_type": employment_type, "posted_date": posted or "", "closing_date": closing or "",
        "salary": salary or find_salary(desc), "clearance": clearance or find_clearance(desc),
        "sources": source, "link": link, "fit": "", "fit_reason": "", "lane": "",
        "open_status": "Open", "description": desc[:30000],
    }


def pick_location(ctx, locs):
    """From several location strings, return the local one if any, else the first."""
    for l in locs:
        if ctx.where(l, loose_remote=False) == "local":
            return l
    for l in locs:
        if REMOTE_RE.search(_norm(l)):
            return l
    return locs[0] if locs else ""


def tidy_loc(s):
    """'United States-Florida-Melbourne' / 'USA - Melbourne, FL' / 'US-FL-Melbourne' -> 'Melbourne, FL'."""
    s = (s or "").strip()
    m = re.match(r"^(?:United States|USA|US)\s*-\s*([A-Za-z .]+?)\s*-\s*([A-Za-z .'-]+)$", s)
    if m:
        st, city = m.group(1).strip(), m.group(2).strip()
        ab = next((k for k, v in STATES.items() if v == st.lower()), st.upper() if len(st) == 2 else st)
        return f"{city}, {ab}"
    m = re.match(r"^(?:United States|USA|US)\s*-\s*(.+)$", s)
    if m:
        s = m.group(1).strip()
    s = re.sub(r",\s*(US|USA|United States)$", "", s)
    return "Remote (US)" if s.lower() in ("remote", "remote us", "remote - us", "us remote") else s


# --------------------------------------------------------------------------- board detection
def detect(url):
    """Return (reader_type, params) for a careers URL."""
    u = urllib.parse.urlparse(url.strip())
    host = (u.netloc or "").lower()
    parts = [p for p in u.path.split("/") if p]
    qs = urllib.parse.parse_qs(u.query)
    if host.endswith(".myworkdayjobs.com"):
        tenant = host.split(".")[0]
        site = next((p for p in parts if not re.match(r"^[a-z]{2}-[A-Z]{2}$", p)), "")
        return "workday", {"host": host, "tenant": tenant, "site": site}
    if host == "greenhouse.io" or host.endswith(".greenhouse.io"):
        token = qs.get("for", [""])[0] or (parts[0] if parts and parts[0] != "embed" else "")
        return "greenhouse", {"token": token}
    if host == "jobs.lever.co":
        return "lever", {"token": parts[0] if parts else ""}
    if host == "jobs.ashbyhq.com":
        return "ashby", {"token": parts[0] if parts else ""}
    if host in ("jobs.smartrecruiters.com", "careers.smartrecruiters.com"):
        return "smartrecruiters", {"token": parts[0] if parts else ""}
    if host.endswith(".bamboohr.com"):
        return "bamboohr", {"sub": host.split(".")[0]}
    if host.endswith(".eightfold.ai") or (qs.get("domain") and parts[:1] == ["careers"]):
        # *.eightfold.ai, or an Eightfold site on the employer's own domain (careers?domain=example.com)
        dom = qs.get("domain", [""])[0] or host.split(".")[0] + ".com"
        return "eightfold", {"host": host, "domain": dom}
    if parts[:1] == ["careers-home"]:
        # an iCIMS career site on the employer's own domain (careers.example.com/careers-home/jobs)
        return "icims", {"host": host}
    if host == "adp.com" or host.endswith(".adp.com"):
        return "off", {}
    sm = url if u.path.lower().endswith(".xml") else f"{u.scheme or 'https'}://{u.netloc}/sitemap.xml"
    return "sitemap", {"sitemap": sm, "host": host}


# --------------------------------------------------------------------------- readers
# Spec section 18: each reader's per-posting logic as a function -> (row or None, stage). stage is "age" (too old),
# "title" (title rules), "place" (not near home or a wanted remote job) or "kept". The readers only fetch.

def workday_candidate(x, ctx):
    """One Workday list entry -> (age_days or None, stage). stage "age" (too old or unknown), "title", "place"
    or "candidate" (worth opening its details)."""
    age = workday_age(x.get("postedOn"))
    if age is None or age > ctx.max_age:
        return None, "age"
    if not ctx.title_ok(x.get("title")):
        return age, "title"
    loc = x.get("locationsText") or ""
    multi = bool(re.match(r"^\d+\s+Locations?$", loc.strip(), re.I))
    if multi or ctx.where(loc, remote_flag=bool(re.search(r"remote", x.get("remoteType") or "", re.I))):
        return age, "candidate"
    return age, "place"


def workday_listing(d, x, age, name, public, ctx):
    """A Workday posting's details (jobPostingInfo) + its list entry -> (row or None, stage)."""
    locs = [d.get("location") or x.get("locationsText") or ""] + list(d.get("additionalLocations") or [])
    rtype = d.get("remoteType") or x.get("remoteType") or ""
    w = ctx.where(" | ".join(locs), remote_flag=bool(re.search(r"remote", rtype, re.I)))
    if not w:
        return None, "place"
    posted = parse_date(d.get("startDate")) or (ctx.today - timedelta(days=age)).isoformat()
    if not ctx.age_ok(posted):
        return None, "age"
    mode = "Remote" if w == "remote" else ("Hybrid" if re.search(r"hybrid", rtype, re.I) else "On-site")
    return make_row(ctx, company=name, title=d.get("title") or x.get("title"),
                    location=tidy_loc(pick_location(ctx, locs)), where=w,
                    link=d.get("externalUrl") or public + x["externalPath"], posted=posted,
                    description=html_to_text(d.get("jobDescription")), work_mode=mode,
                    employment_type=employment(d.get("timeType")),
                    source=f"{name} careers (Workday)"), "kept"


def greenhouse_listing(x, name, ctx):
    posted = parse_date(x.get("first_published") or x.get("updated_at"))
    if not ctx.age_ok(posted):
        return None, "age"
    if not ctx.title_ok(x.get("title")):
        return None, "title"
    loc = (x.get("location") or {}).get("name") or ""
    w = ctx.where(loc)
    if not w:
        return None, "place"
    meta = {m.get("name"): m.get("value") for m in x.get("metadata") or [] if isinstance(m, dict)}
    return make_row(ctx, company=name, title=x.get("title"), location=loc, where=w,
                    link=x.get("absolute_url"), posted=posted, description=html_to_text(x.get("content")),
                    employment_type=employment(meta.get("Employment Type")),
                    source=f"{name} careers (Greenhouse)"), "kept"


def lever_listing(x, name, ctx):
    posted = parse_date(x.get("createdAt"))
    if not ctx.age_ok(posted):
        return None, "age"
    if not ctx.title_ok(x.get("text")):
        return None, "title"
    cat = x.get("categories") or {}
    locs = [cat.get("location") or ""] + list(cat.get("allLocations") or [])
    wt = x.get("workplaceType") or ""
    w = ctx.where(" | ".join(locs), remote_flag=wt == "remote")
    if not w:
        return None, "place"
    parts = [x.get("descriptionPlain") or ""]
    for lst in x.get("lists") or []:
        parts.append((lst.get("text") or "") + "\n" + html_to_text(lst.get("content")))
    parts.append(x.get("additionalPlain") or "")
    sr = x.get("salaryRange") or {}
    sal = f"${sr['min']:,}–${sr['max']:,}" if sr.get("min") and sr.get("max") else ""
    return make_row(ctx, company=name, title=x.get("text"), location=pick_location(ctx, locs), where=w,
                    link=x.get("hostedUrl"), posted=posted, description="\n\n".join(parts), salary=sal,
                    work_mode={"remote": "Remote", "hybrid": "Hybrid"}.get(wt, ""),
                    employment_type=employment(cat.get("commitment")),
                    source=f"{name} careers (Lever)"), "kept"


def ashby_listing(x, name, ctx):
    posted = parse_date(x.get("publishedAt"))
    if not ctx.age_ok(posted):
        return None, "age"
    if not ctx.title_ok(x.get("title")):
        return None, "title"
    locs = [x.get("location") or ""] + [s.get("location") or "" for s in x.get("secondaryLocations") or []]
    w = ctx.where(" | ".join(locs), remote_flag=bool(x.get("isRemote")))
    if not w:
        return None, "place"
    comp = (x.get("compensation") or {}).get("compensationTierSummary") or ""
    return make_row(ctx, company=name, title=x.get("title"), location=pick_location(ctx, locs), where=w,
                    link=x.get("jobUrl"), posted=posted, description=x.get("descriptionPlain") or "",
                    salary=comp, employment_type=employment(x.get("employmentType")),
                    source=f"{name} careers (Ashby)"), "kept"


WORKDAY_PAGE = 20


def read_workday(board, p, ctx, st):
    base = f"https://{p['host']}/wday/cxs/{p['tenant']}/{p['site']}"
    public = f"https://{p['host']}/{p['site']}"
    cands, offset, total = [], 0, None
    for _ in range(ctx.max_pages):
        j = http(base + "/jobs", {"appliedFacets": {}, "limit": WORKDAY_PAGE, "offset": offset, "searchText": ""})
        posts = j.get("jobPostings") or []
        if total is None:
            total = j.get("total") or 0
        if not posts:
            break
        old = 0
        for x in posts:
            age, stage = workday_candidate(x, ctx)
            if stage == "age":
                old += 1
                continue
            st["scanned"] += 1
            if stage == "candidate":
                cands.append((x, age))
        offset += WORKDAY_PAGE
        if old == len(posts) or offset >= total:
            break
    st["title_matches"] = len(cands)
    for x, age in cands[: ctx.detail_cap]:
        try:
            d = http(base + x["externalPath"]).get("jobPostingInfo") or {}
        except ReaderError as e:
            st["errors"].append(str(e))
            continue
        row, _stage = workday_listing(d, x, age, board["name"], public, ctx)
        if row:
            yield row


def read_greenhouse(board, p, ctx, st):
    j = http(f"https://boards-api.greenhouse.io/v1/boards/{p['token']}/jobs?content=true", timeout=60)
    for x in j.get("jobs") or []:
        st["scanned"] += 1
        row, stage = greenhouse_listing(x, board["name"], ctx)
        if stage in ("place", "kept"):
            st["title_matches"] += 1
        if row:
            yield row


def read_lever(board, p, ctx, st):
    arr = http(f"https://api.lever.co/v0/postings/{p['token']}?mode=json", timeout=60)
    for x in arr if isinstance(arr, list) else []:
        st["scanned"] += 1
        row, stage = lever_listing(x, board["name"], ctx)
        if stage in ("place", "kept"):
            st["title_matches"] += 1
        if row:
            yield row


def read_ashby(board, p, ctx, st):
    j = http(f"https://api.ashbyhq.com/posting-api/job-board/{p['token']}?includeCompensation=true", timeout=60)
    for x in j.get("jobs") or []:
        st["scanned"] += 1
        row, stage = ashby_listing(x, board["name"], ctx)
        if stage in ("place", "kept"):
            st["title_matches"] += 1
        if row:
            yield row


def smartrecruiters_candidate(x, ctx):
    """One SmartRecruiters list entry -> (candidate or None, stage). candidate = (posted, location text, where)."""
    posted = parse_date(x.get("releasedDate"))
    if not ctx.age_ok(posted):
        return None, "age"
    if not ctx.title_ok(x.get("name")):
        return None, "title"
    loc = x.get("location") or {}
    txt = loc.get("fullLocation") or ", ".join(filter(None, [loc.get("city"), loc.get("region"), loc.get("country")]))
    w = ctx.where(txt, remote_flag=bool(loc.get("remote")))
    if not w:
        return None, "place"
    return (posted, txt, w), "candidate"


def smartrecruiters_listing(d, x, cand, name, token, ctx):
    """A SmartRecruiters posting's details + its list entry + its candidate -> (row, "kept")."""
    posted, txt, w = cand
    sec = (d.get("jobAd") or {}).get("sections") or {}
    desc = "\n\n".join(html_to_text((sec.get(k) or {}).get("text")) for k in
                       ("companyDescription", "jobDescription", "qualifications", "additionalInformation"))
    return make_row(ctx, company=name, title=x.get("name"), location=txt, where=w,
                    link=d.get("postingUrl") or f"https://jobs.smartrecruiters.com/{token}/{x['id']}",
                    posted=posted, description=desc, source=f"{name} careers (SmartRecruiters)"), "kept"


def read_smartrecruiters(board, p, ctx, st):
    base = f"https://api.smartrecruiters.com/v1/companies/{p['token']}/postings"
    cands, offset = [], 0
    for _ in range(ctx.max_pages):
        j = http(f"{base}?limit=100&offset={offset}")
        items = j.get("content") or []
        for x in items:
            st["scanned"] += 1
            cand, _stage = smartrecruiters_candidate(x, ctx)
            if cand:
                cands.append((x, cand))
        offset += 100
        if not items or offset >= (j.get("totalFound") or 0):
            break
    st["title_matches"] = len(cands)
    for x, cand in cands[: ctx.detail_cap]:
        try:
            d = http(f"{base}/{x['id']}")
        except ReaderError as e:
            st["errors"].append(str(e))
            continue
        row, _stage = smartrecruiters_listing(d, x, cand, board["name"], p["token"], ctx)
        yield row


def bamboohr_candidate(x, ctx):
    """One BambooHR list entry -> (candidate or None, stage). candidate = (location text, where)."""
    if not ctx.title_ok(x.get("jobOpeningName")):
        return None, "title"
    loc = x.get("location") or {}
    txt = ", ".join(filter(None, [loc.get("city"), loc.get("state")]))
    w = ctx.where(txt, remote_flag=bool(x.get("isRemote")) or str(x.get("locationType")) == "1")
    if not w:
        return None, "place"
    return (txt, w), "candidate"


def bamboohr_listing(d, x, cand, name, base, ctx):
    """A BambooHR opening's details (result.jobOpening) + its list entry + its candidate -> (row or None, stage)."""
    txt, w = cand
    posted = parse_date(d.get("datePosted"))
    if not ctx.age_ok(posted):
        return None, "age"
    return make_row(ctx, company=name, title=x.get("jobOpeningName"), location=tidy_loc(txt), where=w,
                    link=d.get("jobOpeningShareUrl") or f"{base}/{x['id']}", posted=posted,
                    description=html_to_text(d.get("description")), salary=d.get("compensation") or "",
                    employment_type=employment(d.get("employmentStatusLabel")),
                    source=f"{name} careers (BambooHR)"), "kept"


def read_bamboohr(board, p, ctx, st):
    base = f"https://{p['sub']}.bamboohr.com/careers"
    j = http(base + "/list")
    for x in j.get("result") or []:
        st["scanned"] += 1
        cand, stage = bamboohr_candidate(x, ctx)
        if stage != "title":
            st["title_matches"] += 1
        if not cand:
            continue
        try:
            d = (http(f"{base}/{x['id']}/detail").get("result") or {}).get("jobOpening") or {}
        except ReaderError as e:
            st["errors"].append(str(e))
            continue
        row, _stage = bamboohr_listing(d, x, cand, board["name"], base, ctx)
        if row:
            yield row


def eightfold_candidate(x, ctx):
    """One Eightfold search position -> (candidate or None, stage). candidate = (posted, locations, where, work option)."""
    posted = parse_date(x.get("postedTs") or x.get("creationTs"))
    if not ctx.age_ok(posted):
        return None, "age"
    if not ctx.title_ok(x.get("name")):
        return None, "title"
    locs = list(x.get("standardizedLocations") or x.get("locations") or [])
    wlo = (x.get("workLocationOption") or "").lower()
    tele = " ".join(x.get("efcustomTextCustteleworklocation") or [])
    w = ctx.where(" | ".join(locs), remote_flag=("remote" in wlo) or "full time" in tele.lower())
    if not w:
        return None, "place"
    return (posted, locs, w, wlo), "candidate"


def eightfold_listing(d, x, cand, name, host, ctx):
    """An Eightfold position's details (data, may be empty) + its search entry + its candidate -> (row, "kept")."""
    posted, locs, w, wlo = cand
    clr = " ".join(d.get("efcustomTextFinalclearancefortherole") or x.get("efcustomTextFinalclearancefortherole") or [])
    pay = " ".join(d.get("efcustomTextCustpayrange") or x.get("efcustomTextCustpayrange") or [])
    mode = "Remote" if w == "remote" else ("Hybrid" if "hybrid" in wlo else "On-site")
    link = d.get("publicUrl") or f"https://{host}/careers/job/{x['id']}"
    return make_row(ctx, company=name, title=x.get("name"), location=pick_location(ctx, locs), where=w,
                    link=link, posted=posted, description=html_to_text(d.get("jobDescription")),
                    salary=pay.replace(".00", ""), clearance=clr if clr and clr.lower() not in ("none", "n/a") else "",
                    work_mode=mode, source=f"{name} careers (Eightfold)"), "kept"


def eightfold_query(p, ctx, start):
    """Query string for one Eightfold search page (sorted newest first, near home, remote included)."""
    return urllib.parse.urlencode({"domain": p["domain"], "query": "", "location": ctx.home_city, "start": start,
                                   "sort_by": "timestamp", "filter_distance": ctx.radius,
                                   "filter_include_remote": 1})


def read_eightfold(board, p, ctx, st):
    base = f"https://{p['host']}/api/pcsx"
    cands, start = [], 0
    for _ in range(ctx.max_pages):
        d = http(f"{base}/search?{eightfold_query(p, ctx, start)}").get("data") or {}
        pos = d.get("positions") or []
        if not pos:
            break
        old = 0
        for x in pos:
            cand, stage = eightfold_candidate(x, ctx)
            if stage == "age":
                old += 1
                continue
            st["scanned"] += 1
            if cand:
                cands.append((x, cand))
        start += len(pos)
        if old == len(pos) or start >= (d.get("count") or 0):
            break
    st["title_matches"] = len(cands)
    for x, cand in cands[: ctx.detail_cap]:
        try:
            q = urllib.parse.urlencode({"position_id": x["id"], "domain": p["domain"], "hl": "en"})
            d = http(f"{base}/position_details?{q}").get("data") or {}
        except ReaderError as e:
            st["errors"].append(str(e))
            d = {}
        row, _stage = eightfold_listing(d, x, cand, board["name"], p["host"], ctx)
        yield row


def icims_listing(x, name, host, ctx):
    """One job from an iCIMS career site's job list -> (row or None, stage). The list carries the whole posting."""
    posted = parse_date(x.get("posted_date") or x.get("create_date"))
    if not ctx.age_ok(posted):
        return None, "age"
    if not ctx.title_ok(x.get("title")):
        return None, "title"
    town = ", ".join(v for v in (x.get("city"), x.get("state")) if v)
    tags = [t for k in ("tags1", "tags2", "tags3", "tags4") for t in (x.get(k) or []) if isinstance(t, str)]
    site = x.get("location_name") or ""
    remote = bool(re.search(r"\bremote\b", site, re.I)) or any(
        re.search(r"\bremote\b", t, re.I) and not re.search(r"hybrid", t, re.I) for t in tags)
    # a remote job with no town is listed under its country only ("United States"): leave the place empty
    place = town or ("" if remote else (x.get("full_location") or ""))
    w = ctx.where(place, remote_flag=remote)
    if not w:
        return None, "place"
    lo, hi = x.get("salary_min_value") or 0, x.get("salary_max_value") or 0
    pay = f"${lo:,.0f} - ${hi:,.0f}" if lo and hi else ""
    clr = next((t for t in tags if re.search(r"clearance|secret|ts/sci|public trust", t, re.I)
                and not re.match(r"\s*no\b", t, re.I)), "")
    mode = "Remote" if w == "remote" else ("Hybrid" if any(re.search(r"hybrid", t, re.I) for t in tags) else "On-site")
    desc = "\n\n".join(html_to_text(x.get(k)) for k in ("description", "responsibilities", "qualifications") if x.get(k))
    return make_row(ctx, company=name, title=x.get("title"), location=place, where=w,
                    link=f"https://{host}/careers-home/jobs/{x.get('slug') or x.get('req_id') or ''}",
                    posted=posted, description=desc, salary=pay, clearance=clr, work_mode=mode,
                    source=f"{name} careers (iCIMS)"), "kept"


ICIMS_PAGE = 100


def icims_url(host, page):
    """One page of an iCIMS career site's job list, newest first."""
    return f"https://{host}/api/jobs?page={page}&limit={ICIMS_PAGE}&sortBy=posted_date&descending=true"


def read_icims(board, p, ctx, st):
    for page in range(1, ctx.max_pages + 1):
        j = http(icims_url(p["host"], page), timeout=60)
        jobs = [(x.get("data") or {}) for x in j.get("jobs") or [] if isinstance(x, dict)]
        if not jobs:
            break
        old = 0
        for x in jobs:
            row, stage = icims_listing(x, board["name"], p["host"], ctx)
            if stage == "age":
                old += 1
                continue
            st["scanned"] += 1
            if stage in ("place", "kept"):
                st["title_matches"] += 1
            if row:
                yield row
        if old == len(jobs) or page * ICIMS_PAGE >= int(j.get("totalCount") or 0):
            break


# ---- generic career site: sitemap + structured data on each job page
BOT_CHECK = re.compile(r"awsWafCookieDomainList|gokuProps|cf-chl-|challenge-platform|_Incapsula_|px-captcha|"
                       r"Just a moment\.\.\.|Access Denied|captcha", re.I)


def _blocked(text):
    head = text[:4000]
    return "<urlset" not in head and "<sitemapindex" not in head and "JobPosting" not in text and bool(BOT_CHECK.search(head))


def sitemap_children(xml):
    """A sitemap index -> the child sitemaps to read (job-looking ones, else the first five; at most six),
    or None when the document isn't an index."""
    if "<sitemapindex" not in xml[:2000]:
        return None
    subs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml)
    jobby = [x for x in subs if re.search(r"job|posting|career|position", x, re.I)] or subs[:5]
    return [html.unescape(x) for x in jobby[:6]]


def sitemap_entries(xml):
    """A sitemap's <url> entries -> [(link, lastmod as a date or "")]."""
    out = []
    for block in re.findall(r"<url>(.*?)</url>", xml, re.S):
        loc = re.search(r"<loc>\s*([^<\s]+)\s*</loc>", block)
        mod = re.search(r"<lastmod>\s*([^<\s]+)\s*</lastmod>", block)
        if loc:
            out.append((html.unescape(loc.group(1)), parse_date(mod.group(1)) if mod else ""))
    return out


def _sitemap_urls(url, depth=0):
    xml = http(url, as_json=False, timeout=60)
    if _blocked(xml):
        raise ReaderError("Site blocks automated readers with a bot check. Set this employer to Off; "
                          "job-board search covers it.")
    subs = sitemap_children(xml) if depth < 2 else None
    if subs is not None:
        out = []
        for x in subs:
            out += _sitemap_urls(x, depth + 1)
        return out
    return sitemap_entries(xml)


def _jsonld_posting(page):
    for m in re.finditer(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", page, re.S | re.I):
        try:
            data = json.loads(m.group(1).strip())
        except json.JSONDecodeError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            o = stack.pop()
            if isinstance(o, dict):
                if o.get("@type") == "JobPosting" or (isinstance(o.get("@type"), list) and "JobPosting" in o["@type"]):
                    return o
                stack += [v for k, v in o.items() if k == "@graph" and isinstance(v, list)]
            elif isinstance(o, list):
                stack += o
    return None


def _ld_locations(o):
    locs = o.get("jobLocation") or []
    locs = locs if isinstance(locs, list) else [locs]
    out = []
    for l in locs:
        a = (l or {}).get("address") or {}
        if isinstance(a, str):
            out.append(a)
            continue
        out.append(", ".join(filter(None, [a.get("addressLocality"), a.get("addressRegion"),
                                           a.get("addressCountry") if isinstance(a.get("addressCountry"), str) else ""])))
    return [x for x in out if x]


def _microdata(page, prop):
    m = re.search(rf'itemprop="{prop}"[^>]*content="([^"]*)"', page) or \
        re.search(rf'itemprop="{prop}"[^>]*>(.*?)</', page, re.S)
    return html.unescape(re.sub(r"<[^>]+>", " ", m.group(1))).strip() if m else ""


# ---- job page reading (spec rules/job_page.json, section 13) ----
JOB_DESC_MARKER = r'<(?:div|section|article)\b[^>]*\b(?:class|id)="[^"]*(?:job-?description|ats-description|posting-description|description__text|job-details)[^"]*"[^>]*>'
JOB_TITLE_AT = r"^(.{3,}?)\s+at\s+([^|]{2,80})$"
JOB_LOCATION_LINE = r"(?im)^[ \t]*(?:job[ \t]+)?location[ \t]*[: \t][ \t]*([^\n]{3,80})$"
ADDED_SOURCE = "Added by you"
# work mode stated in the page text (a confirmation when the location doesn't say)
WORK_REMOTE_TEXT = (r"(?i)\b(?:(?:role|position|job|opportunity)\s+is\s+(?:considered\s+)?(?:a\s+)?(?:fully\s+|100%\s+)?remote"
                    r"|(?:fully|100%)\s+remote|remote\s+(?:role|position|opportunity)|work\s+(?:fully\s+)?remotely)\b")
WORK_HYBRID_TEXT = (r"(?i)\b(?:hybrid\s+(?:role|position|schedule|work|model|arrangement)"
                    r"|(?:role|position|job)\s+is\s+(?:considered\s+)?(?:a\s+)?hybrid)\b")
WORK_NOT_REMOTE = r"(?i)\b(?:not|no|non)[\s-]+(?:a\s+)?(?:fully\s+)?remote\b|\bremote\s+work\s+is\s+not\b"
SENTENCE_SPLIT = r"(?<=[.!?])\s+|\n+"
READ_BLOCKED = {
    "linkedin.com": "LinkedIn doesn't permit this app to read its job pages. Open the posting on LinkedIn, copy the details, and paste them here.",
    "indeed.com": "Indeed blocks automated reading. Open the posting, copy the details, and paste them here.",
}


def _blocks(page):
    """Each description block on the page, from its opening tag to the matching close tag, in page order
    (a block inside an earlier one is skipped). Returns the blocks' HTML."""
    out, pos = [], 0
    for mk in re.finditer(JOB_DESC_MARKER, page, re.I):
        if mk.start() < pos:
            continue
        tag = re.match(r"<(\w+)", mk.group(0)).group(1).lower()
        depth, end = 0, len(page)
        for t in re.finditer(rf"<(/?){tag}\b[^>]*>", page[mk.start():], re.I):
            if t.group(0).endswith("/>"):
                continue
            depth += -1 if t.group(1) else 1
            if depth == 0:
                end = mk.start() + t.end()
                break
        out.append(page[mk.start():end])
        pos = end
    return out


def _meta(page, prop):
    m = re.search(rf'<meta[^>]+(?:property|name)="{re.escape(prop)}"[^>]+content="([^"]*)"', page) or \
        re.search(rf'<meta[^>]+content="([^"]*)"[^>]+(?:property|name)="{re.escape(prop)}"', page)
    return html.unescape(m.group(1)).strip() if m else ""


def _ld_company(o):
    org = o.get("hiringOrganization")
    if isinstance(org, dict):
        return html.unescape(str(org.get("name") or "")).strip()
    return html.unescape(str(org or "")).strip()


def work_mode_from_text(text):
    """('Hybrid' or 'Remote' or '', the sentence that says so). Hybrid wins over remote; a sentence that
    says 'not remote' (or similar) never counts."""
    hyb = rem = ""
    for s in re.split(SENTENCE_SPLIT, text or ""):
        s = s.strip()
        if not s or re.search(WORK_NOT_REMOTE, s):
            continue
        if not hyb and re.search(WORK_HYBRID_TEXT, s):
            hyb = s
        if not rem and re.search(WORK_REMOTE_TEXT, s):
            rem = s
    def cut(x):
        return x if len(x) <= 160 else x[:160].rstrip() + "…"
    if hyb:
        return "Hybrid", cut(hyb)
    if rem:
        return "Remote", cut(rem)
    return "", ""


def parse_job_page(page):
    """Pull title/company/date/locations/description from a job page (JSON-LD, then microdata, then plain HTML),
    then fill gaps: company from the site name or a 'Title at Company' page title, location from a 'Location' line."""
    d = _parse_job_page(page)
    if not d.get("company"):
        d["company"] = _meta(page, "og:site_name")
    m = re.match(JOB_TITLE_AT, d.get("title") or "")
    if m and not d.get("structured"):
        d["title"] = m.group(1).strip()
        d["company"] = d["company"] or m.group(2).strip()
    if not d.get("locations"):
        lm = re.search(JOB_LOCATION_LINE, d.get("_header") or (d.get("description") or "")[:4000])
        if lm:
            d["locations"] = [lm.group(1).strip()]
    d["work_hint"], d["work_evidence"] = work_mode_from_text((d.pop("_header", "") or "") + "\n" + (d.get("description") or ""))
    return d


def _parse_job_page(page):
    o = _jsonld_posting(page)
    if o:
        sal = ""
        bs = o.get("baseSalary") or {}
        v = bs.get("value") if isinstance(bs, dict) else None
        if isinstance(v, dict) and v.get("minValue") and v.get("maxValue"):
            sal = f"${float(v['minValue']):,.0f}–${float(v['maxValue']):,.0f}"
        return {"title": html.unescape(o.get("title") or ""), "posted": parse_date(o.get("datePosted")),
                "closing": parse_date(o.get("validThrough")), "locations": _ld_locations(o),
                "remote": str(o.get("jobLocationType") or "").upper() == "TELECOMMUTE",
                "description": html_to_text(o.get("description")), "employment": o.get("employmentType") or "",
                "salary": sal, "structured": True, "company": _ld_company(o)}
    if 'itemprop="title"' in page or 'itemprop="datePosted"' in page:
        loc = ", ".join(filter(None, [_microdata(page, "addressLocality"), _microdata(page, "addressRegion")]))
        desc_m = re.search(r'itemprop="description"[^>]*>(.*?)</span>\s*</span>|class="jobdescription"[^>]*>(.*?)</div>\s*</div>', page, re.S)
        desc = html_to_text(next((g for g in (desc_m.groups() if desc_m else []) if g), "")) or \
            html_to_text(_microdata(page, "description"))
        return {"title": _microdata(page, "title"), "posted": parse_date(_microdata(page, "datePosted")), "closing": "",
                "locations": [loc] if loc else [], "remote": False, "description": desc, "employment": "",
                "salary": "", "structured": True, "company": _microdata(page, "hiringOrganization")}
    t = re.search(r'<meta[^>]+property="og:title"[^>]+content="([^"]+)"', page) or re.search(r"<h1[^>]*>(.*?)</h1>", page, re.S)
    # the longest description block when the page has them, else <main>, else the whole page
    texts = [html_to_text(b) for b in _blocks(page)]
    body = re.search(r"<main\b.*?</main>", page, re.S | re.I)
    desc = max(texts, key=len) if texts else html_to_text(body.group(0) if body else page)
    return {"title": html.unescape(re.sub(r"<[^>]+>", "", t.group(1))).strip() if t else "", "posted": "", "closing": "",
            "locations": [], "remote": False, "description": desc[:20000],
            "employment": "", "salary": "", "structured": False, "company": "", "_header": "\n".join(texts)}


def read_job_link(url):
    """Read a job page someone found, for Add job. Returns the fields to show for editing, or ok=False + reason."""
    url = str(url or "").strip()
    if not re.match(r"^https?://", url, re.I):
        return {"ok": False, "reason": "Paste the full link, starting with https://"}
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    for dom, why in READ_BLOCKED.items():
        if host == dom or host.endswith("." + dom):
            return {"ok": False, "reason": why}
    try:
        page = http(url, as_json=False, retries=1)
    except ReaderError as e:
        return {"ok": False, "reason": f"Couldn't open the page ({e}). Fill in the details yourself."}
    d = parse_job_page(page if isinstance(page, str) else str(page))
    loc = d["locations"][0] if d.get("locations") else ""
    remote = d.get("remote") or bool(REMOTE_RE.search(_norm(loc)))
    mode, note = ("Remote", "") if remote else (d.get("work_hint") or "", "")
    if not remote and mode:
        note = f'Work mode set to {mode} because the page says: "{d.get("work_evidence")}"'
    out = {"ok": bool(d.get("title")), "link": url, "title": d.get("title") or "", "company": d.get("company") or "",
           "location": tidy_loc(loc), "work_mode": mode, "work_mode_note": note, "description": d.get("description") or "",
           "posted": d.get("posted") or "", "closing": d.get("closing") or "", "salary": d.get("salary") or ""}
    if not out["ok"]:
        out["reason"] = "Couldn't find the job details on that page. Fill them in yourself."
    elif len(out["description"]) < 300:
        out["reason"] = "The page didn't include the full description. Paste it in if you have it."
    return out


def sitemap_jobs(urls):
    """Sitemap entries -> the job pages among them (a /job/, /jobs/ or /jobdetail/ path, never 'applied')."""
    return [(u, m) for u, m in urls if re.search(r"/job(s|detail)?/", u, re.I) and not re.search(r"applied", u, re.I)]


def sitemap_candidates(jobs, ctx):
    """Job pages -> the ones worth opening, in order: title rules on the link's path; skipped when the lastmod
    dates look real (more than three different ones in the first 50) and this one is too old; pages whose path
    names a home-area town, "remote", "united states" or "telework" first, otherwise in sitemap order."""
    hint_words = [n for n, _, _ in ctx.places] + ["remote", "united states", "telework"]
    real_dates = len({m for _, m in jobs[:50]}) > 3
    cands = []
    for u, mod in jobs:
        slug = _norm(urllib.parse.urlparse(u).path)
        if not ctx.title_ok(slug):
            continue
        if mod and not ctx.age_ok(mod) and real_dates:
            continue
        near = any(re.search(rf"\b{re.escape(h)}\b", slug) for h in hint_words if h)
        cands.append((0 if near else 1, u, mod))
    cands.sort()
    return [(u, mod) for _, u, mod in cands]


def sitemap_listing(page, u, mod, name, ctx):
    """One job page from a sitemap -> (row or None, stage)."""
    d = parse_job_page(page)
    title = d["title"] or _norm(urllib.parse.urlparse(u).path.split("/")[-2]).title()
    if not ctx.title_ok(title):
        return None, "title"
    if d["structured"]:
        w = ctx.where(" | ".join(d["locations"]), remote_flag=d["remote"]) if (d["locations"] or d["remote"]) \
            else ctx.where(_norm(urllib.parse.urlparse(u).path), loose_remote=False)
    else:
        w = ctx.where(d["description"][:6000], loose_remote=False) or \
            (ctx.where(title) if REMOTE_RE.search(title.lower()) else None)
    if not w:
        return None, "place"
    posted = d["posted"] or mod
    if not ctx.age_ok(posted):
        return None, "age"
    loc = pick_location(ctx, d["locations"]) if d["locations"] else (
        next((pl for n, _, pl in ctx.places if re.search(rf"\b{re.escape(n)}\b", _norm(d["description"][:6000]))), "")
        if w == "local" else "Remote (US)")
    return make_row(ctx, company=name, title=title, location=tidy_loc(loc), where=w, link=u,
                    posted=d["posted"], closing=d["closing"], description=d["description"], salary=d["salary"],
                    employment_type=employment(d["employment"]), source=f"{name} careers"), "kept"


SITEMAP_DETAIL_CAP = 120


def read_sitemap(board, p, ctx, st):
    jobs = sitemap_jobs(_sitemap_urls(p["sitemap"]))
    st["scanned"] = len(jobs)
    if not jobs:
        raise ReaderError("No job pages listed in the site map")
    cands = sitemap_candidates(jobs, ctx)
    st["title_matches"] = len(cands)
    for u, mod in cands[: max(ctx.detail_cap, SITEMAP_DETAIL_CAP)]:
        try:
            page = http(u, as_json=False)
        except ReaderError as e:
            st["errors"].append(str(e))
            continue
        row, _stage = sitemap_listing(page, u, mod, board["name"], ctx)
        if row:
            yield row


READERS = {
    "workday": read_workday, "greenhouse": read_greenhouse, "lever": read_lever, "ashby": read_ashby,
    "smartrecruiters": read_smartrecruiters, "bamboohr": read_bamboohr, "eightfold": read_eightfold,
    "icims": read_icims, "sitemap": read_sitemap,
}


def run_board(board, ctx):
    """Run one employer board. Returns (rows, stats)."""
    kind = (board.get("type") or "auto").strip().lower()
    auto_kind, params = detect(board.get("url") or "")
    if kind in ("auto", ""):
        kind = auto_kind
    elif kind not in READERS and kind != "off":
        kind = auto_kind
    st = {"name": board.get("name"), "type": kind, "scanned": 0, "title_matches": 0, "kept": 0,
          "errors": [], "seconds": 0, "ok": True}
    if kind == "off":
        st["skipped"] = board.get("note") or "Turned off"
        return [], st
    t0 = time.time()
    rows = []
    try:
        for r in READERS[kind](board, params, ctx, st):
            rows.append(r)
    except ReaderError as e:
        st["ok"] = False
        st["errors"].insert(0, str(e))
    except Exception as e:  # noqa: BLE001 — one bad site must not stop the run
        st["ok"] = False
        st["errors"].insert(0, f"{type(e).__name__}: {e}"[:300])
    st["kept"] = len(rows)
    st["seconds"] = round(time.time() - t0, 1)
    st["errors"] = st["errors"][:5]
    return rows, st


# --------------------------------------------------------------------------- USAJOBS
# Postings that are not tied to one place: "Multiple Locations", "Anywhere in the U.S.",
# "Location Negotiable After Selection", "NASA - United States Locations", "Nationwide"...
NATIONWIDE_RE = re.compile(r"\b(anywhere|nationwide|negotiable|multiple locations?|various locations?|"
                           r"united states locations?|all locations|duty station (?:to be )?determined)\b|"
                           r"^\s*(?:united states|usa|us)\s*$", re.I)
NATIONWIDE_MIN_SITES = 5   # a posting listing this many separate places is treated as nationwide too
USAJOBS_NATIONWIDE_MODES = ("off", "agencies", "all")


def is_nationwide(locs):
    """True if a USAJOBS posting is filled 'anywhere' (one of many/negotiable sites), not at one named place."""
    names = [str(x or "").strip() for x in locs if str(x or "").strip()]
    return any(NATIONWIDE_RE.search(x) for x in names) or len(set(names)) >= NATIONWIDE_MIN_SITES


def agency_lines(cfg):
    return [x.strip() for x in str(cfg.get("usajobs_agencies") or "").splitlines() if x.strip()]


def agency_match(d, names):
    """Does the posting's agency match one of the user's lines? Plain, case-insensitive 'contains' match
    against the organization, department and sub-agency names (e.g. 'NASA' or 'Air Force')."""
    if not names:
        return False
    det = (d.get("UserArea") or {}).get("Details") or {}
    hay = " | ".join(str(x or "") for x in (d.get("OrganizationName"), d.get("DepartmentName"),
                                              det.get("SubAgencyName"), det.get("OrganizationCodes"))).lower()
    aliases = {"nasa": "national aeronautics and space administration"}
    for n in names:
        n = n.lower()
        if n in hay or (aliases.get(n) and aliases[n] in hay):
            return True
    return False


USAJOBS_DEFAULT_MIN_GRADE = 14
USAJOBS_MAX_PAGES = 10
USAJOBS_PAGE_SIZE = 500
USAJOBS_MAX_DAYS = 60
USAJOBS_SENIOR_PLANS = ("ES", "SL", "ST", "EX")
USAJOBS_GRADED_PLANS = ("GS", "GG", "GM")
NOTE_NO_HOME = "Near-home search skipped: add your home town (e.g. \"Springfield, IL\") on the Profile page."
NOTE_NO_AGENCIES = "Nationwide search skipped: list the agencies near you on the Search page."
NOTE_NATIONWIDE = " {n} nationwide posting(s) kept — relocation required."   # added to the run's note


def usajobs_queries(cfg, ctx):
    """Spec section 17: the USAJOBS searches for one run -> (queries, note). Each query is a dict of USAJOBS
    search parameters; keys starting with "_" are flags for reading the results, not parameters."""
    min_grade = int(cfg.get("usajobs_min_grade") or USAJOBS_DEFAULT_MIN_GRADE)
    city, _, stab = ctx.home_city.partition(",")
    queries, notes = [], []
    if ctx.allow_local and city.strip() and stab.strip():
        queries.append({"LocationName": f"{city.strip()}, {STATES.get(stab.strip().upper(), stab.strip()).title()}",
                        "Radius": ctx.radius})
    elif ctx.allow_local:
        notes.append(NOTE_NO_HOME)
    if ctx.allow_remote:
        queries.append({"RemoteIndicator": "True"})
    # Optional: senior jobs anywhere in the US, kept only when the posting itself is nationwide (not one named
    # city) -- e.g. SES jobs "relocate to an assigned NASA location".
    mode = cfg.get("usajobs_nationwide") or "off"
    if mode == "agencies" and not agency_lines(cfg):
        notes.append(NOTE_NO_AGENCIES)
    elif mode in ("agencies", "all"):
        queries.append({"PayGradeLow": f"{max(1, min_grade - 1):02d}", "_nationwide": True})
        queries.append({"JobGradeCode": "ES;SL;ST", "_nationwide": True})   # SES-type jobs carry grade "00"
    # Spec section 24: when the person qualifies for other hiring paths, each search also runs once for those
    # paths (results are merged by position), so jobs open only to veterans or Guard/Reserve members show up.
    paths = [x for x in getattr(ctx, "hiring_paths", []) if x != "public"]
    if paths:
        queries += [{**q, "_hiring_path": ";".join(paths)} for q in queries]
    return queries, " ".join(notes)


def usajobs_params(q, max_age_days, page):
    """The query string parameters for one page of one query. A hiring-path query asks for those paths instead
    of WhoMayApply=public (spec section 24)."""
    who = {"HiringPath": q["_hiring_path"]} if q.get("_hiring_path") else {"WhoMayApply": "public"}
    return {**{k: v for k, v in q.items() if not k.startswith("_")}, "DatePosted": min(max_age_days, USAJOBS_MAX_DAYS),
            "ResultsPerPage": USAJOBS_PAGE_SIZE, "Page": page, **who}


def usajobs_listing(d, q, cfg, ctx):
    """Spec section 17: one USAJOBS MatchedObjectDescriptor -> (fields, stage). stage is "title" (dropped by the
    grade or title check), "place" (dropped by location) or "kept"; fields is None unless kept. Keys: title,
    company, location, where (local | remote | nationwide), link, posted, closing, description, salary,
    clearance, employment_type, work_mode."""
    min_grade = int(cfg.get("usajobs_min_grade") or USAJOBS_DEFAULT_MIN_GRADE)
    mode = cfg.get("usajobs_nationwide") or "off"
    det = (d.get("UserArea") or {}).get("Details") or {}
    plan = ((d.get("JobGrade") or [{}])[0] or {}).get("Code", "")
    try:
        low = int(det.get("LowGrade") or 0)
    except ValueError:
        low = 0
    title = d.get("PositionTitle") or ""
    senior = plan in USAJOBS_SENIOR_PLANS or (plan in USAJOBS_GRADED_PLANS and low >= min_grade)
    # Federal titles rarely say "Director", so a senior grade can stand in for a title match,
    # but the "skip titles" list (and internal-only) still applies to everything.
    if senior:
        if not ctx.title_allowed(title):
            return None, "title"
    elif not (ctx.title_ok(title) and low >= min_grade - 1):
        return None, "title"
    remote = str(det.get("RemoteIndicator")).lower() == "true" or "RemoteIndicator" in q
    locs = [l.get("LocationName", "") for l in d.get("PositionLocation") or []] or [d.get("PositionLocationDisplay", "")]
    w = "remote" if remote and ctx.allow_remote else ctx.where(" | ".join(locs), loose_remote=False)
    if "LocationName" in q and not w:
        w = "local"  # USAJOBS already applied the radius
    if not w and q.get("_nationwide") and is_nationwide(locs) and (mode == "all" or agency_match(d, agency_lines(cfg))):
        w = "nationwide"
    if not w:
        return None, "place"
    pay = (d.get("PositionRemuneration") or [{}])[0] or {}
    sal = ""
    if pay.get("MinimumRange"):
        try:
            sal = f"${float(pay['MinimumRange']):,.0f}–${float(pay['MaximumRange']):,.0f}"
        except (TypeError, ValueError):
            sal = ""
    duties = det.get("MajorDuties") or []
    where_txt = d.get("PositionLocationDisplay") or "; ".join(locs[:6])
    desc = "\n\n".join(filter(None, [
        f"Location: {where_txt} — nationwide posting; the person selected must relocate to an assigned duty station."
        if w == "nationwide" else "",
        det.get("JobSummary") or "",
        "\n".join("• " + x for x in duties if isinstance(x, str)),
        d.get("QualificationSummary") or ""]))
    org = d.get("OrganizationName") or d.get("DepartmentName") or "Federal"
    grade = f"{plan}-{det.get('LowGrade')}" + (f"/{det.get('HighGrade')}" if det.get("HighGrade") and det.get("HighGrade") != det.get("LowGrade") else "") if plan else ""
    return {
        "title": f"{d.get('PositionTitle', '')}{f' ({grade})' if grade else ''}",
        "company": org,
        "location": {"local": pick_location(ctx, locs), "remote": "Remote (US)"}.get(
            w, f"Nationwide — relocation required ({where_txt[:80]})"),
        "where": w,
        "link": d.get("PositionURI") or "",
        "posted": parse_date(d.get("PublicationStartDate")),
        "closing": parse_date(d.get("ApplicationCloseDate")),
        "description": desc,
        "salary": sal,
        "clearance": det.get("SecurityClearance") if det.get("SecurityClearance") not in (None, "", "Not Required", "Not Applicable") else "",
        "employment_type": "Federal (" + (((d.get("PositionSchedule") or [{}])[0] or {}).get("Name") or "Full-time") + ")",
        "work_mode": "Remote" if w == "remote" else "On-site — relocation required" if w == "nationwide" else (
            "Telework eligible" if str(det.get("TeleworkEligible")).lower() == "true" else "On-site"),
    }, "kept"


def read_usajobs(cfg, ctx):
    key, email = (cfg.get("usajobs_api_key") or "").strip(), (cfg.get("usajobs_email") or "").strip()
    st = {"name": "USAJOBS", "type": "usajobs", "scanned": 0, "title_matches": 0, "kept": 0, "errors": [],
          "seconds": 0, "ok": True}
    if not key or not email:
        st["skipped"] = "Add a free USAJOBS API key and your email on the Search page."
        return [], st
    t0 = time.time()
    queries, note = usajobs_queries(cfg, ctx)
    if note:
        st["note"] = note
    st["nationwide"] = 0
    hdr = {"Host": "data.usajobs.gov", "User-Agent": email, "Authorization-Key": key}
    seen, rows = set(), []
    try:
        for q in queries:
            page = 1
            while page <= USAJOBS_MAX_PAGES:
                qs = urllib.parse.urlencode(usajobs_params(q, ctx.max_age, page))
                j = http(f"https://data.usajobs.gov/api/search?{qs}", headers=hdr)
                res = (j.get("SearchResult") or {})
                items = res.get("SearchResultItems") or []
                for it in items:
                    d = it.get("MatchedObjectDescriptor") or {}
                    pid = d.get("PositionID") or d.get("PositionURI")
                    if pid in seen:
                        continue
                    seen.add(pid)
                    st["scanned"] += 1
                    lst, stage = usajobs_listing(d, q, cfg, ctx)
                    if stage != "title":
                        st["title_matches"] += 1
                    if lst is None:
                        continue
                    if lst["where"] == "nationwide":
                        st["nationwide"] += 1
                    rows.append(make_row(
                        ctx, company=lst["company"], title=lst["title"], location=lst["location"], where=lst["where"],
                        link=lst["link"], posted=lst["posted"], closing=lst["closing"], description=lst["description"],
                        salary=lst["salary"], clearance=lst["clearance"], employment_type=lst["employment_type"],
                        work_mode=lst["work_mode"], source="USAJOBS"))
                pages = int((res.get("UserArea") or {}).get("NumberOfPages") or 1)
                if page >= pages or not items:
                    break
                page += 1
    except ReaderError as e:
        st["ok"] = False
        st["errors"].append(str(e))
    st["kept"] = len(rows)
    if st.get("nationwide"):
        st["note"] = ((st.get("note") or "") + NOTE_NATIONWIDE.format(n=st["nationwide"])).strip()
    st["seconds"] = round(time.time() - t0, 1)
    return rows, st


# --------------------------------------------------------------------------- JSearch (job-board aggregator)
DEFAULT_JSEARCH_QUERIES = ""  # each user adds their own (Search page → "Suggest searches from my Profile")

JSEARCH_HOSTS = {
    "rapidapi": ("https://jsearch.p.rapidapi.com/search-v2", lambda k: {"X-RapidAPI-Key": k, "X-RapidAPI-Host": "jsearch.p.rapidapi.com"}),
    "openwebninja": ("https://api.openwebninja.com/jsearch/search-v2", lambda k: {"x-api-key": k}),
}


JSEARCH_FREE_MONTHLY = 200   # requests a month on the free plans
WEEKS_PER_MONTH = 4.33       # run days a week x this = runs a month (search budget, spec section 11)


PLACE_IN = re.compile(r"\bin\s+(?:\{home\}|[A-Z][A-Za-z.]+)")   # "in Orlando, FL" / "in {home}" (not "in training")


def _strip_location_words(line):
    """'director it in {home}' / 'director it remote' / 'remote director it' -> 'director it'.
    Plain string handling (no slow patterns on what people type)."""
    words = line.split()
    low = [w.lower() for w in words]
    if len(words) >= 2 and low[-2:] == ["in", "{home}"]:
        return " ".join(words[:-2])
    for loc in (["work", "from", "home"], ["remote"]):
        n = len(loc)
        if len(words) > n and low[-n:] == loc:
            return " ".join(words[:-n])
        if len(words) > n and low[:n] == loc:
            return " ".join(words[n:])
    return " ".join(words)


def split_search_lines(text):
    """Old-style search lines -> (job phrases, exact searches).
    'director it in {home}' and 'director it remote' both become the phrase 'director it';
    a line naming another place ('cio in Orlando, FL', even with 'remote') stays an exact search."""
    phrases, exact, seen = [], [], set()
    for line in str(text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        p = _strip_location_words(line[:300])
        if p and not PLACE_IN.search(p):
            if p.lower() not in seen:
                seen.add(p.lower())
                phrases.append(p)
        else:
            exact.append(line)
    return phrases, exact


def run_days(cfg):
    return [d.strip()[:3].title() for d in str(cfg.get("days") or "Mon,Tue,Wed,Thu,Fri").split(",") if d.strip()] or ["Mon"]


def jsearch_plan(cfg, ctx, day=None):
    """Turn the user's job phrases into the actual job-board searches.
    Each phrase is searched near home and/or remote, following the Profile's work modes. If that is more
    than the monthly request budget allows, the searches take turns: each run does as many as fit, and
    the next run continues where the last one stopped."""
    phrases, _ = split_search_lines(cfg.get("jsearch_what") or "")
    exact = [l.strip() for l in str(cfg.get("jsearch_queries") or "").splitlines() if l.strip() and not l.strip().startswith("#")]
    searches, notes = [], []
    local_ok = ctx.allow_local and bool(ctx.home_city)
    if ctx.allow_local and not ctx.home_city and phrases:
        notes.append(SEARCH_NO_HOME_NOTE)
    places = [ctx.home_city] + ctx.areas if local_ok else []
    for ph in phrases:
        for place in places:
            searches.append({"phrase": ph, "mode": "near home", "q": SEARCH_NEAR_QUERY.format(phrase=ph, place=place),
                             "remote": False, "place": place})
        if ctx.allow_remote:
            searches.append({"phrase": ph, "mode": "remote", "q": SEARCH_REMOTE_QUERY.format(phrase=ph),
                             "remote": True, "place": ""})
    for line in exact:
        searches.append({"phrase": line, "mode": "exact", "q": line.replace("{home}", ctx.home_city or "United States"),
                         "remote": bool(re.search(r"\bremote\b", line, re.I))})
    pages = max(1, min(5, int(cfg.get("jsearch_pages") or 1)))
    days = run_days(cfg)
    runs_month = len(days) * WEEKS_PER_MONTH
    budget = int(cfg.get("jsearch_budget") or JSEARCH_FREE_MONTHLY)
    per_run = max(1, int(budget // (runs_month * pages)))
    total = len(searches)
    day = day or date.today()
    if total <= per_run:
        today, rotating = list(searches), False
    else:
        pos = days.index(DAYS_SHORT[day.weekday()]) if DAYS_SHORT[day.weekday()] in days else 0
        k = (day.toordinal() // 7) * len(days) + pos          # counts run days, so turns are even
        start = (k * per_run) % total
        today, rotating = [searches[(start + i) % total] for i in range(per_run)], True
    return {"searches": searches, "today": today, "per_run": per_run, "total": total, "rotating": rotating,
            "pages": pages, "budget": budget, "monthly": round(len(today) * pages * runs_month), "notes": notes,
            "modes": [m for m, ok in (("near home", local_ok), ("remote", ctx.allow_remote)) if ok]}


DAYS_SHORT = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def jsearch_queries(cfg, ctx):
    """The searches to run today (text only)."""
    return [s["q"] for s in jsearch_plan(cfg, ctx)["today"]]


def _jsearch_call(cfg, query, remote, page=1, pages=1, date_posted="month", radius_km=None):
    key = (cfg.get("jsearch_api_key") or "").strip()
    url, hdr = JSEARCH_HOSTS.get(cfg.get("jsearch_provider") or "rapidapi", JSEARCH_HOSTS["rapidapi"])
    params = {"query": query, "page": page, "num_pages": pages, "date_posted": date_posted, "country": "us"}
    if remote:
        params.update(remote_jobs_only="true", work_from_home="true")
    elif radius_km:
        params["radius"] = radius_km   # around the place in the query; JSearch passes it to Google as a hint
    try:
        return http(f"{url}?{urllib.parse.urlencode(params)}", headers=hdr(key), timeout=60)
    except ReaderError as e:
        if "HTTP 404" in str(e) and url.endswith("-v2"):  # older plans still use /search
            return http(f"{url[:-3]}?{urllib.parse.urlencode(params)}", headers=hdr(key), timeout=60)
        if "HTTP 401" in str(e) or "HTTP 403" in str(e):
            raise ReaderError(f"{e} — check the JSearch key and that the provider setting "
                              f"({cfg.get('jsearch_provider') or 'rapidapi'}) matches where you got it")
        if "HTTP 429" in str(e):
            raise ReaderError("JSearch says the monthly or hourly request limit is used up")
        raise


def jsearch_items(j):
    data = j.get("data") if isinstance(j, dict) else j
    if isinstance(data, dict):
        data = data.get("jobs") or data.get("results") or data.get("data") or []
    return data if isinstance(data, list) else []


def jsearch_where(ctx, x):
    """'local', 'remote' or None for one JSearch result (spec section 12)."""
    is_remote = bool(x.get("job_is_remote")) or "remote" in str(x.get("work_arrangement") or "").lower()
    loc = ", ".join(filter(None, [x.get("job_city"), x.get("job_state"), x.get("job_country")])) or x.get("job_location") or ""
    return ctx.where(loc, remote_flag=is_remote, loose_remote=False)


def jsearch_posted(x):
    d = parse_date(x.get("job_posted_at_datetime_utc") or x.get("job_posted_at_timestamp") or x.get("date_posted"))
    if d:
        return d
    rel = str(x.get("job_posted_at") or x.get("job_posted_human_readable") or "").lower()
    m = re.search(r"(\d+)\s*(hour|day|week|month)", rel)
    if "today" in rel or "just" in rel or (m and m.group(2) == "hour"):
        return date.today().isoformat()
    if m:
        n = int(m.group(1)) * {"day": 1, "week": 7, "month": 30}[m.group(2)]
        return (date.today() - timedelta(days=n)).isoformat()
    return ""


# Re-posting sites that copy jobs from elsewhere (often stale, sometimes scams). Links to these are
# skipped; the job is kept only if another link (employer or a known board) is available.
DEFAULT_JSEARCH_SKIP = """mysmartpros.com
dedyn.io
liveblog365.com
trabajo.org
hijobs.co.com
workopia.io
jobilize.com
jooble.org
bebee.com
jobleads.com
jobmesh.io
trabajos.univision.com"""


def _skip_list(cfg):
    return [s.strip().lower().lstrip("*.").lstrip(".") for s in str(cfg.get("jsearch_skip_sites", DEFAULT_JSEARCH_SKIP) or "").replace(",", "\n").splitlines() if s.strip()]


def _skipped_site(url, skip):
    host = urllib.parse.urlparse(url or "").netloc.lower().split(":")[0]
    return bool(host) and any(host == s or host.endswith("." + s) for s in skip)


def jsearch_link(x, skip=()):
    """Best apply link: the employer's own, then any allowed board, never a skipped site. '' if none."""
    opts = [o for o in (x.get("apply_options") or []) if o.get("apply_link") and not _skipped_site(o["apply_link"], skip)]
    direct = next((o["apply_link"] for o in opts if o.get("is_direct")), None)
    main = x.get("job_apply_link") if not _skipped_site(x.get("job_apply_link"), skip) else ""
    return direct or main or (opts[0]["apply_link"] if opts else "")


LINKEDIN_SOURCE = "JSearch (LinkedIn)"


def _is_linkedin_url(url):
    host = urllib.parse.urlparse(url or "").netloc.lower().split(":")[0]
    return host == "linkedin.com" or host.endswith(".linkedin.com")


def is_linkedin(x):
    """A job-board result that comes from LinkedIn (its publisher, or its only usable link)."""
    return "linkedin" in str(x.get("job_publisher") or "").lower() or _is_linkedin_url(x.get("job_apply_link"))


def linkedin_url(x):
    """The LinkedIn posting link for a LinkedIn result ('' if none)."""
    cands = [x.get("job_apply_link")] + [o.get("apply_link") for o in (x.get("apply_options") or [])]
    return next((u for u in cands if _is_linkedin_url(u)), "") or (x.get("job_apply_link") or "")


def linkedin_row(x):
    """LinkedIn doesn't permit showing its job details here, so a LinkedIn result keeps only the title,
    the company and a link to the posting. Nothing else from LinkedIn is stored or shown."""
    return {"company": (x.get("employer_name") or "").strip(), "title": re.sub(r"\s+", " ", x.get("job_title") or "").strip(),
            "location": "", "work_mode": "", "employment_type": "", "posted_date": "", "closing_date": "",
            "salary": "", "clearance": "", "sources": LINKEDIN_SOURCE, "link": "", "linkedin_link": linkedin_url(x),
            "fit": "", "fit_reason": "", "lane": "", "open_status": "Open", "description": ""}


def linkedin_only(sources_text):
    """True when a job's only source is LinkedIn (so nothing but its title, company and link is known)."""
    parts = [s.strip() for s in str(sources_text or "").replace(";", ",").split(",") if s.strip()]
    return bool(parts) and all(s == LINKEDIN_SOURCE for s in parts)


# what the one-time cleanup (after upgrading to the LinkedIn rules) empties on a watched LinkedIn-only job
LINKEDIN_CLEARED = ("location", "work_mode", "employment_type", "posted_date", "closing_date", "salary", "clearance",
                    "description", "fit_reason", "link")


def linkedin_cleanup_action(job, watch):
    """SPEC section 26: the one-time cleanup's decision for a stored job (sources, status, link).
    keep: not LinkedIn-only. remove (with its drafts): LinkedIn-only and not on the watchlist (status not in watch).
    reduce: LinkedIn-only and watched; set = the fields to write (details emptied, the link moved to linkedin_link)."""
    if not linkedin_only(job.get("sources")):
        return {"action": "keep", "set": {}}
    if job.get("status") not in watch:
        return {"action": "remove", "set": {}}
    return {"action": "reduce", "set": {**{f: "" for f in LINKEDIN_CLEARED}, "linkedin_link": job.get("link") or ""}}


def linkedin_view(job, on):
    """SPEC section 26: a stored job as the list shows it. LinkedIn off: a LinkedIn-only job is hidden (None) and no job
    shows its LinkedIn link. Every shown job gets linkedin_only."""
    only = linkedin_only(job.get("sources"))
    if not on and only:
        return None
    out = dict(job, linkedin_only=only)
    if not on:
        out["linkedin_link"] = ""
    return out


def jsearch_row(ctx, x, w, skip=()):
    city = ", ".join(filter(None, [x.get("job_city"), x.get("job_state")]))
    loc = city or x.get("job_location") or ""
    link = jsearch_link(x, skip)
    sal = x.get("job_salary_string") or ""
    if not sal and x.get("job_min_salary") and x.get("job_max_salary"):
        per = (x.get("job_salary_period") or "").lower()
        sal = f"${float(x['job_min_salary']):,.0f}–${float(x['job_max_salary']):,.0f}" + (f" /{per}" if per and per != "year" else "")
    hl = x.get("job_highlights") or {}
    extra = "\n\n".join(f"{k}:\n" + "\n".join("• " + i for i in v) for k, v in hl.items() if isinstance(v, list) and v)
    desc = (x.get("job_description") or "") + ("\n\n" + extra if extra and extra[:200] not in (x.get("job_description") or "") else "")
    posted = jsearch_posted(x)
    pub = x.get("job_publisher") or ""
    return make_row(ctx, company=x.get("employer_name") or "", title=x.get("job_title") or "", location=tidy_loc(loc), where=w,
                    link=link, posted=posted, description=desc, salary=sal,
                    employment_type=employment(x.get("job_employment_type")),
                    source="JSearch" + (f" ({pub})" if pub else ""))


def read_jsearch(cfg, ctx):
    st = {"name": "JSearch (job boards)", "type": "jsearch", "scanned": 0, "title_matches": 0, "kept": 0, "errors": [],
          "seconds": 0, "ok": True, "requests": 0}
    plan = jsearch_plan(cfg, ctx)
    if (cfg.get("jsearch_api_key") or "").strip() and not plan["today"]:
        st["skipped"] = "No jobs to look for yet. Add some on the Search page (or use “Suggest searches”)."
        return [], st
    if not (cfg.get("jsearch_api_key") or "").strip():
        st["skipped"] = "Add a JSearch API key on the Search page to include Indeed, LinkedIn, ZipRecruiter and other boards."
        return [], st
    t0 = time.time()
    pages = max(1, min(5, int(cfg.get("jsearch_pages") or 1)))
    date_posted = "week" if ctx.max_age <= 7 else "month"
    seen, rows, kept_ids = set(), [], set()
    skip = _skip_list(cfg)
    linkedin_on = bool(cfg.get("jsearch_linkedin"))
    st["skipped_sites"] = 0
    st["linkedin_dropped"] = 0
    st["lines"] = []
    if plan["rotating"]:
        st["note"] = f"Ran {len(plan['today'])} of {plan['total']} searches today (they take turns to stay within {plan['budget']} requests a month)."
    for s in plan["today"]:
        q, remote = s["q"], s["remote"]
        line = {"phrase": s["phrase"], "mode": s["mode"], "q": q, "returned": 0, "title_ok": 0, "kept": 0, "new": 0, "overlap": 0}
        st["lines"].append(line)
        li = len(st["lines"]) - 1
        try:
            j = _jsearch_call(cfg, q, remote, pages=pages, date_posted=date_posted,
                              radius_km=None if remote else ctx.radius_km)
        except ReaderError as e:
            st["errors"].append(str(e))
            if "limit" in str(e) or "key" in str(e):
                st["ok"] = False
                break
            continue
        st["requests"] += pages
        for x in jsearch_items(j):
            line["returned"] += 1
            jid = x.get("job_id") or x.get("job_uid") or (x.get("employer_name"), x.get("job_title"))
            if jid in seen:
                if jid in kept_ids:
                    line["overlap"] += 1   # useful, but an earlier search already kept it
                continue
            seen.add(jid)
            if is_linkedin(x) and not linkedin_on:
                st["linkedin_dropped"] += 1   # LinkedIn is off: dropped before anything is kept or shown
                continue
            st["scanned"] += 1
            if not ctx.title_ok(x.get("job_title")):
                continue
            st["title_matches"] += 1
            line["title_ok"] += 1
            posted = jsearch_posted(x)
            if not ctx.age_ok(posted):
                continue
            w = jsearch_where(ctx, x)
            if w and is_linkedin(x):
                rows.append({**linkedin_row(x), "_line": li})
                line["kept"] += 1
                kept_ids.add(jid)
                continue
            if w:
                if not jsearch_link(x, skip):
                    st["skipped_sites"] += 1   # only re-posting sites had it
                    if ctx._cur is not None and ctx.recording:
                        ctx._cur["skipsite"] = True
                    continue
                rows.append({**jsearch_row(ctx, x, w, skip), "_line": li})
                line["kept"] += 1
                kept_ids.add(jid)
    if st["errors"] and not rows and st["requests"] == 0:
        st["ok"] = False
    st["kept"] = len(rows)
    if st["skipped_sites"]:
        st["note"] = ((st.get("note") or "") + f" {st['skipped_sites']} skipped: only listed on re-posting sites you chose to skip.").strip()
    if st["linkedin_dropped"]:
        st["note"] = ((st.get("note") or "") + f" {st['linkedin_dropped']} LinkedIn result(s) left out (LinkedIn is off).").strip()
    st["seconds"] = round(time.time() - t0, 1)
    return rows, st


def test_source(name, cfg, ctx):
    """One small live call to prove a key works. Returns {ok, detail, sample}."""
    if name == "usajobs":
        if not cfg.get("usajobs_api_key") or not cfg.get("usajobs_email"):
            return {"ok": False, "detail": "Enter the USAJOBS key and the email you registered with."}
        hdr = {"Host": "data.usajobs.gov", "User-Agent": cfg["usajobs_email"], "Authorization-Key": cfg["usajobs_api_key"]}
        try:
            j = http("https://data.usajobs.gov/api/search?" + urllib.parse.urlencode(
                {"Keyword": "information technology", "ResultsPerPage": 5, "DatePosted": 7}), headers=hdr)
        except ReaderError as e:
            return {"ok": False, "detail": f"{e} — check the key and that the email matches the one you registered."}
        res = j.get("SearchResult") or {}
        items = [((i.get("MatchedObjectDescriptor") or {}).get("PositionTitle") or "") for i in res.get("SearchResultItems") or []]
        return {"ok": True, "detail": f"USAJOBS key works · {res.get('SearchResultCountAll', 0)} IT postings this week",
                "sample": items[:3]}
    if name == "jsearch":
        if not cfg.get("jsearch_api_key"):
            return {"ok": False, "detail": "Enter the JSearch key."}
        try:
            j = _jsearch_call(cfg, f"director information technology in {ctx.home_city or 'United States'}", False)
        except ReaderError as e:
            return {"ok": False, "detail": str(e)}
        data = jsearch_items(j)
        out = {"ok": True, "detail": f"JSearch key works ({cfg.get('jsearch_provider') or 'rapidapi'}) · {len(data)} results · used 1 request",
               "sample": [f"{x.get('job_title')} — {x.get('employer_name')}" for x in data[:3]]}
        if not data:  # show the shape so a format change is easy to spot
            out["response_keys"] = list(j.keys())[:15] if isinstance(j, dict) else str(type(j))
        else:
            out["job_fields"] = sorted(data[0].keys())[:60]
        return out
    return {"ok": False, "detail": "Unknown source"}
