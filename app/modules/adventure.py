"""
Choose Your Own Adventure Module for Paper Console.

An interactive text adventure played with the dial and button. Stories are
plain-text files in app/data/adventures/ (see app/adventure_stories.py for the
format). A module can be set to one story, or to "choose", which prints a
story menu on the device.

After each receipt the game enters selection mode: the dial picks a numbered
choice and the button confirms. Position 8 is always Save & Exit.
"""

import json
import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.adventure_stories import Node, Story, get_story, list_stories
from app.module_registry import register_module
from app.selection_mode import enter_selection_mode, exit_selection_mode

logger = logging.getLogger(__name__)

CHOOSE = "choose"
EXIT_POSITION = 8
LEGACY_STORY_ID = "dark_cave"  # the only story before multi-story support

ENDING_LABELS = {
    "perfect": "PERFECT ENDING",
    "victory": "VICTORY",
    "partial": "PARTIAL SUCCESS",
    "death": "GAME OVER",
    "neutral": "THE END",
}


# --- Saved games ---


@dataclass
class AdventureState:
    """One playthrough of one story."""

    current_node: str = "start"
    flags: Dict[str, bool] = field(default_factory=dict)
    visited_nodes: List[str] = field(default_factory=list)
    game_complete: bool = False
    ending_type: Optional[str] = None
    endings_found: List[str] = field(default_factory=list)  # kept across restarts


@dataclass
class AdventureSaves:
    """Everything saved for one Adventure module: a game per story."""

    active_story: Optional[str] = None
    games: Dict[str, AdventureState] = field(default_factory=dict)

    def game(self, story: Story) -> AdventureState:
        if story.id not in self.games:
            self.games[story.id] = _new_game(story)
        return self.games[story.id]


# Saves live at the project root, next to config.json, because an OTA update
# replaces the whole app/ folder. Older builds kept them in app/data/.
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
SAVES_DIR = PROJECT_ROOT / "adventure_saves"
LEGACY_SAVES_DIR = PROJECT_ROOT / "app" / "data" / "adventure_saves"


def _get_state_path(module_id: str) -> Path:
    """Path of the save file for one module instance."""
    SAVES_DIR.mkdir(parents=True, exist_ok=True)
    path = SAVES_DIR / f"{module_id}.json"
    legacy = LEGACY_SAVES_DIR / f"{module_id}.json"
    if not path.exists() and legacy.exists():
        try:
            legacy.replace(path)
        except OSError:
            logger.warning("Could not move adventure save %s", legacy, exc_info=True)
            return legacy
    return path


def _state_from_dict(data: Dict[str, Any]) -> AdventureState:
    known = AdventureState.__dataclass_fields__
    return AdventureState(**{k: v for k, v in data.items() if k in known})


def load_saves(module_id: str) -> AdventureSaves:
    path = _get_state_path(module_id)
    try:
        if not path.exists():
            return AdventureSaves()
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("Could not load adventure saves: %s", exc)
        return AdventureSaves()

    if "current_node" in data:
        # Saved before multi-story support: a single Dark Cave game.
        state = _state_from_dict(data)
        started = bool(state.visited_nodes) and not state.game_complete
        return AdventureSaves(
            active_story=LEGACY_STORY_ID if started else None,
            games={LEGACY_STORY_ID: state},
        )

    return AdventureSaves(
        active_story=data.get("active_story"),
        games={k: _state_from_dict(v) for k, v in (data.get("games") or {}).items()},
    )


def save_saves(module_id: str, saves: AdventureSaves) -> None:
    path = _get_state_path(module_id)
    try:
        data = {
            "active_story": saves.active_story,
            "games": {k: asdict(v) for k, v in saves.games.items()},
        }
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except Exception as exc:
        logger.error("Could not save adventure saves: %s", exc)


def _status(state: Optional[AdventureState]) -> str:
    """"new", "in_progress" or "finished" for one story's saved game."""
    if state is None or (not state.visited_nodes and not state.game_complete):
        return "new"
    return "finished" if state.game_complete else "in_progress"


