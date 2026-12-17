"""Looks shared by the overlays: the dark narration panel and the parchment windows (see
docs/ui-design.md and D-32)."""
from __future__ import annotations

from pathlib import Path

# Parchment (quest log, and the narration panel's `parchment` style)
PARCHMENT_TOP = (243, 228, 192, 236)
PARCHMENT_BOTTOM = (226, 204, 156, 236)
BORDER = (110, 78, 38, 255)
INK = "#2b1d0e"
INK_SOFT = "#5a4224"

# Dark panel (the narration panel's default `dark` style): near-black, see-through, thin bronze edge,
# gold title, cream body, grey credit line, like the game's tooltips.
DARK_FILL = (10, 8, 6, 220)
DARK_EDGE = (0, 0, 0, 255)
DARK_BRONZE = (107, 84, 39, 255)
GOLD = "#ffd100"
CREAM = "#f2e6c9"
GREY = "#a89c84"
GREY_SOFT = "#8f8574"
ICON_RING = (138, 107, 46, 255)
ICON_FILL = (27, 22, 15, 255)
ICON_GLYPH = (232, 199, 106, 255)

# Journal (recall): a dark leather cover around a parchment spread, maroon buttons with gold text.
COVER = (59, 36, 20, 250)
COVER_LINE = (122, 90, 42, 255)
PAGE = "#e9d7ae"
PAGE_EDGE = "#b8996a"
LINK = "#7a3b0c"
SELECT = "rgba(122, 59, 12, 36)"
JOURNAL_CLOSE_CSS = ("QPushButton { background: #1b120a; border: 1px solid #8a6b2e; border-radius: 3px; "
                     "color: #e8c76a; font-size: 14px; } QPushButton:hover { border-color: #e8c76a; }")

# Fonts: open stand-ins for the game's own (Cinzel for its carved title capitals, Alegreya for its
# flared body serif), bundled under the SIL Open Font License. Georgia is the fallback.
FONT_DIR = Path(__file__).parent / "fonts"
BUNDLED_TITLE = FONT_DIR / "Cinzel.ttf"
BUNDLED_BODY = FONT_DIR / "Alegreya.ttf"
FALLBACK_FONT = "Georgia"
TITLE_FONT = FALLBACK_FONT  # set by load_fonts()
BODY_FONT = FALLBACK_FONT

_loaded: dict[str, str] = {}


def _family(spec: str, bundled: Path) -> str:
    """A font family from a font file path, an installed family name, or '' for the bundled font."""
    from PyQt6.QtGui import QFontDatabase

    path = Path(spec).expanduser() if spec else bundled
    if spec and not path.is_file():
        return spec  # an installed family name
    key = str(path)
    if key not in _loaded:
        fid = QFontDatabase.addApplicationFont(key)
        fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
        _loaded[key] = fams[0] if fams else FALLBACK_FONT
    return _loaded[key]


def load_fonts(title: str = "", body: str = "") -> tuple[str, str]:
    """Register the title and body fonts (needs a QApplication) and make them the theme's fonts."""
    global TITLE_FONT, BODY_FONT
    TITLE_FONT = _family(title, BUNDLED_TITLE)
    BODY_FONT = _family(body, BUNDLED_BODY)
    return TITLE_FONT, BODY_FONT


def body_css(size: int, color: str = INK) -> str:
    return (f"QTextBrowser {{ background: transparent; border: none; color: {color}; "
            f"font-family: '{BODY_FONT}', '{FALLBACK_FONT}', serif; font-size: {size}px; }}")


def journal_list_css(size: int) -> str:
    return (f"QListWidget {{ background: transparent; border: none; color: {INK}; outline: none; "
            f"font-family: '{BODY_FONT}', '{FALLBACK_FONT}', serif; font-size: {size}px; }} "
            f"QListWidget::item {{ padding: 6px 8px; border-radius: 2px; }} "
            f"QListWidget::item:selected {{ background: {SELECT}; color: {INK}; }}")


def journal_button_css(size: int) -> str:
    return (f"QPushButton {{ background: #5a1a0e; border: 1px solid #c9a24a; border-radius: 3px; color: {GOLD}; "
            f"font-family: '{BODY_FONT}', '{FALLBACK_FONT}', serif; font-size: {size}px; padding: 4px 12px; }} "
            f"QPushButton:hover {{ background: #6e2413; }} "
            f"QPushButton:disabled {{ background: #3a1a12; border-color: #6b5636; color: #8f8574; }}")
