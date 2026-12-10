#!/usr/bin/env python3
"""Build app/data/history/ from Wikipedia's "On this day" feed.

Source: Wikimedia REST API feed/onthisday (English Wikipedia), CC BY-SA 4.0.
Only events are kept: Wikipedia's curated "selected anniversaries" plus the full
events list. Paper Console prints these first thing in the morning, so the set is
kept light: wars, disasters, crimes and deaths are dropped, near-duplicate
wordings of one event are merged, and cheerful events (firsts, inventions,
premieres, launches, discoveries) are marked "highlight" so they print first.

Usage:
    ./.venv/bin/python scripts/datasets/build_history.py --cache /tmp/history-cache
    ./.venv/bin/python scripts/datasets/build_history.py --refilter

Downloads are cached, so re-running only rebuilds the output files. --refilter
applies an updated GRIM list to the files already in app/data/history/ without
downloading anything.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

import requests

USER_AGENT = "PaperConsoleDatasetBuilder/1.0 (offline receipt printer dataset)"
FEED_URL = "https://en.wikipedia.org/api/rest_v1/feed/onthisday/all/{mm:02d}/{dd:02d}"
DAYS_IN_MONTH = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
KINDS = ("selected", "events")
MAX_TEXT = 320  # characters; longer entries are dropped (too long for a receipt)

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = ROOT / "app" / "data" / "history"

session = requests.Session()
session.headers["User-Agent"] = USER_AGENT


def _get_json(url: str, params: dict | None = None, attempts: int = 30) -> dict:
    for attempt in range(attempts):
        try:
            response = session.get(url, params=params, timeout=30)
            if response.status_code == 429:
                time.sleep(int(response.headers.get("retry-after", 20)) + 2)
                continue
            response.raise_for_status()
            return response.json()
        except requests.RequestException:
            if attempt == attempts - 1:
                raise
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"giving up on {url}")


def _slim(entry: dict) -> dict:
    return {
        "text": entry.get("text", ""),
        "year": entry.get("year"),
    }


def fetch_days(cache: Path) -> dict:
    days_dir = cache / "days"
    days_dir.mkdir(parents=True, exist_ok=True)
    result = {}
    for month, count in enumerate(DAYS_IN_MONTH, 1):
        for day in range(1, count + 1):
            path = days_dir / f"{month:02d}-{day:02d}.json"
            if not path.exists():
                raw = _get_json(FEED_URL.format(mm=month, dd=day))
                slim = {kind: [_slim(e) for e in raw.get(kind, [])] for kind in KINDS}
                path.write_text(json.dumps(slim, ensure_ascii=False))
                time.sleep(1.0)
            result[(month, day)] = json.loads(path.read_text())
        print(f"[history] fetched month {month}", flush=True)
    return result


_WS = re.compile(r"\s+")

# Anything matching GRIM is left out entirely.
GRIM = re.compile(r"""\b(
  kill\w* | die[sd]? | dying | death\w* | dead | deadl\w* | fatal\w* | murder\w* | massacre\w* | slaughter\w*
| genocide\w* | holocaust | pogrom\w* | atrocit\w* | extermination | concentration\ camp\w* | ethnic\ cleansing
| execut(e|ed|es|ion|ions) | hang(ed|ing) | behead\w* | burn(ed|t)\ at\ the\ stake | lynch\w* | assassinat\w* | suicide\w*
| bomb\w* | shoot\w* | shot | gunm\w* | gunfire | stab\w* | terror\w* | hostage\w* | hijack\w* | kidnap\w*
| war | wars | warfare | battle\w* | invade\w* | invasion\w* | siege\w* | besieg\w* | attack\w* | raid\w* | air\ ?strike\w*
| ambush\w* | bombard\w* | shell(ed|ing) | torpedo\w* | sunk | sinks? | sank | scuttle\w* | sack(ed|s)?\ of | defeat\w*
| surrender\w* | army | armies | troops | soldiers | militar\w* | insurg\w* | insurrection\w* | rebel\w* | revolt\w*
| uprising\w* | riot\w* | coup\w* | junta | crash\w* | collid\w* | derail\w* | explosion\w* | explod\w* | disaster\w*
| catastroph\w* | tragedy | tragic | earthquake\w* | tsunami\w* | hurricane\w* | typhoon\w* | cyclone\w* | tornado\w*
| flood\w* | famine\w* | epidemic\w* | pandemic\w* | plague | outbreak\w* | virus\w* | COVID\S* | fire | fires | blaze
| burn(s|ed)?\ down | destroy\w* | devastat\w* | victims? | casualt\w* | wound\w* | injur\w* | perish\w* | arrest\w*
| imprison\w* | prison\w* | sentenced | trial | convicted | persecut\w* | deport\w* | expel\w* | expuls\w* | forcibl\w*
| slave\w* | torture\w* | rape\w* | abuse\w* | scandal\w* | cover-up | nuclear\ (test|weapon)\w* | atomic\ bomb | missile\w*
| Nazi\w* | Gestapo | SS | Luftwaffe | Wehrmacht | Taliban | al-Qaeda | ISIS | Islamic\ State | IRA
| overr(an|un)\w* | militant\w* | guerrill\w* | blackface | minstrel\w* | communist\w* | martial\ law
| crackdown | purge\w* | annex\w* | occup(y|ied|ation) | deposed | overthr\w* | abdicat\w* | rebellion | mutin\w*
| conflict\w* | intifada | apartheid | segregat\w* | sanction\w* | embargo\w* | refugee\w* | dictator\w* | regime\w*
| clash\w* | violen\w* | unrest | ceasefire | armistice | Hamas | Hezbollah | Gaza | West\ Bank | Palestin\w* | Israel\w*
| fascis\w* | Ku\ Klux\ Klan | racis\w* | martyr\w* | weapon\w* | warships? | infantry | regiments? | assault\w*
| abortion\w* | cartel\w* | crimes? | criminal\w* | jail\w* | disappear\w* | missing | accident\w* | wreck\w* | capsiz\w*
| evacuat\w* | poison\w* | cancer | Ebola | AIDS | HIV | disease\w* | erupt\w* | crisis | protest(s|ed|ers?|ing)?
| revolution(s|ary|aries)? | strikes? | strikers | assassin\w* | gunpoint | hostil\w* | combat\w* | rioters?
)\b""", re.I | re.X)

# Cheerful subjects: firsts, inventions, culture, space, nature, sport.
DELIGHT = re.compile(r"""\b(
  first | invent\w* | patent\w* | discover\w* | premiere\w* | debut\w* | unveil\w* | launch\w* | open(s|ed)?
| inaugurat\w* | record | records | publish\w* | founded | introduc\w* | perform\w* | broadcast\w* | released?
| film | movie | album | song | musical | opera | ballet | play | novel | book | comic | cartoon | magazine
| museum | zoo | library | park | garden | bridge | tower | statue | cathedral | telescope | observatory
| comet | moon | planet | asteroid | satellite | spacecraft | astronaut\w* | rocket | orbit\w* | lunar | Mars | Venus
| Jupiter | Saturn | flight | flew | balloon | airship | aircraft | airplane | train | railway | subway | automobile
| bicycle | telephone | telegraph | radio | television | computer | internet | website | video\ game | game | toy
| photograph\w* | camera | dinosaur\w* | fossil\w* | species | elephant | whale | panda | dog | cat
| Olympic\w* | World\ Cup | championship | marathon | summit | climb\w* | expedition | explor\w* | circumnavigat\w*
| voyage | festival | celebrat\w* | Christmas | carnival | prize | award\w* | Nobel | Oscar\w* | Grammy\w*
)\b""", re.I | re.X)

# Worthy but dry: politics, royalty, church business.
DULL = re.compile(r"""\b(
  parliament\w* | elected | election\w* | elects | referendum | plebiscite | constitution\w* | treaty | treaties
| accords? | government\w* | minister\w* | cabinet | legislat\w* | decree\w* | ratif\w* | resolution | annul\w*
| crowned | accedes? | succeeds? | throne | dynasty | papal | pope | bishop\w* | encyclical | council | synod
| diocese | independence | declares? | proclaim\w* | sovereign\w* | republic | province | territory | colony
| fatwa | monarchy | intergovernmental | party | parties | nationaliz\w* | association | organi[sz]ation
| commission | delegate | United\ Nations | attorney | oil | impeach\w* | march | protest\w*
)\b""", re.I | re.X)


def is_grim(text: str) -> bool:
    return bool(GRIM.search(text))


def is_highlight(text: str, featured: bool) -> bool:
    """Print-first events: something cheerful, or Wikipedia's pick when it isn't dry."""
    score = 2 * bool(DELIGHT.search(text)) + featured - 2 * bool(DULL.search(text))
    return score >= 1


_WORD = re.compile(r"[a-z0-9]{4,}")  # names and content words, not "the"/"of"


def _same_event(a: dict, b: dict) -> bool:
    """Two wordings of one event: same year and mostly the same words."""
    if a["year"] != b["year"]:
        return False
    wa, wb = set(_WORD.findall(a["text"].lower())), set(_WORD.findall(b["text"].lower()))
    return len(wa & wb) / max(1, min(len(wa), len(wb))) >= 0.5
# Main Page captions refer to photos we don't print: "(pictured)", "(statue pictured)".
_PICTURED = re.compile(r"\s*\((?:[^()]*\s)?(?:pictured|depicted|shown|illustrated)(?:\s[^()]*)?\)", re.I)


def _clean(text: str) -> str:
    return _WS.sub(" ", _PICTURED.sub("", text or "")).strip()


def build(days: dict) -> dict[int, dict]:
    months: dict[int, dict] = {m: {} for m in range(1, 13)}
    for (month, day), data in days.items():
        seen: set[str] = set()
        out: dict[str, list] = {}

        events = []
        # Wikipedia's curated "selected anniversaries" first, then the full list.
        for kind in ("selected", "events"):
            for e in data.get(kind, []):
                text = _clean(e["text"])
                if not text or e.get("year") is None or len(text) > MAX_TEXT:
                    continue
                key = text.lower()
                if key in seen or is_grim(text):
                    continue
                seen.add(key)
                event = {"year": e["year"], "text": text}
                if any(_same_event(event, other) for other in events):
                    continue
                event["highlight"] = is_highlight(text, kind == "selected")
                events.append(event)
        events.sort(key=lambda e: e["year"])
        out["events"] = events

        months[month][str(day)] = out
    return months


def refilter() -> dict[int, dict]:
    """The current output files with anything GRIM now matches taken out."""
    months: dict[int, dict] = {}
    for month in range(1, 13):
        data = json.loads((OUT_DIR / f"{month:02d}.json").read_text(encoding="utf-8"))
        for day in data.values():
            day["events"] = [e for e in day["events"] if not is_grim(e["text"])]
        months[month] = data
    return months


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--cache", type=Path)
    source.add_argument("--refilter", action="store_true")
    args = parser.parse_args()

    months = refilter() if args.refilter else build(fetch_days(args.cache))

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for month, data in months.items():
        path = OUT_DIR / f"{month:02d}.json"
        path.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
    total = sum(len(d["events"]) for m in months.values() for d in m.values())
    print(f"[history] wrote {OUT_DIR} ({total} events)", flush=True)


if __name__ == "__main__":
    main()
