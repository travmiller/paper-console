"""Story files for the Adventure module.

Stories live in ``app/data/adventures/*.story``, one plain-text file per story,
so they are easy to write and review. The format:

    # Comment lines start with "#".
    title: The Dark Cave
    author: PC-1
    blurb: One line shown in the story menu.
    order: 10                     (optional; sorts the story menu)

    == node_id
    Story text. Consecutive lines join into one paragraph;
    a blank line starts a new paragraph.
    ?has_key This line prints only when the flag has_key is set.
    ?!has_key This line prints only when it is not.
    > A PRINTOUT LINE. Lines starting with ">" keep their line breaks
    > and print in bold, like a teleprinter. Conditions work here too.
    @set has_key other_flag       (set flags when the player arrives here)
    @clear other_flag             (clear flags when the player arrives here)
    * Choice text -> next_node
    * ?has_key Unlock the door -> vault
    * ?!has_key ?met_robot Ask the robot -> robot_help

    == some_ending
    You made it home.
    @ending victory The Long Way Home

Every story starts at the node named ``start``. Choices are numbered on the
dial in the order they appear, counting only the ones whose conditions hold.
Dial position 8 is reserved for Save & Exit, so a node can show at most 7.
Ending types: perfect, victory, partial, death, neutral.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

STORIES_DIR = Path(__file__).resolve().parent / "data" / "adventures"
MAX_CHOICES = 7
MAX_CHOICE_CHARS = 31  # "[7] " + 31 characters fills one printed line
ENDING_TYPES = ("perfect", "victory", "partial", "death", "neutral")

_FLAG = r"[A-Za-z0-9_]+"
_COND = re.compile(rf"^\?(!?)({_FLAG})\s+")
_CHOICE = re.compile(r"^\*\s+(.*?)\s*->\s*([A-Za-z0-9_]+)\s*$")


@dataclass
class Condition:
    flag: str
    negate: bool = False

    def holds(self, flags: Dict[str, bool]) -> bool:
        return bool(flags.get(self.flag)) != self.negate


@dataclass
class Line:
    text: str  # "" marks a paragraph break
    conditions: List[Condition] = field(default_factory=list)
    printout: bool = False  # printed on its own line, in bold


@dataclass
class Choice:
    text: str
    target: str
    conditions: List[Condition] = field(default_factory=list)


@dataclass
class Node:
    id: str
    lines: List[Line] = field(default_factory=list)
    choices: List[Choice] = field(default_factory=list)
    set_flags: List[str] = field(default_factory=list)
    clear_flags: List[str] = field(default_factory=list)
    ending_type: Optional[str] = None
    ending_title: str = ""
    line_no: int = 0

    @property
    def is_ending(self) -> bool:
        return self.ending_type is not None

    def blocks_for(self, flags: Dict[str, bool]) -> List[tuple[str, str]]:
        """The node's text as printable blocks: ("body", paragraph) or ("printout", line)."""
        blocks: List[tuple[str, str]] = []
        paragraph: List[str] = []

        def end_paragraph():
            if paragraph:
                blocks.append(("body", " ".join(paragraph)))
                paragraph.clear()

        for line in self.lines:
            if line.text == "":
                end_paragraph()
                continue
            if not all(c.holds(flags) for c in line.conditions):
                continue
            if line.printout:
                end_paragraph()
                blocks.append(("printout", line.text))
            else:
                paragraph.append(line.text)
        end_paragraph()
        return blocks

    def text_for(self, flags: Dict[str, bool]) -> str:
        """The node's text as plain text, one block per line."""
        return "\n".join(text for _, text in self.blocks_for(flags))

    def choices_for(self, flags: Dict[str, bool]) -> List[Choice]:
        """Choices whose conditions hold, in dial order (1, 2, 3...)."""
        return [c for c in self.choices if all(cond.holds(flags) for cond in c.conditions)]


@dataclass
class Story:
    id: str
    title: str
    author: str = ""
    blurb: str = ""
    order: int = 100
    nodes: Dict[str, Node] = field(default_factory=dict)

    @property
    def endings(self) -> List[Node]:
        return [n for n in self.nodes.values() if n.is_ending]


class StoryError(ValueError):
    pass


def _parse_conditions(text: str) -> tuple[List[Condition], str]:
    conditions = []
    while True:
        match = _COND.match(text)
        if not match:
            return conditions, text
        conditions.append(Condition(flag=match.group(2), negate=match.group(1) == "!"))
        text = text[match.end():]