STATUS_LABELS = {"new": "Not started", "in_progress": "In progress", "finished": "Finished"}


def story_progress(module_id: str) -> List[Dict[str, Any]]:
    """Where the player stands in each story, for the settings page."""
    saves = load_saves(module_id)
    progress = []
    for story in list_stories():
        state = saves.games.get(story.id)
        status = _status(state)
        found = len(state.endings_found) if state else 0
        label = STATUS_LABELS[status]
        if status == "new" and found:
            label = "At the beginning"
        progress.append(
            {
                "id": story.id,
                "title": story.title,
                "status": status,
                "status_label": label,
                "endings_found": found,
                "endings_total": len(story.endings),
                "can_restart": status != "new",
            }
        )
    return progress


def restart_story(module_id: str, story_id: str) -> bool:
    """Send one story back to its first scene. Endings found are kept."""
    story = get_story(story_id)
    if story is None:
        return False
    saves = load_saves(module_id)
    old = saves.games.get(story_id)
    saves.games[story_id] = _new_game(story, old.endings_found if old else [])
    save_saves(module_id, saves)
    if saves.active_story == story_id and _selection_module_id() == module_id:
        # The printed choices belong to the old game; don't let a press act on them.
        exit_selection_mode()
    return True


def _new_game(story: Story, endings_found: Optional[List[str]] = None) -> AdventureState:
    state = AdventureState(endings_found=list(endings_found or []))
    _arrive(story, state, "start")
    state.visited_nodes = []
    return state


def _arrive(story: Story, state: AdventureState, node_id: str) -> Node:
    """Move the player to a node and apply its flags."""
    node = story.nodes[node_id]
    state.current_node = node_id
    state.visited_nodes.append(node_id)
    for flag in node.set_flags:
        state.flags[flag] = True
    for flag in node.clear_flags:
        state.flags.pop(flag, None)
    if node.is_ending:
        state.game_complete = True
        state.ending_type = node.ending_type
        if node_id not in state.endings_found:
            state.endings_found.append(node_id)
    return node


# --- Where the player is ---


def _forced_story(config: Optional[Dict[str, Any]]) -> Optional[Story]:
    story_id = (config or {}).get("story") or CHOOSE
    if story_id == CHOOSE:
        return None
    story = get_story(story_id)
    if story is None:
        logger.warning("Adventure story %r not found; showing the story menu", story_id)
    return story


def _active_story(saves: AdventureSaves, config: Optional[Dict[str, Any]]) -> Optional[Story]:
    """The story being played, or None when the story menu should print."""
    forced = _forced_story(config)
    if forced:
        return forced
    stories = list_stories()
    if len(stories) == 1:
        return stories[0]
    if saves.active_story:
        return get_story(saves.active_story)
    return None


def _can_choose_story(config: Optional[Dict[str, Any]]) -> bool:
    return _forced_story(config) is None and len(list_stories()) > 1


def _current_node(story: Story, state: AdventureState) -> Node:
    node = story.nodes.get(state.current_node)
    if node is None:
        # The story changed under a saved game. Start it over.
        logger.warning("Adventure node %r missing in %s; restarting", state.current_node, story.id)
        state.__dict__.update(asdict(_new_game(story, state.endings_found)))
        node = story.nodes["start"]
    return node


def _valid_positions(module_id: str, config: Optional[Dict[str, Any]]) -> set:
    saves = load_saves(module_id)
    story = _active_story(saves, config)
    if story is None:
        return set(range(1, len(list_stories()) + 1)) | {EXIT_POSITION}
    node = _current_node(story, saves.game(story))
    if node.is_ending:
        positions = {1, EXIT_POSITION}
        if _can_choose_story(config):
            positions.add(2)
        return positions
    state = saves.game(story)
    return set(range(1, len(node.choices_for(state.flags)) + 1)) | {EXIT_POSITION}


# --- Selection mode ---


def _selection_module_id() -> Optional[str]:
    try:
        from app.selection_mode import get_current_module_id

        return get_current_module_id()
    except Exception:
        return None


