"""Plain text for the terminal."""

from collections.abc import Iterable, Sequence


def clean(text: str) -> str:
    """Boards and models write some texts. Control characters could fake what you see."""
    return "".join(letter if letter.isprintable() else " " for letter in text)


def clean_lines(text: str) -> str:
    return "\n".join(clean(line) for line in text.splitlines())


def table(header: Sequence[str], rows: Iterable[Sequence[str]]) -> str:
    cells = [[clean(cell) for cell in row] for row in [header, *rows]]
    widths = [max(map(len, column)) for column in zip(*cells, strict=True)]
    return "\n".join("  ".join(map(str.ljust, row, widths)).rstrip() for row in cells)