def parse_story(source: str, story_id: str) -> Story:
    """Parse a .story file's text. Raises StoryError on malformed input."""
    story = Story(id=story_id, title=story_id)
    node: Optional[Node] = None

    for line_no, raw in enumerate(source.splitlines(), 1):
        line = raw.strip()
        if line.startswith("#"):
            continue

        if line.startswith("=="):
            node_id = line[2:].strip()
            if not re.fullmatch(r"[A-Za-z0-9_]+", node_id):
                raise StoryError(f"{story_id}:{line_no}: bad node id {node_id!r}")
            if node_id in story.nodes:
                raise StoryError(f"{story_id}:{line_no}: duplicate node {node_id!r}")
            node = Node(id=node_id, line_no=line_no)
            story.nodes[node_id] = node
            continue

        if node is None:
            if not line:
                continue
            key, sep, value = line.partition(":")
            if not sep:
                raise StoryError(f"{story_id}:{line_no}: expected 'key: value' before the first node")
            key, value = key.strip().lower(), value.strip()
            if key == "title":
                story.title = value
            elif key == "author":
                story.author = value
            elif key == "blurb":
                story.blurb = value
            elif key == "order":
                story.order = int(value)
            continue

        if not line:
            node.lines.append(Line(text=""))
            continue

        if line.startswith("@"):
            command, _, rest = line[1:].partition(" ")
            rest = rest.strip()
            if command == "set":
                node.set_flags += rest.split()
            elif command == "clear":
                node.clear_flags += rest.split()
            elif command == "ending":
                ending_type, _, title = rest.partition(" ")
                if ending_type not in ENDING_TYPES:
                    raise StoryError(f"{story_id}:{line_no}: unknown ending type {ending_type!r}")
                node.ending_type = ending_type
                node.ending_title = title.strip()
            else:
                raise StoryError(f"{story_id}:{line_no}: unknown command @{command}")
            continue

        if line.startswith("*"):
            match = _CHOICE.match(line)
            if not match:
                raise StoryError(f"{story_id}:{line_no}: choice needs '* text -> node'")
            conditions, text = _parse_conditions(match.group(1))
            node.choices.append(Choice(text=text.strip(), target=match.group(2), conditions=conditions))
            continue

        conditions, text = _parse_conditions(line)
        printout = text.startswith(">")
        if printout:
            text = text[1:]
        node.lines.append(Line(text=text.strip(), conditions=conditions, printout=printout))

    if "start" not in story.nodes:
        raise StoryError(f"{story_id}: no 'start' node")
    return story


def validate_story(story: Story) -> List[str]:
    """Problems that would strand a player. Empty list means the story is sound."""
    problems = []
    for node in story.nodes.values():
        where = f"{story.id}:{node.line_no} ({node.id})"
        if not node.text_for({}) and not any(line.text for line in node.lines):
            problems.append(f"{where}: no text")
        if node.is_ending:
            if node.choices:
                problems.append(f"{where}: an ending can't have choices")
            continue
        if not node.choices:
            problems.append(f"{where}: no choices and not an ending")
        for choice in node.choices:
            if choice.target not in story.nodes:
                problems.append(f"{where}: choice goes to missing node {choice.target!r}")
        for choice in node.choices:
            if len(choice.text) > MAX_CHOICE_CHARS:
                problems.append(
                    f"{where}: choice {choice.text!r} is over {MAX_CHOICE_CHARS} characters"
                )
        # Try every combination of the flags this node's choices test.
        tested = sorted({c.flag for choice in node.choices for c in choice.conditions})
        for mask in range(1 << len(tested)):
            flags = {flag: bool(mask >> i & 1) for i, flag in enumerate(tested)}
            visible = len(node.choices_for(flags))
            if visible == 0:
                problems.append(f"{where}: no choices when {flags}")
                break
            if visible > MAX_CHOICES:
                problems.append(f"{where}: {visible} choices when {flags}; the dial has {MAX_CHOICES}")
                break

    reachable, todo = set(), ["start"]
    while todo:
        node_id = todo.pop()
        if node_id in reachable or node_id not in story.nodes:
            continue
        reachable.add(node_id)
        todo += [c.target for c in story.nodes[node_id].choices]
    for node_id, node in story.nodes.items():
        if node_id not in reachable:
            problems.append(f"{story.id}:{node.line_no} ({node_id}): unreachable from start")
    if not story.endings:
        problems.append(f"{story.id}: no endings")

    flags_set = {flag for node in story.nodes.values() for flag in node.set_flags}
    for node in story.nodes.values():
        conditions = [c for line in node.lines for c in line.conditions]
        conditions += [c for choice in node.choices for c in choice.conditions]
        for flag in sorted({c.flag for c in conditions} - flags_set):
            problems.append(f"{story.id}:{node.line_no} ({node.id}): flag {flag!r} is never set")
    return problems


_cache: Dict[Path, tuple[float, Story]] = {}


def load_story_file(path: Path) -> Story:
    mtime = path.stat().st_mtime
    cached = _cache.get(path)
    if cached and cached[0] == mtime:
        return cached[1]
    story = parse_story(path.read_text(encoding="utf-8"), path.stem)
    _cache[path] = (mtime, story)
    return story


def list_stories(stories_dir: Path | None = None) -> List[Story]:
    """All stories that parse, in menu order."""
    stories = []
    for path in sorted((stories_dir or STORIES_DIR).glob("*.story")):
        try:
            stories.append(load_story_file(path))
        except (OSError, StoryError, ValueError) as exc:
            logger.error("Skipping adventure story %s: %s", path.name, exc)
    return sorted(stories, key=lambda s: (s.order, s.title.lower()))


def get_story(story_id: str, stories_dir: Path | None = None) -> Optional[Story]:
    for story in list_stories(stories_dir):
        if story.id == story_id:
            return story
    return None