def _drain_pending_button_events():
    """Discard button edges queued during the receipt that just printed."""
    try:
        from app.hardware import button

        if hasattr(button, "drain_pending_events"):
            button.drain_pending_events()
    except Exception:
        logger.debug("Adventure: failed to drain pending button events", exc_info=True)


def _enter_adventure_selection(module_id: str, config=None, module_name=None):
    """Arm the next choice only after stale button events are gone."""
    valid_positions = _valid_positions(module_id, config)
    _drain_pending_button_events()
    enter_selection_mode(
        lambda pos: process_choice(module_id, pos, None, config=config, module_name=module_name),
        module_id,
        valid_positions=valid_positions,
    )


# --- Printing ---


def _print_footer(printer, exit_label: str = "Save & Exit"):
    printer.print_caption(f"[{EXIT_POSITION}] {exit_label}")
    printer.print_line()
    printer.print_caption("Turn the dial, press the button")
    printer.feed(1)


def _menu_status(state: Optional[AdventureState], story: Story) -> Optional[str]:
    status = _status(state)
    found = len(state.endings_found) if state else 0
    if status == "new" and not found:
        return None
    parts = [] if status == "new" else [STATUS_LABELS[status]]
    parts.append(f"{found}/{len(story.endings)} endings found")
    return ", ".join(parts)


def print_story_menu(printer, module_name: Optional[str], saves: Optional[AdventureSaves] = None):
    stories = list_stories()
    printer.print_header(module_name or "Adventure", icon="book")
    printer.print_subheader("CHOOSE A STORY")
    printer.feed(1)
    for number, story in enumerate(stories, 1):
        printer.print_bold(f"[{number}] {story.title}")
        if story.blurb:
            printer.print_caption(story.blurb)
        status = _menu_status((saves.games.get(story.id) if saves else None), story)
        if status:
            printer.print_caption(status)
        printer.feed(1)
    _print_footer(printer, "Exit")


def print_story_node(printer, story: Story, node: Node, state: AdventureState, config=None):
    """Print a story node: its text, then its choices or the ending."""
    printer.print_header(story.title, icon="book")

    if node.is_ending:
        label = ENDING_LABELS.get(node.ending_type or "neutral", "THE END")
        printer.print_subheader(label)
        if node.ending_title:
            printer.print_bold(node.ending_title)
        printer.print_line()

    blocks = node.blocks_for(state.flags)
    for index, (kind, text) in enumerate(blocks):
        if kind == "printout":
            printer.print_bold(text)
            if index + 1 < len(blocks) and blocks[index + 1][0] != "printout":
                printer.feed(1)
        else:
            printer.print_body(text)
            if index + 1 < len(blocks):
                printer.feed(1)
    printer.print_line()

    if node.is_ending:
        found = len(state.endings_found)
        total = len(story.endings)
        printer.print_caption(f"Endings found: {found} of {total}")
        printer.feed(1)
        printer.print_subheader("WHAT NOW?")
        printer.feed(1)
        printer.print_body("[1] Play again")
        if _can_choose_story(config):
            printer.print_body("[2] Choose another story")
        printer.feed(1)
        _print_footer(printer, "Exit")
        return

    printer.print_subheader("WHAT DO YOU DO?")
    printer.feed(1)
    for number, choice in enumerate(node.choices_for(state.flags), 1):
        printer.print_body(f"[{number}] {choice.text}")
    printer.feed(1)
    _print_footer(printer)


def _print_goodbye(printer, title: str, message: str):
    printer.print_header(title, icon="book")
    printer.print_body(message)
    printer.print_line()
    printer.print_caption("Turn the dial to a channel and press the button to continue.")
    printer.feed(1)


def _print_current(printer, module_id: str, saves: AdventureSaves, config, module_name):
    story = _active_story(saves, config)
    if story is None:
        print_story_menu(printer, module_name, saves)
        return
    saves.active_story = story.id
    state = saves.game(story)
    node = _current_node(story, state)
    save_saves(module_id, saves)
    print_story_node(printer, story, node, state, config)


