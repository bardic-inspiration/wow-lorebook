"""Parchment look shared by the overlays."""
PARCHMENT_TOP = (243, 228, 192, 236)
PARCHMENT_BOTTOM = (226, 204, 156, 236)
BORDER = (110, 78, 38, 255)
INK = "#2b1d0e"
INK_SOFT = "#5a4224"
TITLE_FONT = "Georgia"
BODY_FONT = "Georgia"


def body_css(size: int) -> str:
    return (f"QTextBrowser {{ background: transparent; border: none; color: {INK}; "
            f"font-family: '{BODY_FONT}', 'Palatino Linotype', serif; font-size: {size}px; }}")
