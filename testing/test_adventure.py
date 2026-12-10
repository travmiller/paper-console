"""Adventure stories and the multi-story Adventure module."""

import asyncio
import json
import types
from collections import deque

import pytest

import app.selection_mode as selection_mode
from app.adventure_stories import (
    get_story,
    list_stories,
    parse_story,
    validate_story,
)
from app.modules import adventure


# --- Story files -------------------------------------------------------------------


@pytest.mark.parametrize("story", list_stories(), ids=lambda s: s.id)
def test_story_is_sound(story):
    assert validate_story(story) == []


@pytest.mark.parametrize("story", list_stories(), ids=lambda s: s.id)
def test_every_ending_is_reachable_with_real_flags(story):
    tested = {
        cond.flag
        for node in story.nodes.values()
        for choice in node.choices
        for cond in choice.conditions
    }
    start = ("start", frozenset(f for f in story.nodes["start"].set_flags if f in tested))
    seen, todo, endings = {start}, deque([start]), set()
    while todo:
        node_id, flags = todo.popleft()
        node = story.nodes[node_id]
        if node.is_ending:
            endings.add(node_id)
            continue
        for choice in node.choices_for(dict.fromkeys(flags, True)):
            target = story.nodes[choice.target]
            after = (set(flags) | {f for f in target.set_flags if f in tested}) - set(target.clear_flags)
            state = (choice.target, frozenset(after))
            if state not in seen:
                seen.add(state)
                todo.append(state)
    assert endings == {node.id for node in story.endings}


def test_parser_conditions_printouts_and_paragraphs():
    story = parse_story(
        """
title: Test
== start
First line
joins the second.

?key You have the key.
?!key You have no key.
> PRINTOUT LINE
@set seen
* Plain choice -> start
* ?key Unlock it -> end
* ?!key ?seen Look around -> end
== end
Done.
@ending victory Home Again
""",
        "test",
    )
    start = story.nodes["start"]
    assert start.set_flags == ["seen"]
    assert start.blocks_for({}) == [
        ("body", "First line joins the second."),
        ("body", "You have no key."),
        ("printout", "PRINTOUT LINE"),
    ]
    assert [c.text for c in start.choices_for({"key": True})] == ["Plain choice", "Unlock it"]
    assert [c.text for c in start.choices_for({"seen": True})] == ["Plain choice", "Look around"]
    assert story.nodes["end"].ending_type == "victory"
    assert story.nodes["end"].ending_title == "Home Again"
    assert validate_story(story) == [f"test:3 (start): flag 'key' is never set"]


def test_validator_catches_stranding_and_typos():
    story = parse_story(
        """
== start
Hello.
* ?has_lamp Light the lamp -> nowhere
* ?has_lmap Read by lamplight -> start
""",
        "broken",
    )
    problems = "\n".join(validate_story(story))
    assert "missing node 'nowhere'" in problems
    assert "no choices when" in problems
    assert "'has_lmap' is never set" in problems
    assert "no endings" in problems


# --- Module flow ---------------------------------------------------------------------


class FakePrinter:
    def __init__(self):
        self.lines = []

    def reset_buffer(self, max_lines=0):  # noqa: ARG002
        self.lines.clear()

    def flush_buffer(self):
        return None

    def feed(self, lines=1):  # noqa: ARG002
        return None

    def print_line(self):
        return None

    def print_block(self, render, space_after=0, text=""):  # noqa: ARG002
        self.lines.append(text)

    def __getattr__(self, name):
        if name.startswith("print_"):
            return lambda text="", *a, **k: self.lines.append(str(text))
        raise AttributeError(name)

    @property
    def text(self):
        return "\n".join(self.lines)


@pytest.fixture
def game(monkeypatch, tmp_path):
    import app.hardware as hardware

    printer = FakePrinter()
    monkeypatch.setattr(hardware, "printer", printer)
    monkeypatch.setattr(hardware, "button", types.SimpleNamespace(drain_pending_events=lambda: None))
    monkeypatch.setattr(adventure, "_get_state_path", lambda module_id: tmp_path / f"{module_id}.json")
    selection_mode.exit_selection_mode()
    yield printer
    selection_mode.exit_selection_mode()


def press(position):
    assert selection_mode.handle_selection(position) is True


def route_to_ending(story_id):
    """Dial positions for the shortest path from the start to any ending."""
    story = get_story(story_id)
    start = ("start", frozenset(story.nodes["start"].set_flags))
    todo, came_from = deque([start]), {start: None}
    while todo:
        state = todo.popleft()
        node_id, flags = state
        if story.nodes[node_id].is_ending:
            route = []
            while came_from[state]:
                state, position = came_from[state]
                route.append(position)
            return route[::-1]
        for position, choice in enumerate(story.nodes[node_id].choices_for(dict.fromkeys(flags, True)), 1):
            target = story.nodes[choice.target]
            after = (set(flags) | set(target.set_flags)) - set(target.clear_flags)
            nxt = (choice.target, frozenset(after))
            if nxt not in came_from:
                came_from[nxt] = (state, position)
                todo.append(nxt)
    raise AssertionError("no ending reachable")