# --- Turns ---


def process_choice(
    module_id: str,
    dial_position: int,
    printer=None,
    config: Optional[Dict[str, Any]] = None,
    module_name: Optional[str] = None,
):
    """Handle a button press while the game is waiting for a choice."""
    from app.hardware import printer as hw_printer

    printer = hw_printer

    # Disarm while this move is processed; the next choice is armed after the
    # resulting receipt is staged.
    exit_selection_mode()

    saves = load_saves(module_id)
    story = _active_story(saves, config)

    if hasattr(printer, "reset_buffer"):
        printer.reset_buffer()

    if dial_position == EXIT_POSITION:
        if story is None:
            _print_goodbye(printer, module_name or "Adventure", "See you next time!")
        else:
            node = _current_node(story, saves.game(story))
            message = "Thanks for playing!" if node.is_ending else "Game saved. See you next time!"
            _print_goodbye(printer, story.title, message)
        if hasattr(printer, "flush_buffer"):
            printer.flush_buffer()
        return

    if story is None:
        # Story menu
        stories = list_stories()
        if not 1 <= dial_position <= len(stories):
            _enter_adventure_selection(module_id, config, module_name)
            return
        chosen = stories[dial_position - 1]
        saves.active_story = chosen.id
        game = saves.games.get(chosen.id)
        if game and game.game_complete:
            saves.games[chosen.id] = _new_game(chosen, game.endings_found)
    else:
        state = saves.game(story)
        node = _current_node(story, state)
        if node.is_ending:
            if dial_position == 1:
                saves.games[story.id] = _new_game(story, state.endings_found)
            elif dial_position == 2 and _can_choose_story(config):
                saves.active_story = None
            else:
                _enter_adventure_selection(module_id, config, module_name)
                return
        else:
            choices = node.choices_for(state.flags)
            if not 1 <= dial_position <= len(choices):
                # Empty dial slots are ignored to avoid wasting paper.
                _enter_adventure_selection(module_id, config, module_name)
                return
            target = choices[dial_position - 1].target
            if target not in story.nodes:
                logger.error("Adventure: choice in %s goes to missing node %r", story.id, target)
                _enter_adventure_selection(module_id, config, module_name)
                return
            _arrive(story, state, target)

    save_saves(module_id, saves)
    _print_current(printer, module_id, saves, config, module_name)

    if hasattr(printer, "flush_buffer"):
        printer.flush_buffer()

    _enter_adventure_selection(module_id, config, module_name)


# --- Module registration ---


def _story_options() -> Dict[str, Any]:
    stories = list_stories()
    return {
        "enum": [CHOOSE] + [s.id for s in stories],
        "enumNames": ["Choose on the device"] + [s.title for s in stories],
    }


@register_module(
    type_id="adventure",
    label="Adventure Game",
    description="Choose-your-own-adventure stories. Make choices with the dial, confirm with the button.",
    icon="book",
    offline=True,
    interactive=True,
    category="games",
    config_schema={
        "type": "object",
        "properties": {
            "story": {
                "type": "string",
                "title": "Story",
                "description": "Pick one story, or let the player choose from a menu on the device.",
                "default": CHOOSE,
                **_story_options(),
            },
            "progress": {
                "type": "null",
                "title": "Progress",
                "description": "Restart a story from its first scene. Endings you've found are kept.",
            },
        },
    },
    ui_schema={
        "progress": {"ui:widget": "adventure-progress"},
    },
)
def format_adventure_receipt(
    printer, config: Dict[str, Any] = None, module_name: str = None, module_id: str = None
):
    """Print where the player is (story menu, story node or ending), then wait for a choice."""
    module_id = module_id or "adventure-default"
    saves = load_saves(module_id)
    _print_current(printer, module_id, saves, config, module_name)

    # Arm selection after the receipt is staged so queued button edges from
    # the triggering press can't immediately select a choice.
    _enter_adventure_selection(module_id, config, module_name)
