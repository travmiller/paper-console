#!/usr/bin/env python3
"""Build app/data/quotes.json from Wikiquote, merged with the existing corpus.

Source: English Wikiquote (CC BY-SA 4.0):
  1. Every "Quote of the day" page (curated, since 2004).
  2. Theme pages (Hope, Friendship, Curiosity...) chosen to suit a daily quote
     printed at home. Each theme page lists quotes with an attribution line.

Everything is filtered: English, receipt length, no slurs or graphic violence,
and attributed to a linked person.

The finished set is kept light and fun (see fun_quote): no politics, dogma,
war, song lyrics or self-help filler, nothing that starts mid-thought, short
verse only, and at most MAX_PER_AUTHOR quotes per person. On top of that, every
quote was read by hand: only quotes listed (by fingerprint) in quotes_keep.txt
make it in, and quotes_fixes.tsv corrects typos, stripped apostrophes and
attributions. Both files sit next to this script.

Usage:
    ./.venv/bin/python scripts/datasets/build_quotes.py --cache /tmp/quotes-cache

Downloads are cached, so re-running only rebuilds the output file.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import time
import unicodedata
from pathlib import Path

import requests

USER_AGENT = "PaperConsoleDatasetBuilder/1.0 (offline receipt printer dataset)"
API = "https://en.wikiquote.org/w/api.php"
MIN_LEN = 25
MAX_LEN = 240  # characters; longer quotes make for a very long receipt
MAX_PER_AUTHOR = 15  # across the whole set
MAX_FUN_LEN = 200
MAX_VERSE_LINES = 4
HERE = Path(__file__).resolve().parent
KEEP_FILE = HERE / "quotes_keep.txt"
FIXES_FILE = HERE / "quotes_fixes.tsv"

THEMES = """
Ability Action Adventure Advice Age Ambition Animals Architecture Art Autumn Beauty
Belief Birds Books Bravery Calm Cats Certainty Change Character Cheerfulness Childhood
Children Cities Clouds Coffee Comfort Common_sense Compassion Confidence Conversation
Cooking Courage Courtesy Craft Creativity Curiosity Dance Dawn Day Decisions Design
Determination Discovery Dogs Doubt Dreams Earth Education Effort Encouragement Endurance
Energy Enthusiasm Excellence Experience Experiment Exploration Failure Faith Family Fear
Flowers Food Forgiveness Freedom Friendship Fun Future Gardens Generosity Genius Gentleness
Goals Goodness Gratitude Growth Habit Happiness Hard_work Health Helping Holidays Home
Honesty Hope Hospitality Humility Humor Ideas Imagination Independence Ingenuity Inspiration
Integrity Invention Joy Journey Kindness Knowledge Laughter Leadership Learning Leisure Letters
Libraries Life Light Listening Love Luck Mathematics Memory Mind Mistakes Moderation Moon
Morning Motivation Mountains Music Nature Neighbors Night Novelty Ocean Old_age Opportunity
Optimism Originality Painting Passion Past Patience Peace Perseverance Persistence Philosophy
Photography Planning Play Poetry Possibility Practice Present Progress Purpose Questions Rain
Reading Reason Rest Rivers Science Sea Seasons Self-reliance Silence Simplicity Sky Sleep
Smiles Snow Solitude Space Spring Stars Stories Strength Success Summer Sun Talent Tea
Teaching Thought Time Tools Travel Trees Truth Understanding Walking Water Weather Wind
Winter Wisdom Wonder Words Work Writing Youth
""".split()

# Quotes containing these are dropped: slurs, graphic violence, and the like.
BLOCKLIST = re.compile(
    r"\b(nigg\w*|negro\w*|fag\w*|retard\w*|kike|spic|chink|whore\w*|slut\w*|cunt\w*|"
    r"rape\w*|raping|murder\w*|slaughter\w*|massacre\w*|genocide|torture\w*|kill\w*|"
    r"exterminat\w*|hitler|nazi\w*|fuck\w*|shit\w*|bitch\w*|suicide|corpse\w*)\b",
    re.I,
)

# The most common English words; a quote must lean on them to count as English.
ENGLISH = set("""
a about after all also an and any are as at be because been but by can could day do even
for from get give go good have he her him his how i if in into is it its just know like
life love make man me more most my never new no not now of on one only or other our out
people say see she so some such take than that the their them then there these they thing
think this those time to two up us use very want was way we well were what when which who
why will with without world would year you your never always every nothing must may shall
""".split())

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "app" / "data" / "quotes.json"

session = requests.Session()
session.headers["User-Agent"] = USER_AGENT


def api(params: dict, attempts: int = 30) -> dict:
    params = {"format": "json", "formatversion": "2", **params}
    for attempt in range(attempts):
        try:
            r = session.get(API, params=params, timeout=60)
            if r.status_code == 429:
                time.sleep(int(r.headers.get("retry-after", 20)) + 2)
                continue
            r.raise_for_status()
            return r.json()
        except requests.RequestException:
            if attempt == attempts - 1:
                raise
            time.sleep(5 * (attempt + 1))
    raise RuntimeError("giving up")


def list_qotd_titles(cache: Path) -> list[str]:
    path = cache / "qotd_titles.json"
    if path.exists():
        return json.loads(path.read_text())
    titles, cont = [], {}
    while True:
        data = api(
            {
                "action": "query",
                "list": "allpages",
                "apnamespace": 4,
                "apprefix": "Quote of the day/",
                "aplimit": 500,
                **cont,
            }
        )
        titles += [p["title"] for p in data["query"]["allpages"]]
        if "continue" not in data:
            break
        cont = {"apcontinue": data["continue"]["apcontinue"]}
    # Day pages only: "Quote of the day/Month D, YYYY"
    day = re.compile(r"/[A-Z][a-z]+ \d{1,2}, \d{4}$")
    titles = [t for t in titles if day.search(t)]
    path.write_text(json.dumps(titles))
    return titles


def fetch_wikitext(titles: list[str], cache_file: Path, label: str) -> dict[str, str]:
    known: dict[str, str] = json.loads(cache_file.read_text()) if cache_file.exists() else {}
    todo = [t for t in dict.fromkeys(titles) if t not in known]
    print(f"[quotes] {label}: {len(known)} cached, {len(todo)} to fetch", flush=True)
    for i in range(0, len(todo), 50):
        batch = todo[i : i + 50]
        data = api(
            {
                "action": "query",
                "prop": "revisions",
                "rvprop": "content",
                "rvslots": "main",
                "redirects": 1,
                "titles": "|".join(batch),
            }
        )
        query = data.get("query", {})
        # Map requested titles through normalization and redirects.
        alias = {t: t for t in batch}
        for key in ("normalized", "redirects"):
            for item in query.get(key, []):
                for src, dst in list(alias.items()):
                    if dst == item["from"]:
                        alias[src] = item["to"]
        content = {}
        for page in query.get("pages", []):
            revs = page.get("revisions") or []
            if revs:
                content[page["title"]] = revs[0]["slots"]["main"].get("content", "")
        for t in batch:
            known[t] = content.get(alias[t], "")
        if (i // 50) % 10 == 0:
            cache_file.write_text(json.dumps(known))
            print(f"[quotes] {label}: {i + len(batch)}/{len(todo)}", flush=True)
        time.sleep(1.5)
    cache_file.write_text(json.dumps(known))
    return known


# --- Wikitext cleanup ---------------------------------------------------------

_COMMENT = re.compile(r"<!--.*?-->", re.S)
_REF = re.compile(r"<ref[^>/]*/>|<ref[^>]*>.*?</ref>", re.S | re.I)
_BR = re.compile(r"<br\s*/?>", re.I)
_TAG = re.compile(r"</?[a-z][^>]*>", re.I)
_FILE = re.compile(r"\[\[(?:File|Image):[^\]]*(?:\[\[[^\]]*\]\][^\]]*)*\]\]", re.I)
_LINK = re.compile(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]")
_EXT_LINK = re.compile(r"\[https?://\S+\s*([^\]]*)\]")
_TEMPLATE = re.compile(r"\{\{[^{}]*\}\}")
_WS = re.compile(r"\s+")


def clean(text: str) -> str:
    text = _COMMENT.sub("", text)
    text = _REF.sub("", text)
    text = _BR.sub(" \x00 ", text)  # verse line breaks survive cleanup
    text = _FILE.sub("", text)
    for _ in range(3):
        text = _TEMPLATE.sub("", text)
    text = _LINK.sub(r"\1", text)
    text = _EXT_LINK.sub(r"\1", text)
    text = _TAG.sub("", text)
    text = text.replace("'''", "").replace("''", "")
    text = html.unescape(text).replace(" ", " ")
    text = _WS.sub(" ", text).strip()
    text = re.sub(r"\s*\x00\s*", "\n", text).strip("\n")
    return text.strip(" ~:\n")


_QOTD_TEMPLATE = re.compile(
    r"\|\s*quote\s*=(?P<quote>.*?)\|\s*author\s*=(?P<author>.*?)(?:\n\}\}|\}\}\s*\n)", re.S
)
_QOTD_OLD = re.compile(r"^(?P<quote>.*?)(?:<p>|\n)\s*<small>\s*~?(?P<author>.*?)~?\s*</small>", re.S)


def parse_qotd(wikitext: str) -> tuple[str, str] | None:
    m = _QOTD_TEMPLATE.search(wikitext) or _QOTD_OLD.search(wikitext)
    if not m:
        return None
    quote = clean(m.group("quote"))
    author_raw = m.group("author")
    # "Author ~<br/><small>as quoted in</small> ..." -> first part only
    author_raw = re.split(r"~|<small>|<br", author_raw, maxsplit=1)[0]
    author = clean(author_raw)
    if not quote or not author:
        return None
    return quote, author


_STOP_SECTIONS = re.compile(
    r"^(disputed|misattributed|attributed|quotes about|about |external links|see also|"
    r"sources|references|notes|dialogue|cast|taglines|bibliography|works|further reading)",
    re.I,
)


_PERSON_LINK = re.compile(r"^\s*\[\[([^\]|#:]+)(?:\|([^\]]+))?\]\]")


def parse_theme_page(wikitext: str) -> list[tuple[str, str]]:
    """(quote, author) pairs from a theme page.

    Entries look like:
        * Quote text
        ** [[Author]], ''Source'' (year)
    or, for translations:
        * ''Original''
        ** Translation
        ** [[Author]], ...
    The author is the page linked at the start of an attribution line.
    """
    pairs = []
    quote = None
    sub_lines: list[str] = []
    stopped = False

    def finish():
        if quote is None:
            return
        author = None
        translation = None
        for sub in sub_lines:
            match = _PERSON_LINK.match(sub)
            if match:
                author = clean(match.group(2) or match.group(1))
                break
            if translation is None:
                translation = clean(sub)
        if author:
            pairs.append((translation or quote, author))

    for line in wikitext.splitlines():
        heading = re.match(r"^(=+)\s*(.*?)\s*\1\s*$", line)
        if heading:
            finish()
            quote, sub_lines = None, []
            stopped = bool(_STOP_SECTIONS.match(clean(heading.group(2))))
            continue
        if stopped:
            continue
        if line.startswith("**"):
            if quote is not None:
                sub_lines.append(line.lstrip("*"))
        elif line.startswith("*"):
            finish()
            quote, sub_lines = clean(line.lstrip("*")), []
    finish()
    return pairs


# --- Filtering ------------------------------------------------------------------

_BAD = re.compile(r"[{}\[\]|=<>]|https?:|\bp\.\s*\d|\bISBN\b|\bch(?:apter)?\.\s*\d|\(\d{4}\)\s*$")


def good_quote(text: str) -> bool:
    if not (MIN_LEN <= len(text) <= MAX_LEN) or text.count("\n") > 7:
        return False
    if _BAD.search(text):
        return False
    letters = sum(ch.isalpha() for ch in text)
    if letters < 0.7 * len(re.sub(r"\s", "", text)):
        return False
    # English-ish: mostly Latin script
    latin = sum(1 for ch in text if ch.isascii() or unicodedata.name(ch, "").startswith(("LATIN", "EM DASH", "EN DASH", "LEFT", "RIGHT", "HORIZONTAL")))
    if latin < 0.95 * len(text):
        return False
    if not text[0].isupper() and text[0] not in "\"'\u201c\u2018":
        return False
    if BLOCKLIST.search(text):
        return False
    words = re.findall(r"[a-z']+", text.lower())
    common = sum(1 for w in words if w in ENGLISH)
    if common < 2 or common < 0.25 * len(words):
        return False
    return True


# --- Keeping it light ---------------------------------------------------------

# Politicians and strongmen, motivational-poster writers, and songwriters whose
# lyrics are still under copyright.
SKIP_AUTHORS = {
    "Donald Trump", "Adolf Hitler", "Joseph Stalin", "Benito Mussolini", "Mao Zedong",
    "Vladimir Lenin", "Karl Marx", "Jordan Peterson", "Andrew Jackson", "Otto von Bismarck",
    "Byron Pulsifer", "Byron Roberts", "Napoleon Hill", "Tony Robbins", "Wayne Dyer",
    "Brian Tracy", "Zig Ziglar", "Les Brown", "Deepak Chopra", "Robin Sharma",
    "Stephen Covey", "Denis Waitley", "Norman Vincent Peale", "Jim Rohn", "Og Mandino",
    "Joel Osteen", "Rhonda Byrne", "Louise Hay", "Abdelnasser Abdelfattah",
    "Kate Bush", "Mike Scott", "Carole King", "Paul McCartney", "Paul Simon",
    "George Harrison", "Warren Zevon", "Bob Dylan", "Leonard Cohen", "Natalie Merchant",
    "Billie Eilish", "Kurt Cobain", "Michael Jackson", "Bob Marley", "John Fogerty",
    "Eric Carmen", "Greta Gaines", "Alessia Cara", "Avril Lavigne", "Sydney Carter",
    "Catherine Pulsifer", "Cathy Pulsifer", "C. Pulsifer", "Anthony Robbins",
}
SONGWRITERS = {"John Lennon", "Cole Porter", "Yip Harburg", "Irving Caesar"}  # prose is fine, lyrics are not

# Starts that only make sense with the sentence before them.
_MID_THOUGHT = re.compile(
    r"^[\"'“‘]?(and|but|yet|or|nor|so|for|then|thus|hence|of course|also|this|these|those|"
    r"(he|she|they|his|her|their)(?!\s+(who|that|whom)\b))\b",
    re.I,
)
_HEAVY = re.compile(
    r"\b(war|wars|warfare|battle\w*|blood\w*|weapon\w*|guns?|bullet\w*|revolver\w*|bomb\w*|soldier\w*|army|armies|"
    r"enem(y|ies)|slave\w*|tyran\w*|despot\w*|totalitarian\w*|fascis\w*|communis\w*|socialis\w*|capitalis\w*|"
    r"marxis\w*|democrat\w*|republican\w*|patriarch\w*|abortion|christ\w*|jesus|allah|lord|scripture\w*|"
    r"gospel\w*|bible|church\w*|salvation|sins?|sinners?|damn\w*|hell|satan|devil\w*|holy|divine|prayers?|"
    r"quran|koran|apostle\w*|messiah|heresy|heretic\w*|infidel\w*)\b",
    re.I,
)


def tidy(text: str) -> str:
    """Fix glitches from the wiki markup: "habit ;", "When , the", "Translation: "."""
    text = text.replace("\u00ad", "")
    text = re.sub(r"^(Variant )?[Tt]ranslation: ", "", text.strip())
    text = re.sub(r"[ \t]+([,;:!?])", r"\1", text)
    text = re.sub(r"\. \. \.", "...", text)
    text = re.sub(r"\n{2,}", "\n", text)
    text = text.strip()
    if text.count('"') % 2 == 1:  # an unmatched wrapping quote mark
        if text.startswith('"'):
            text = text[1:]
        elif text.endswith('"'):
            text = text[:-1]
    return text.strip()


# Spellings of the same person, merged so the per-author cap and the printed
# byline are consistent.
AUTHOR_ALIASES = {
    "Ralph Emerson": "Ralph Waldo Emerson",
    "Bernard Shaw": "George Bernard Shaw",
    "George Shaw": "George Bernard Shaw",
    "Elizabeth Browning": "Elizabeth Barrett Browning",
    "Robert Stevenson": "Robert Louis Stevenson",
    "Oliver Wendell Holmes, Sr.": "Oliver Wendell Holmes Sr.",
    "Oliver Wendell Holmes, Jr.": "Oliver Wendell Holmes Jr.",
    "Pearl Buck": "Pearl S. Buck",
    "Louisa Alcott": "Louisa May Alcott",
    "Leibniz, Gottfried Wilhelm": "Gottfried Wilhelm Leibniz",
    "Gottfried Leibniz": "Gottfried Wilhelm Leibniz",
    "Kurt Vonnegut, Jr.": "Kurt Vonnegut",
    "Kurt Vonnegut Jr.": "Kurt Vonnegut",
    "Shakespeare": "William Shakespeare",
    "Laozi": "Lao Tzu",
    "Montaigne": "Michel de Montaigne",
    "Micheleyquem Montaigne": "Michel de Montaigne",
    "Philip Stanhope, 4th Earl of Chesterfield": "Lord Chesterfield",
    "Philip Dormer Stanhope, 4th Earl of Chesterfield": "Lord Chesterfield",
    "John Buchan, 1st Baron Tweedsmuir": "John Buchan",
    "John Lubbock, 1st Baron Avebury": "John Lubbock",
    "Thomas Babington Macaulay, 1st Baron Macaulay": "Thomas Babington Macaulay",
    "Thomas Sackville, 1st Earl of Dorset": "Thomas Sackville",
    "Tenzin Gyatso, 14th Dalai Lama": "Dalai Lama",
    "Tenzin Gyatso, the 14th Dalai Lama": "Dalai Lama",
    "Marguerite Gardiner, Countess of Blessington": "Lady Blessington",
    "Lord Tennyson": "Alfred, Lord Tennyson",
    "Alfred Tennyson": "Alfred, Lord Tennyson",
    "Lord Alfred Tennyson": "Alfred, Lord Tennyson",
    "Syrus": "Publilius Syrus",
    "Publius Syrus": "Publilius Syrus",
    "Huxley": "Thomas Henry Huxley",
    "Hogg": "James Hogg",
    "Steele": "Richard Steele",
    "Waller": "Edmund Waller",
    "Marquis De Vauvenargues": "Vauvenargues",
    "Marquis Vauvenargues": "Vauvenargues",
    "Luc de Clapiers, Marquis de Vauvenargues": "Vauvenargues",
    "Martin Luther King": "Martin Luther King Jr.",
    "Martin Luther King, Jr.": "Martin Luther King Jr.",
    "Edgar Allen Poe": "Edgar Allan Poe",
    "Napoleon": "Napoleon Bonaparte",
    "Napoleon I": "Napoleon Bonaparte",
    "Napoleon I of France": "Napoleon Bonaparte",
    "Ben Franklin": "Benjamin Franklin",
    "Gilbert K. Chesterton": "G. K. Chesterton",
    "Fyodor Dostoyevsky": "Fyodor Dostoevsky",
    "Phillip K. Dick": "Philip K. Dick",
    "Herman Hesse": "Hermann Hesse",
    "Vaclav Havel": "Václav Havel",
    "Dag Hammarskjold": "Dag Hammarskjöld",
    "Somerset Maugham": "W. Somerset Maugham",
    "Antoine de Saint Exupéry": "Antoine de Saint-Exupéry",
    "Khalil Gibran": "Kahlil Gibran",
    "Johann Wolfgang Von Goethe": "Johann Wolfgang von Goethe",
    "Goethe": "Johann Wolfgang von Goethe",
    "Mohandas Karamchand Gandhi": "Mahatma Gandhi",
    "Bishop Berkeley": "George Berkeley",
    "James Barrie": "J. M. Barrie",
    "Corneille": "Pierre Corneille",
    "Ennius": "Quintus Ennius",
    "Desiderius Erasmus": "Erasmus",
    "Desiderius Erasmus of Rotterdam": "Erasmus",
    "La Fontaine": "Jean de La Fontaine",
    "Jean de la Fontaine": "Jean de La Fontaine",
    "Nhat Hanh": "Thich Nhat Hanh",
    "Eugene Ionesco": "Eugène Ionesco",
    "Georg Lichtenberg": "Georg Christoph Lichtenberg",
    "Edna Millay": "Edna St. Vincent Millay",
    "Anais Nin": "Anaïs Nin",
    "Lawrence Peter": "Laurence J. Peter",
    "Robert Pirsig": "Robert M. Pirsig",
    "La Rochefoucauld": "François de La Rochefoucauld",
    "Franklin Roosevelt": "Franklin D. Roosevelt",
    "Henry Thoreau": "Henry David Thoreau",
    "Jane Wagner for Lily Tomlin": "Lily Tomlin",
    "Jane Wagner & Lily Tomlin": "Lily Tomlin",
    "Martin Tupper": "Martin Farquhar Tupper",
    "W. B. Yeats": "William Butler Yeats",
    "Henry Van Dyke": "Henry van Dyke",
    "Leo F. Buscaglia": "Leo Buscaglia",
    "Gautama Buddha": "Buddha",
    "William Henry Davies": "W. H. Davies",
    "Nietzsche": "Friedrich Nietzsche",
    "Heine of Alfred de Musset": "Heinrich Heine",
    "St. Augustine of Hippo": "Augustine of Hippo",
    "Augustine": "Augustine of Hippo",
    "Henri Beyle": "Stendhal",
    "Arthur Wellesley, 1st Duke of Wellington": "Duke of Wellington",
    "Henry James, Jr.": "Henry James",
    "Robert Gascoyne-Cecil, 3rd Marquess of Salisbury": "Lord Salisbury",
}


def tidy_author(author: str) -> str:
    author = re.sub(r"[\u200e\u200f]", "", author).strip().rstrip(",").strip()
    author = re.sub(r"\b([A-Z])\.(?=[A-Z])", r"\1. ", author)  # "E.M." -> "E. M."
    author = re.sub(r"\s*\((TV series|writer|author|comedian)\)", "", author)
    return AUTHOR_ALIASES.get(author, author)


def fun_quote(text: str, author: str) -> bool:
    if author in SKIP_AUTHORS or (author in SONGWRITERS and "\n" in text):
        return False
    if len(text) > MAX_FUN_LEN or text.count("\n") >= MAX_VERSE_LINES:
        return False
    if _MID_THOUGHT.search(text) or _HEAVY.search(text):
        return False
    if re.search(r"(^|\s)[,;:]|\(\s*\)|…$|\.\.\.$", text):
        return False
    return True


def fingerprint(text: str) -> str:
    import hashlib
    return hashlib.sha1(norm_key(text).encode()).hexdigest()[:10]


def load_keep() -> set[str]:
    """Fingerprints of the hand-picked quotes (first token of each line)."""
    return {line.split()[0] for line in KEEP_FILE.read_text().splitlines() if line.strip() and not line.startswith("#")}


def load_fixes() -> dict[str, tuple[str, str | None]]:
    """fingerprint of the tidied original -> (new text, new author or None).

    In the file, " / " marks a line break in verse.
    """
    fixes = {}
    for line in FIXES_FILE.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        fp, text, *author = line.split("\t")
        fixes[fp] = (text.replace(" / ", "\n"), author[0] if author and author[0] else None)
    return fixes


def finish(text: str, author: str, fixes: dict) -> tuple[str, str]:
    """Tidy a quote and apply its hand fix, if any."""
    text = tidy(text)
    fix = fixes.get(fingerprint(text))
    if fix:
        text, author = fix[0], fix[1] or author
    return text, tidy_author(author)


def good_author(author: str) -> bool:
    return 2 <= len(author) <= 50 and not re.search(r"[{}\[\]|=<>]|\d{3}", author)


def norm_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()
    args.cache.mkdir(parents=True, exist_ok=True)

    existing = json.loads(OUT.read_text())
    original = [q for q in existing if q.get("source") != "wikiquote"]

    titles = list_qotd_titles(args.cache)
    qotd_pages = fetch_wikitext(titles, args.cache / "qotd_pages.json", "quote-of-the-day pages")
    qotd = [r for r in (parse_qotd(t) for t in qotd_pages.values() if t) if r]
    print(f"[quotes] parsed {len(qotd)} quote-of-the-day entries", flush=True)

    out: list[dict] = []
    seen: set[str] = set()

    def add(text: str, author: str, source: str | None) -> bool:
        key = norm_key(text)
        if not key or key in seen:
            return False
        seen.add(key)
        entry = {"quoteText": text, "quoteAuthor": author}
        if source:
            entry["source"] = source
        out.append(entry)
        return True

    for q in original:
        add(q["quoteText"], q.get("quoteAuthor", ""), q.get("source"))
    n_original = len(out)

    for quote, author in qotd:
        if good_quote(quote) and good_author(author):
            add(quote, author, "wikiquote")
    n_qotd = len(out) - n_original

    theme_titles = [t.replace("_", " ") for t in THEMES]
    theme_pages = fetch_wikitext(theme_titles, args.cache / "theme_pages.json", "theme pages")
    # No per-author cap here: the hand-picked keep list decides, and a cap that
    # depends on what came before would make rebuilds drop picked quotes.
    for title in theme_titles:
        for quote, author in parse_theme_page(theme_pages.get(title) or ""):
            if good_quote(quote) and good_author(author):
                add(quote, author, "wikiquote")
    n_themes = len(out) - n_original - n_qotd

    keep, fixes = load_keep(), load_fixes()
    per_person: dict[str, int] = {}
    fun: list[dict] = []
    dropped: list[str] = []
    kept: set[str] = set()
    for q in out:
        text, author = finish(q["quoteText"], q.get("quoteAuthor", ""), fixes)
        fp = fingerprint(text)
        if fp not in keep or fp in kept:  # tidy() can turn two entries into one
            continue
        if not fun_quote(text, author) or (author and per_person.get(author, 0) >= MAX_PER_AUTHOR):
            dropped.append(f"{author}: {text[:60]}")
            continue
        per_person[author] = per_person.get(author, 0) + 1
        kept.add(fp)
        q["quoteText"], q["quoteAuthor"] = text, author
        fun.append(q)
    print(f"[quotes] kept {len(fun)} of {len(out)} after the hand-picked light-and-fun pass", flush=True)
    for line in dropped:
        print(f"[quotes] hand-picked but filtered out: {line}", flush=True)
    missing = len(keep) - len(fun) - len(dropped)
    if missing:
        print(f"[quotes] {missing} hand-picked fingerprints matched nothing", flush=True)
    out = fun

    # One quote per line: compact for the Pi to load, readable in a diff.
    OUT.write_text(
        "[\n" + ",\n".join(json.dumps(q, ensure_ascii=False) for q in out) + "\n]\n",
        encoding="utf-8",
    )
    print(
        f"[quotes] wrote {len(out)} quotes: {n_original} existing, "
        f"{n_qotd} quote-of-the-day, {n_themes} from theme pages",
        flush=True,
    )


if __name__ == "__main__":
    main()