def test_menu_then_story_then_ending_then_menu(game):
    stories = list_stories()
    assert len(stories) >= 2
    adventure.format_adventure_receipt(game, config={}, module_name="Adventure", module_id="adv")
    assert "CHOOSE A STORY" in game.text
    assert selection_mode.can_handle_selection(len(stories) + 1) is False

    cave = stories.index(get_story("dark_cave")) + 1
    press(cave)
    assert "THE DARK CAVE" in game.text
    assert "mouth of a dark cave" in game.text

    for position in route_to_ending("dark_cave"):
        press(position)
    assert "1 of 5 endings" in game.text

    press(2)  # Choose another story
    assert "CHOOSE A STORY" in game.text


def test_play_again_keeps_found_endings(game):
    config = {"story": "dark_cave"}
    adventure.format_adventure_receipt(game, config=config, module_id="adv")
    for position in route_to_ending("dark_cave"):
        press(position)
    assert "WHAT NOW?" in game.text
    assert "[2] Choose another story" not in game.text  # story is fixed by settings
    press(1)  # Play again
    assert "mouth of a dark cave" in game.text
    saves = json.loads(adventure._get_state_path("adv").read_text())
    assert len(saves["games"]["dark_cave"]["endings_found"]) == 1


def test_exit_saves_progress_and_resumes(game):
    adventure.format_adventure_receipt(game, config={"story": "lantern"}, module_id="adv")
    press(2)  # Climb out of the pod
    press(8)  # Save & exit
    assert "Game saved" in game.text
    assert selection_mode.is_selection_mode_active() is False

    adventure.format_adventure_receipt(game, config={"story": "lantern"}, module_id="adv")
    assert "haul yourself over the rim" in game.text


def test_legacy_save_resumes_dark_cave(game, tmp_path):
    (tmp_path / "adv.json").write_text(
        json.dumps(
            {
                "current_node": "cave_entrance",
                "flags": {},
                "visited_nodes": ["cave_entrance"],
                "game_complete": False,
                "ending_type": None,
            }
        )
    )
    adventure.format_adventure_receipt(game, config={"reset_game": False}, module_id="adv")
    assert "Your torch flickers" in game.text


def test_restart_resets_one_story_and_keeps_endings(game, monkeypatch):
    import app.main as main_module
    from app.config import ModuleInstance

    # Finish the Dark Cave once, then get partway into The Lantern.
    adventure.format_adventure_receipt(game, config={"story": "dark_cave"}, module_id="adv")
    for position in route_to_ending("dark_cave"):
        press(position)
    press(8)
    adventure.format_adventure_receipt(game, config={"story": "lantern"}, module_id="adv")
    press(2)
    assert selection_mode.get_current_module_id() == "adv"

    progress = {s["id"]: s for s in adventure.story_progress("adv")}
    assert progress["lantern"]["status"] == "in_progress"
    assert progress["dark_cave"]["status"] == "finished"
    assert progress["dark_cave"]["endings_found"] == 1

    module = ModuleInstance(id="adv", type="adventure", name="Adventure", config={})
    monkeypatch.setattr(main_module, "settings", types.SimpleNamespace(modules={"adv": module}))
    result = asyncio.run(main_module.execute_module_action("adv", "restart", {"story": "lantern"}))
    assert result["message"]
    # The printed choices belonged to the old game, so the dial is disarmed.
    assert selection_mode.is_selection_mode_active() is False

    progress = {s["id"]: s for s in adventure.story_progress("adv")}
    assert progress["lantern"]["status"] == "new"
    assert progress["lantern"]["can_restart"] is False
    assert progress["dark_cave"]["status"] == "finished"  # untouched

    asyncio.run(main_module.execute_module_action("adv", "restart", {"story": "dark_cave"}))
    progress = {s["id"]: s for s in adventure.story_progress("adv")}
    assert progress["dark_cave"]["status"] == "new"
    assert progress["dark_cave"]["endings_found"] == 1
    assert progress["dark_cave"]["status_label"] == "At the beginning"

    with pytest.raises(main_module.HTTPException):
        asyncio.run(main_module.execute_module_action("adv", "restart", {"story": "nope"}))

    game.lines.clear()
    adventure.format_adventure_receipt(game, config={"story": "lantern"}, module_id="adv")
    assert "haul yourself over the rim" not in game.text  # back at the first scene
    assert "WHAT DO YOU DO?" in game.text


def test_story_menu_shows_progress(game):
    adventure.format_adventure_receipt(game, config={"story": "lantern"}, module_id="adv")
    press(2)
    press(8)
    saves = adventure.load_saves("adv")
    saves.active_story = None
    adventure.save_saves("adv", saves)
    game.lines.clear()
    adventure.format_adventure_receipt(game, config={}, module_id="adv")
    assert "CHOOSE A STORY" in game.text
    total = len(get_story("lantern").endings)
    assert f"In progress \u00b7 0 of {total} endings" in game.text
    assert "0 of 5 endings" not in game.text  # untouched stories show no status


def test_saves_move_out_of_app_folder(monkeypatch, tmp_path):
    """OTA updates replace app/, so saves live at the project root."""
    legacy_dir = tmp_path / "app" / "data" / "adventure_saves"
    legacy_dir.mkdir(parents=True)
    (legacy_dir / "adv.json").write_text('{"active_story": null, "games": {}}')
    monkeypatch.setattr(adventure, "SAVES_DIR", tmp_path / "adventure_saves")
    monkeypatch.setattr(adventure, "LEGACY_SAVES_DIR", legacy_dir)

    path = adventure._get_state_path("adv")

    assert path == tmp_path / "adventure_saves" / "adv.json"
    assert path.exists()
    assert not (legacy_dir / "adv.json").exists()
