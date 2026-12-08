# Offline Data Sources

The offline modules print from data bundled in `app/data/`. This page records where each
dataset comes from, its license, and how to rebuild it.

| Data | Used by | Source | License |
|---|---|---|---|
| `history/01.json` … `12.json` | On This Day | Wikipedia "On this day" feed (selected anniversaries and events), English Wikipedia via the Wikimedia REST API | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) (Wikipedia contributors) |
| `quotes.json` (entries with `"source": "wikiquote"`) | Daily Quote | English Wikiquote: every "Quote of the day" page, plus quotes from about 200 theme pages (Hope, Friendship, Curiosity…), filtered for English, length and content, then hand-picked (see below) | [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) (Wikiquote contributors) |
| `quotes.json` (other entries) | Daily Quote | The original Paper Console quotes corpus | as originally bundled |
| `journal_prompts.json` | Journal Prompt | Written for Paper Console | same as this repo |
| `words_of_the_day.json` | Word of the Day (offline fallback, and origins for online words) | Written for Paper Console | same as this repo |
| `crossword_words.csv` | Crossword | Written for Paper Console | same as this repo |
| `wordsearch_themes.json` | Word Search | Written for Paper Console | same as this repo |
| `adventures/*.story` | Adventure | Written for Paper Console | same as this repo |

The Wikipedia and Wikiquote material is shared under CC BY-SA 4.0. If you redistribute
these files, keep this attribution and share changes to them under the same license.

## Rebuilding

Both scripts cache downloads, so a re-run only rebuilds the output files. They pace
themselves and honour `Retry-After`, because Wikimedia rate-limits clients by user agent.

```bash
./.venv/bin/python scripts/datasets/build_history.py --cache /tmp/history-cache
./.venv/bin/python scripts/datasets/build_quotes.py --cache /tmp/quotes-cache
```

`build_quotes.py` keeps every quote already in `quotes.json` that isn't from Wikiquote,
then adds the Wikiquote material, removing duplicates. Verse keeps its line breaks as `\n`.
The theme list, length limit and blocklist are at the top of the script.

## Tone

Everything here prints on a cozy desk object, so it should be light and fun: no war,
disaster, partisan politics, dogma or self-help filler.

- **On This Day:** `build_history.py` drops events matching `GRIM` (war, death, disaster,
  crime) and marks delightful ones (firsts, inventions, premieres, discoveries) as
  `highlight`, which print first. `testing/test_history_data.py` checks every day.
- **Quotes:** every quote was read by hand. `scripts/datasets/quotes_keep.txt` lists the
  2,123 keepers by fingerprint, with a preview; delete a line to drop a quote. Typos,
  stripped apostrophes and attributions are fixed in `quotes_fixes.tsv`, and author
  spellings are merged by `AUTHOR_ALIASES` in the script. A quote that isn't on the keep
  list never prints, so a rebuild can't bring back anything that was cut.
- **Journal prompts:** written in the "you" voice, more playful than therapeutic.
- **Word of the Day:** every word has a one-line `origin`, printed under the example.
