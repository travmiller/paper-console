import json
import random
import logging
import string
from pathlib import Path
from typing import List, Dict, Tuple, Optional, Any
from PIL import Image, ImageDraw, ImageFont
from app.module_registry import register_module
from app import receipt_draw as rd
from app.receipt import print_drawn, print_section, print_top, space
from app.receipt_notices import print_notice

logger = logging.getLogger(__name__)

THEMES_PATH = Path(__file__).resolve().parent.parent / "data" / "wordsearch_themes.json"
RANDOM_THEME = "random"

DEFAULT_NUM_WORDS = 15
MIN_NUM_WORDS = 5
MAX_NUM_WORDS = 24


def _clamp_num_words(value: Any) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = DEFAULT_NUM_WORDS
    return max(MIN_NUM_WORDS, min(MAX_NUM_WORDS, parsed))


def load_themes() -> Dict[str, List[str]]:
    """Theme name -> words (upper case, letters only)."""
    try:
        data = json.loads(THEMES_PATH.read_text(encoding="utf-8"))
    except Exception:
        logger.exception("Word search: could not load %s", THEMES_PATH)
        return {}
    themes = {}
    for name, words in data.items():
        clean = [w.strip().upper() for w in words if w.strip().isalpha()]
        if clean:
            themes[name] = clean
    return themes


def _theme_options() -> Dict[str, Any]:
    names = sorted(load_themes())
    return {"enum": [RANDOM_THEME] + names, "enumNames": ["Surprise me"] + names}


def pick_theme(config: Dict[str, Any]) -> Tuple[Optional[str], List[str]]:
    themes = load_themes()
    if not themes:
        return None, []
    name = config.get("theme") or RANDOM_THEME
    if name not in themes:
        name = random.choice(sorted(themes))
    return name, themes[name]


# Direction Constants (dx, dy)
DIR_RIGHT = (1, 0)
DIR_DOWN = (0, 1)
DIR_DOWN_RIGHT = (1, 1)
DIR_UP_RIGHT = (1, -1)
DIR_LEFT = (-1, 0)
DIR_UP = (0, -1)
DIR_UP_LEFT = (-1, -1)
DIR_DOWN_LEFT = (-1, 1)

DIRECTIONS_EASY = [DIR_RIGHT, DIR_DOWN, DIR_DOWN_RIGHT, DIR_UP_RIGHT]
DIRECTIONS_HARD = [DIR_RIGHT, DIR_DOWN, DIR_DOWN_RIGHT, DIR_UP_RIGHT, DIR_LEFT, DIR_UP, DIR_UP_LEFT, DIR_DOWN_LEFT]

