"""Works out simple Excel sums that Excel itself has not worked out yet, such as in a file that was just made."""
import ast
import operator
import re

WORK = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
MOST_CELLS = 100_000


def _place(ref):
    letters, number = re.fullmatch(r"([A-Z]{1,3})(\d+)", ref).groups()
    column = 0
    for letter in letters:
        column = column * 26 + ord(letter) - 64
    return int(number) - 1, column - 1


class Sums:
    """grid is the rows of a sheet. A formula in it is a text that starts with =."""

    def __init__(self, grid):
        self.grid, self.known = grid, {}

    def value(self, row, column, depth=0):
        """The value of a cell. A formula that is not simple stays as it is."""
        cell = self.grid[row][column] if row < len(self.grid) and column < len(self.grid[row]) else None
        if not isinstance(cell, str) or not cell.startswith("="):
            return cell
        if (row, column) not in self.known:
            self.known[row, column] = cell  # so that a circle ends
            try:
                self.known[row, column] = self._work_out(cell[1:], depth)
            except (ValueError, SyntaxError, TypeError, ZeroDivisionError, RecursionError, OverflowError):
                pass
        return self.known[row, column]

    def _work_out(self, text, depth):
        if depth > 50 or len(text) > 300 or '"' in text or "^" in text:
            raise ValueError
        text = re.sub(r"([A-Z]{1,3}\d+):([A-Z]{1,3}\d+)", r"AREA(\1,\2)", text.replace("$", ""))
        return self._part(ast.parse(text, mode="eval").body, depth)

    def _cells(self, node, depth):
        """The numbers in one part of a function: an area, a cell or a sum."""
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "AREA":
            (top, left), (bottom, right) = (_place(part.id) for part in node.args)
            if (bottom - top + 1) * (right - left + 1) > MOST_CELLS:
                raise ValueError
            cells = [self.value(r, c, depth + 1) for r in range(top, bottom + 1) for c in range(left, right + 1)]
            if any(isinstance(cell, str) and cell.startswith("=") for cell in cells):
                raise ValueError
            return [cell for cell in cells if isinstance(cell, (int, float)) and not isinstance(cell, bool)]
        return [self._part(node, depth)]

    def _part(self, node, depth):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.Name):
            value = self.value(*_place(node.id), depth + 1) if re.fullmatch(r"[A-Z]{1,3}\d+", node.id) else ""
            if isinstance(value, str):
                raise ValueError
            return 0 if value is None else value
        if isinstance(node, ast.BinOp) and type(node.op) in WORK:
            return WORK[type(node.op)](self._part(node.left, depth), self._part(node.right, depth))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -self._part(node.operand, depth)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "ROUND" and len(node.args) == 2:
                return round(self._part(node.args[0], depth), int(self._part(node.args[1], depth)))
            numbers = [number for part in node.args for number in self._cells(part, depth)]
            if node.func.id == "AVERAGE":
                return sum(numbers) / len(numbers)
            if node.func.id in ("SUM", "MIN", "MAX", "COUNT"):
                return {"SUM": sum, "MIN": min, "MAX": max, "COUNT": len}[node.func.id](numbers)
        raise ValueError
