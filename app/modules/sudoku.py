import random
from typing import Dict, Any, List
from PIL import Image, ImageDraw
from app.module_registry import register_module
from app.receipt import print_top


class SudokuGenerator:
    def __init__(self):
        self.grid = [[0 for _ in range(9)] for _ in range(9)]

    def is_valid(self, grid, row, col, num):
        """Checks if placing num at grid[row][col] is valid."""
        # Check Row
        for x in range(9):
            if grid[row][x] == num:
                return False

        # Check Column
        for x in range(9):
            if grid[x][col] == num:
                return False

        # Check 3x3 Box
        start_row = row - row % 3
        start_col = col - col % 3
        for i in range(3):
            for j in range(3):
                if grid[i + start_row][j + start_col] == num:
                    return False
        return True

    def solve(self, grid):
        """Solves the grid using backtracking. Returns True if solved."""
        for i in range(9):
            for j in range(9):
                if grid[i][j] == 0:
                    for num in range(1, 10):
                        if self.is_valid(grid, i, j, num):
                            grid[i][j] = num
                            if self.solve(grid):
                                return True
                            grid[i][j] = 0
                    return False
        return True

    def generate_full_board(self):
        """Generates a completely filled valid Sudoku board."""
        self.grid = [[0 for _ in range(9)] for _ in range(9)]

        # Fill diagonal 3x3 matrices first (independent of each other)
        for i in range(0, 9, 3):
            self.fill_box(i, i)

        # Solve the rest to fill the board
        self.solve(self.grid)

    def fill_box(self, row, col):
        """Fills a 3x3 box with random 1-9."""
        num = 0
        for i in range(3):
            for j in range(3):
                while True:
                    num = random.randint(1, 9)
                    if not self.used_in_box(row, col, num):
                        break
                self.grid[row + i][col + j] = num

    def used_in_box(self, row_start, col_start, num):
        for i in range(3):
            for j in range(3):
                if self.grid[row_start + i][col_start + j] == num:
                    return True
        return False

    def count_solutions(self, grid, limit=2):
        """Counts solutions up to 'limit'. Returns count (0, 1, or 2+)."""
        count = [0]  # Use list to allow modification in nested function
        
        def solve_count(g):
            if count[0] >= limit:
                return
            for i in range(9):
                for j in range(9):
                    if g[i][j] == 0:
                        for num in range(1, 10):
                            if self.is_valid(g, i, j, num):
                                g[i][j] = num
                                solve_count(g)
                                g[i][j] = 0
                                if count[0] >= limit:
                                    return
                        return
            count[0] += 1
        
        # Work on a copy to avoid modifying original
        grid_copy = [row[:] for row in grid]
        solve_count(grid_copy)
        return count[0]

    def remove_digits(self, count=40):
        """Removes digits while ensuring unique solution."""
        # Get all filled cells and shuffle them
        cells = [(r, c) for r in range(9) for c in range(9) if self.grid[r][c] != 0]
        random.shuffle(cells)
        
        removed = 0
        for row, col in cells:
            if removed >= count:
                break
            
            # Tentatively remove the digit
            backup = self.grid[row][col]
            self.grid[row][col] = 0
            
            # Check if puzzle still has exactly one solution
            if self.count_solutions(self.grid, limit=2) != 1:
                # Not unique, restore the digit
                self.grid[row][col] = backup
            else:
                removed += 1


def generate_puzzle(difficulty="medium"):
    """Generates a puzzle grid."""
    gen = SudokuGenerator()
    gen.generate_full_board()

    # Simple difficulty mapping
    remove_count = 20
    if difficulty.lower() == "hard":
        remove_count = 50
    elif difficulty.lower() == "medium":
        remove_count = 40
    elif difficulty.lower() == "easy":
        remove_count = 20

    gen.remove_digits(remove_count)
    return gen.grid


BOX_LINE = 4  # 3x3 box borders and the outer frame
CELL_LINE = 2  # lines between cells inside a box


def _line_width(index: int) -> int:
    """Width of grid line `index` (0-9): box lines are heavy, the rest light."""
    return BOX_LINE if index % 3 == 0 else CELL_LINE


def sudoku_size(cell_size: int) -> int:
    return 9 * cell_size + sum(_line_width(i) for i in range(10))


def cell_size_for_width(width: int) -> int:
    """Largest cell size whose grid fits in `width` dots."""
    lines = sum(_line_width(i) for i in range(10))
    return (width - lines) // 9


def draw_sudoku_image(grid: List[List[int]], cell_size: int, font) -> Image.Image:
    """Draw a Sudoku grid as a bitmap image.

    Every line is at least 2 dots so it prints solid; box borders are 4 dots so the
    3x3 boxes read at a glance.

    Args:
        grid: 9x9 grid where 0 = empty, 1-9 = number
        cell_size: Size of each cell in pixels
        font: Font for drawing numbers
    """
    total_size = sudoku_size(cell_size)
    image = Image.new("1", (total_size, total_size), 1)
    draw = ImageDraw.Draw(image)

    # Start position of each line; cells sit between consecutive lines.
    starts = []
    pos = 0
    for i in range(10):
        starts.append(pos)
        pos += _line_width(i) + cell_size

    for i, start in enumerate(starts):
        end = start + _line_width(i) - 1
        draw.rectangle([start, 0, end, total_size - 1], fill=0)
        draw.rectangle([0, start, total_size - 1, end], fill=0)

    for row in range(9):
        for col in range(9):
            value = grid[row][col]
            if not value:
                continue
            x0 = starts[col] + _line_width(col)
            y0 = starts[row] + _line_width(row)
            centre = (x0 + cell_size / 2, y0 + cell_size / 2)
            if font:
                draw.text(centre, str(value), font=font, fill=0, anchor="mm")
            else:
                draw.text((x0 + cell_size // 3, y0 + cell_size // 3), str(value), fill=0)

    return image


@register_module(
    type_id="sudoku",
    label="Sudoku",
    description="A Sudoku puzzle, easy, medium or hard",
    icon="grid-nine",
    offline=True,
    category="games",
    config_schema={
        "type": "object",
        "description": "A new puzzle every print. Easy is quick; Hard takes a coffee or two.",
        "properties": {
             "difficulty": {
                 "type": "string", 
                 "title": "Difficulty", 
                 "enum": ["Easy", "Medium", "Hard"], 
                 "default": "Easy"
             }
        }
    }
)
def format_sudoku_receipt(
    printer, config: Dict[str, Any] = None, module_name: str = None
):
    """Prints a Sudoku puzzle."""

    # Default Difficulty
    difficulty = "Easy"
    if config and "difficulty" in config:
        difficulty = config["difficulty"]


    grid = generate_puzzle(difficulty)

    print_top(printer, module_name or "SUDOKU", icon="grid-nine", tag=difficulty.title())

    printer_width_dots = getattr(printer, "PRINTER_WIDTH_DOTS", 384)
    cell_size = cell_size_for_width(printer_width_dots)

    get_font = getattr(printer, "_get_font", lambda s: None)
    font = get_font("bold_lg") or get_font("bold")

    printer.print_image(draw_sudoku_image(grid, cell_size, font))
    printer.print_caption("Fill each row, column and box with 1 to 9.")