class WordSearchGenerator:
    """
    Generator for word search puzzles.
    """
    def __init__(self, width: int, height: int):
        self.width = width
        self.height = height
        self.grid = [['' for _ in range(width)] for _ in range(height)]
        self.words_placed = []
        self.bonus_words = []  # unlisted words also hidden in the grid

    def can_place(self, word: str, x: int, y: int, dx: int, dy: int) -> bool:
        """Check if a word can be placed at (x, y) in direction (dx, dy)."""
        if not (0 <= x + dx * (len(word) - 1) < self.width): return False
        if not (0 <= y + dy * (len(word) - 1) < self.height): return False
        
        for i, char in enumerate(word):
            curr_x, curr_y = x + dx * i, y + dy * i
            if self.grid[curr_y][curr_x] != "" and self.grid[curr_y][curr_x] != char:
                return False
        return True

    def place(self, word: str, x: int, y: int, dx: int, dy: int):
        """Place a word on the grid."""
        for i, char in enumerate(word):
            self.grid[y + dy * i][x + dx * i] = char
        self.words_placed.append({'word': word, 'start_x': x, 'start_y': y, 'dx': dx, 'dy': dy})

    def _calculate_overlap(self) -> float:
        """Calculates the percentage of placed words that overlap with at least one other word."""
        if len(self.words_placed) < 2: return 0.0
        
        total_cells = set()
        for placement in self.words_placed:
            for k in range(len(placement['word'])):
                total_cells.add((placement['start_x'] + placement['dx'] * k,
                                  placement['start_y'] + placement['dy'] * k))

        # Count unique cells occupied by words
        unique_word_cells = len(total_cells)

        # Calculate total cells if words were placed without any overlap
        sum_of_word_lengths = sum(len(p['word']) for p in self.words_placed)

        if sum_of_word_lengths == 0: return 0.0

        # Overlap is (sum of lengths - unique cells) / sum of lengths
        return (sum_of_word_lengths - unique_word_cells) / sum_of_word_lengths

    def _calculate_puzzle_score(self, num_words_placed: int, overlap_percentage: float) -> float:
        """
        Calculates a score for the puzzle based on words placed and overlap.
        Prioritizes more words and higher overlap.
        """
        # Scale factors to give more weight to words placed and then overlap
        score = (num_words_placed * 1000) + (overlap_percentage * 100)
        return score

    def generate(self, word_pool: List[str], num_words: int, directions: List[Tuple[int, int]]):
        """Fill the grid with words from the pool and fill remaining with random letters."""
        # Sort word_pool by length descending to prioritize placing longer words first
        word_pool.sort(key=len, reverse=True)
        
        max_height = 40  # Maximum height to prevent infinite growth
        best_grid = None
        best_words_placed = []
        best_score = -1.0

        # Growth loop: increase height if words don't fit
        while self.height <= max_height:
            placed_all_at_this_height = False
            
            # Multiple attempts per height to maximize overlap
            for attempt in range(40):
                current_attempt_grid = [['' for _ in range(self.width)] for _ in range(self.height)]
                current_attempt_words_placed = []

                # Context swap for internal class logic
                original_grid = self.grid
                original_words_placed = self.words_placed
                self.grid = current_attempt_grid
                self.words_placed = current_attempt_words_placed
                
                current_word_pool = list(set(word_pool))
                random.shuffle(current_word_pool)
                
                count = 0
                for word in current_word_pool:
                    if count >= num_words: break
                    
                    placed = False
                    max_placement_attempts = self.width * self.height * 2
                    placement_attempts = 0 
                    while not placed and placement_attempts < max_placement_attempts:
                        dx, dy = random.choice(directions)
                        
                        # Basic fit check before calculating precise bounds
                        if (dx != 0 and len(word) > self.width) or (dy != 0 and len(word) > self.height):
                            placement_attempts += 1
                            continue

                        min_x = 0 if dx >= 0 else len(word) - 1
                        max_x = self.width - 1 if dx <= 0 else self.width - len(word)
                        min_y = 0 if dy >= 0 else len(word) - 1
                        max_y = self.height - 1 if dy <= 0 else self.height - len(word)

                        if min_x > max_x or min_y > max_y:
                            placement_attempts += 1
                            continue
                            
                        x = random.randint(min_x, max_x)
                        y = random.randint(min_y, max_y)
                        
                        if self.can_place(word, x, y, dx, dy):
                            self.place(word, x, y, dx, dy)
                            placed = True
                            count += 1
                        placement_attempts += 1
                
                current_overlap = self._calculate_overlap()
                current_score = self._calculate_puzzle_score(len(self.words_placed), current_overlap)

                if len(self.words_placed) == num_words:
                    placed_all_at_this_height = True

                if current_score > best_score:
                    best_score = current_score
                    best_grid = [row[:] for row in self.grid]
                    best_words_placed = list(self.words_placed)
                    logger.debug(f"H={self.height}: New best score {best_score:.2f} with {len(best_words_placed)} words.")

                self.grid = original_grid
                self.words_placed = original_words_placed
            
            if placed_all_at_this_height:
                break
            
            self.height += 1
            logger.debug(f"Growing wordsearch grid to height {self.height}")

        # After all attempts, apply the best found puzzle
        if best_grid is not None:
            self.grid = best_grid
            self.words_placed = best_words_placed
            self.height = len(self.grid)

            # Place distractor words (words from pool not in the target find list)
            target_words_set = {p['word'] for p in self.words_placed}
            distractor_pool = [w for w in word_pool if w not in target_words_set]
            random.shuffle(distractor_pool)
            
            # Try to add some distractors - up to half of the find list or max 8
            num_distractors = min(len(distractor_pool), num_words // 2, 8)
            distractors_added = 0
            
            for distractor in distractor_pool:
                if distractors_added >= num_distractors:
                    break
                
                # Limited attempts per distractor to keep generation fast
                for _ in range(15):
                    dx, dy = random.choice(directions)
                    
                    if (dx != 0 and len(distractor) > self.width) or (dy != 0 and len(distractor) > self.height):
                        continue

                    min_x = 0 if dx >= 0 else len(distractor) - 1
                    max_x = self.width - 1 if dx <= 0 else self.width - len(distractor)
                    min_y = 0 if dy >= 0 else len(distractor) - 1
                    max_y = self.height - 1 if dy <= 0 else self.height - len(distractor)

                    if min_x > max_x or min_y > max_y:
                        continue
                        
                    x = random.randint(min_x, max_x)
                    y = random.randint(min_y, max_y)
                    
                    if self.can_place(distractor, x, y, dx, dy):
                        # Manual placement (bypassing self.place so they aren't added to target list)
                        for i, char in enumerate(distractor):
                            self.grid[y + dy * i][x + dx * i] = char
                        self.bonus_words.append(distractor)
                        distractors_added += 1
                        break

        else:
            logger.warning(f"Could not generate a full word search after growing to height {self.height}.")
        
        # Fill remaining empty cells with random letters
        for y in range(self.height):
            for x in range(self.width):
                if self.grid[y][x] == "":
                    self.grid[y][x] = random.choice(string.ascii_uppercase)

def render_wordsearch_grid(grid: List[List[str]], cell_size: int, font_path: str = None) -> Image.Image:
    """Renders the word search grid as a 1-bit bitmap."""
    height = len(grid)
    width = len(grid[0]) if height > 0 else 0
    img_w = width * cell_size
    img_h = height * cell_size
    img = Image.new("1", (img_w, img_h), 1) # White background
    draw = ImageDraw.Draw(img)
    
    try:
        # Use a bold/thick font for readability
        font_size = int(cell_size * 0.7)
        font = ImageFont.truetype(font_path, font_size) if font_path else ImageFont.load_default()
    except:
        font = ImageFont.load_default()

    # No grid lines: open letters are easier to read and to circle words in.
    # Draw letters
    for y, row in enumerate(grid):
        for x, char in enumerate(row):
            if font:
                bbox = draw.textbbox((0, 0), char, font=font)
                w = bbox[2] - bbox[0]
                h = bbox[3] - bbox[1]
                
                # Center text in cell
                text_x = x * cell_size + (cell_size - w) // 2 - bbox[0]
                text_y = y * cell_size + (cell_size - h) // 2 - bbox[1]
                draw.text((text_x, text_y), char, font=font, fill=0)
            else:
                draw.text((x * cell_size + cell_size // 4, y * cell_size + cell_size // 4), char, fill=0)
                
    return img

def _title_row(width: int, title: str, detail: str):
    big = rd.font("bold", 24)
    plain = rd.font("regular", 18)
    image, draw = rd.canvas(width, 30)
    rd.text(draw, (0, 24), rd.clean(title, big), big, anchor="ls")
    rd.text(draw, (width, 24), detail, plain, anchor="rs")
    return image


def _word_columns(width: int, words):
    """The words to find in two columns, each with a box to tick."""
    fnt = rd.font("medium", 18)
    half = (len(words) + 1) // 2
    columns = [words[:half], words[half:]]
    image, draw = rd.canvas(width, max(1, half) * 28)
    for col, items in enumerate(columns):
        x = col * (width // 2)
        for row, word in enumerate(items):
            y = row * 28
            draw.rectangle([x, y + 5, x + 15, y + 20], outline=rd.BLACK, width=2)
            rd.text(draw, (x + 24, y + 19), word, fnt, anchor="ls", tracking=1)
    return image


@register_module(
    type_id="wordsearch",
    label="Word Search",
    description="A themed word search with the words to find",
    icon="magnifying-glass",
    offline=True,
    category="games",
    config_schema={
        "type": "object",
        "description": "A themed word search. The word list prints under the grid. No internet needed.",
        "properties": {
            "difficulty": {
                "type": "string",
                "title": "Difficulty",
                "enum": ["Easy", "Hard"],
                "default": "Easy"
            },
            "theme": {
                "type": "string",
                "title": "Theme",
                "description": "Printed as the puzzle's title.",
                "default": RANDOM_THEME,
                **_theme_options(),
            },
            "num_words": {
                "type": "integer",
                "title": "Words to find",
                "default": DEFAULT_NUM_WORDS,
                "minimum": MIN_NUM_WORDS,
                "maximum": MAX_NUM_WORDS
            },
        }
    },
    ui_schema={"theme": {"ui:widget": "select"}},
)
def execute_wordsearch(printer, config: Dict[str, Any], module_name: str = None):
    """Word search module implementation."""
    num_words = _clamp_num_words(config.get("num_words", DEFAULT_NUM_WORDS))
    difficulty = config.get("difficulty", "Easy")
    
    # 1. Pick a theme and its words
    theme, word_pool = pick_theme(config)
    if not word_pool:
        print_top(printer, module_name or "WORD SEARCH", icon="magnifying-glass")
        print_notice(printer, "Can't load the word list.", "Try again, or install the latest update in Settings.")
        return

    # 2. Determine settings based on difficulty (constant width 12, varying height)
    grid_width = 12
    grid_height = 12 # Fixed initial height for all difficulties
    
    if difficulty == "Easy":
        directions = DIRECTIONS_EASY
    else: # Hard
        directions = DIRECTIONS_HARD

    # 3. Generate Puzzle
    gen = WordSearchGenerator(grid_width, grid_height)
    # Words must fit within width (12) or the maximum possible growth height (approx 20)
    valid_pool = [w for w in word_pool if len(w) <= 20]
    gen.generate(valid_pool, num_words, directions)
    
    # 4. Print Layout
    print_top(printer, module_name or "WORD SEARCH", icon="magnifying-glass", tag=str(difficulty))
    bonus = len(gen.bonus_words)
    count = f"{len(gen.words_placed)} words" + (f" + {bonus} bonus" if bonus else "")
    print_drawn(printer, lambda width: _title_row(width, theme.title(), count), space_after=8, text=f"{theme.title()} {count}")

    # Calculate cell size to fill width (384 dots)
    printer_width = getattr(printer, "PRINTER_WIDTH_DOTS", 384)
    cell_size = printer_width // grid_width
    
    font_path = None
    if hasattr(printer, "_get_font"):
        f = printer._get_font("bold")
        if hasattr(f, "path"):
            font_path = f.path
            
    grid_img = render_wordsearch_grid(gen.grid, cell_size, font_path)
    printer.print_image(grid_img)

    # 5. Word List, to tick off, in two columns
    print_section(printer, "Find")
    placed_words = sorted(p['word'] for p in gen.words_placed)
    print_drawn(printer, lambda width: _word_columns(width, placed_words), text=", ".join(placed_words))
    if bonus:
        hidden = "1 more theme word is" if bonus == 1 else f"{bonus} more theme words are"
        space(printer)
        printer.print_caption(f"Bonus: {hidden} hidden in the grid, not on the list.")
