"""PyQt6 overlays: narrative parchment, quest log panel, bio editor and NPC prompt."""
from __future__ import annotations

from PyQt6.QtCore import QEasingCurve, QPointF, QPropertyAnimation, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF
from PyQt6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit,
                             QTextBrowser, QVBoxLayout, QWidget)

from . import theme

OVERLAY_FLAGS = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)


class Parchment(QWidget):
    """Frameless, always-on-top, translucent window that paints a panel: parchment, or the dark
    tooltip-style panel (`style="dark"`)."""

    def __init__(self, click_through: bool, style: str = "parchment"):
        super().__init__(None)
        self._click_through = click_through
        self.style_name = style
        self._apply_flags()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

    def _apply_flags(self) -> None:
        flags = OVERLAY_FLAGS
        if self._click_through:
            flags |= Qt.WindowType.WindowTransparentForInput | Qt.WindowType.WindowDoesNotAcceptFocus
        visible = self.isVisible()
        self.setWindowFlags(flags)
        if visible:
            self.show()

    @property
    def click_through(self) -> bool:
        return self._click_through

    def set_click_through(self, on: bool) -> None:
        if on != self._click_through:
            self._click_through = on
            self._apply_flags()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        if self.style_name == "dark":
            self._paint_dark(p)
            return
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(2, 2, -2, -2)
        path = QPainterPath()
        path.addRoundedRect(r, 10, 10)
        grad = QLinearGradient(r.topLeft(), r.bottomLeft())
        grad.setColorAt(0, QColor(*theme.PARCHMENT_TOP))
        grad.setColorAt(1, QColor(*theme.PARCHMENT_BOTTOM))
        p.fillPath(path, grad)
        p.setPen(QPen(QColor(*theme.BORDER), 2))
        p.drawPath(path)
        p.setPen(QPen(QColor(*theme.BORDER[:3], 90), 1))
        p.drawRoundedRect(r.adjusted(5, 5, -5, -5), 7, 7)

    def _paint_dark(self, p: QPainter) -> None:
        """Near-black see-through fill, 1 px black edge, thin bronze line inside it, square-ish corners:
        the game's tooltip look, drawn with plain fills (no textures, no per-frame effects)."""
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(r, 3, 3)
        p.fillPath(path, QColor(*theme.DARK_FILL))
        p.setPen(QPen(QColor(*theme.DARK_EDGE), 1))
        p.drawPath(path)
        p.setPen(QPen(QColor(*theme.DARK_BRONZE), 1))
        p.drawRoundedRect(r.adjusted(1, 1, -1, -1), 2, 2)
        p.setPen(QPen(QColor(0, 0, 0, 150), 1))
        p.drawRect(r.adjusted(2, 2, -2, -2))


ANCHORS = ("topleft", "topright", "bottomleft", "bottomright", "topcenter", "bottomcenter")


def place_window(w: QWidget, anchor: str, margin: int = -1) -> None:
    """Move `w` to an anchor of the primary screen. margin -1 = automatic: 24 px at the corners, and
    at bottom or top centre 13% of the screen height, which clears the game's action bars."""
    screen = QApplication.primaryScreen()
    geo = screen.availableGeometry() if screen else None
    if geo is None:
        return
    centre = anchor.endswith("center")
    mx = 24 if margin < 0 else margin
    my = (int(geo.height() * 0.13) if centre else 24) if margin < 0 else margin
    if centre:
        x = geo.left() + (geo.width() - w.width()) // 2
    else:
        x = geo.left() + mx if "left" in anchor else geo.right() - w.width() - mx
    y = geo.top() + my if anchor.startswith("top") else geo.bottom() - w.height() - my
    w.move(x, y)


class ModeIcon(QWidget):
    """The round slot at the left of the dark panel, where a talking head shows a face: a compass for
    Location, a speech mark for NPC chat, an eye for Inspect, an open book otherwise."""

    def __init__(self, size: int = 48):
        super().__init__()
        self.mode = ""
        self.setFixedSize(size, size)

    def set_mode(self, mode: str) -> None:
        if mode != self.mode:
            self.mode = mode
            self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = self.width()
        r = QRectF(1, 1, s - 2, s - 2)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(*theme.ICON_FILL))
        p.drawEllipse(r)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(*theme.ICON_RING), 2))
        p.drawEllipse(r.adjusted(1, 1, -1, -1))
        p.setPen(QPen(QColor(0, 0, 0), 1.5))
        p.drawEllipse(r.adjusted(3, 3, -3, -3))
        # glyph on a 24-unit grid, centred
        k = s / 40.0
        p.translate(s / 2 - 12 * k, s / 2 - 12 * k)
        p.scale(k, k)
        p.setPen(QPen(QColor(*theme.ICON_GLYPH), 1.6, cap=Qt.PenCapStyle.RoundCap,
                      join=Qt.PenJoinStyle.RoundJoin))
        if self.mode == "location":
            p.drawEllipse(QRectF(3, 3, 18, 18))
            p.drawPolygon(QPolygonF([QPointF(15.5, 8.5), QPointF(13, 13), QPointF(8.5, 15.5), QPointF(11, 11)]))
        elif self.mode == "npc":
            path = QPainterPath()
            path.addRoundedRect(QRectF(3, 4, 18, 12), 4, 4)
            p.drawPath(path)
            p.drawPolyline(QPolygonF([QPointF(8, 16), QPointF(7, 20.5), QPointF(12, 16)]))
        elif self.mode == "inspect":
            eye = QPainterPath()
            eye.moveTo(2, 12)
            eye.quadTo(12, 3, 22, 12)
            eye.quadTo(12, 21, 2, 12)
            p.drawPath(eye)
            p.drawEllipse(QRectF(9, 9, 6, 6))
        else:
            p.drawPolyline(QPolygonF([QPointF(12, 7), QPointF(4, 5), QPointF(4, 18), QPointF(12, 20),
                                      QPointF(20, 18), QPointF(20, 5), QPointF(12, 7), QPointF(12, 20)]))


def split_title(title: str, mode: str) -> tuple[str, str]:
    """'Lakeshire, Redridge Mountains' -> ('Lakeshire', 'Redridge Mountains') for places; NPC names
    stay whole."""
    if mode in ("location", "inspect") and ", " in title:
        head, tail = title.split(", ", 1)
        return head, tail
    return title, ""


class NarrativeOverlay(Parchment):
    """Streams the narrator's text. Click-through until locked; locked = stays up and scrolls.
    Dark tooltip-style panel by default (`style="parchment"` for the old look)."""

    dismissed = pyqtSignal()
    REPAINT_MS = 50  # streamed tokens are drawn at most ~20 times a second

    def __init__(self, width: int = 520, anchor: str = "bottomcenter", font_size: int = 16,
                 linger_seconds: float = 25.0, style: str = "dark", margin: int = -1):
        super().__init__(click_through=True, style="parchment" if style == "parchment" else "dark")
        dark = self.style_name == "dark"
        self.anchor = anchor
        self.margin = margin
        self.linger_ms = int(linger_seconds * 1000)
        self.locked = False
        self.streaming = False
        self.recall_hint = ""  # e.g. "Ctrl+Alt+R to recall", set when the hotkey is live
        self._text = ""
        self._sources: list[str] | None = None
        self._note = ""
        self.setFixedWidth(width)
        ink, soft = (theme.CREAM, theme.GREY_SOFT) if dark else (theme.INK, theme.INK_SOFT)
        outer = QHBoxLayout(self)
        outer.setContentsMargins(14, 12, 18, 10) if dark else outer.setContentsMargins(22, 16, 22, 14)
        outer.setSpacing(14)
        self.icon = ModeIcon(48)
        self.icon.setVisible(dark)
        outer.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        lay = QVBoxLayout()
        lay.setSpacing(4)
        outer.addLayout(lay, 1)
        head = QHBoxLayout()
        head.setSpacing(10)
        self.title = QLabel("")
        tf = QFont(theme.TITLE_FONT, font_size + 2)
        tf.setBold(True)
        self.title.setFont(tf)
        self.title.setStyleSheet(f"color: {theme.GOLD if dark else theme.INK};")
        self.subtitle = QLabel("")
        self.subtitle.setStyleSheet(f"color: {theme.GREY if dark else theme.INK_SOFT}; "
                                    f"font-family: '{theme.BODY_FONT}'; font-size: {max(font_size - 3, 10)}px;")
        head.addWidget(self.title)
        head.addWidget(self.subtitle, 1, Qt.AlignmentFlag.AlignBottom)
        self.body = QTextBrowser()
        self.body.setStyleSheet(theme.body_css(font_size, ink))
        self.body.setOpenExternalLinks(False)
        self.body.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        foot = QHBoxLayout()
        foot_css = f"color: {soft}; font-family: '{theme.BODY_FONT}'; font-size: {max(font_size - 4, 10)}px;"
        self.footer = QLabel("")
        self.footer.setStyleSheet(foot_css)
        self.footer.setWordWrap(True)
        self.hint = QLabel("")
        self.hint.setStyleSheet(foot_css)
        foot.addWidget(self.footer, 1)
        foot.addWidget(self.hint, 0, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        lay.addLayout(head)
        lay.addWidget(self.body, 1)
        lay.addLayout(foot)
        self._max_h = int(width * 0.62)
        self._min_h = 110 if dark else 150
        self.setFixedHeight(self._min_h)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._fade.finished.connect(self._fade_done)
        self._linger = QTimer(self, singleShot=True)
        self._linger.timeout.connect(self.dismiss)
        self._repaint = QTimer(self, singleShot=True)
        self._repaint.setInterval(self.REPAINT_MS)
        self._repaint.timeout.connect(self._flush)

    # ---- content -----------------------------------------------------------------------------
    @property
    def text(self) -> str:
        return self._text

    @property
    def showing(self) -> bool:
        """Visible and not fading out."""
        fading_out = (self._fade.state() == QPropertyAnimation.State.Running and self._fade.endValue() == 0.0)
        return self.isVisible() and not fading_out

    def _set_title(self, title: str, mode: str) -> None:
        if self.style_name == "dark":
            head, tail = split_title(title, mode)
            self.icon.set_mode(mode)
        else:
            head, tail = title, ""
        self.title.setText(head)
        self.subtitle.setText(tail)

    def begin(self, title: str, placeholder: str = "…", mode: str = "") -> None:
        self._linger.stop()
        self._fade.stop()
        self._repaint.stop()
        self.streaming = True
        self._text = ""
        self._set_title(title, mode)
        self.body.setPlainText(placeholder)
        self.setFixedHeight(self._min_h)
        self._sources, self._note = None, ""
        self.footer.setText(self._footer(None))
        self.hint.setText(self.recall_hint)
        place_window(self, self.anchor, self.margin)
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self._animate(1.0, 200)

    def _fit(self) -> None:
        """Grow with the text up to the maximum height; scroll beyond that."""
        doc = self.body.document()
        doc.setTextWidth(self.body.viewport().width() or self.width() - 110)
        chrome = self.height() - self.body.height()
        want = int(doc.size().height()) + chrome + 8
        h = max(self._min_h, min(self._max_h, want))
        if h != self.height():
            self.setFixedHeight(h)
            place_window(self, self.anchor, self.margin)

    def append(self, token: str) -> None:
        """Add streamed text; it is drawn on the next repaint tick, not once per token."""
        self._text += token
        if not self._repaint.isActive():
            self._repaint.start()

    def _flush(self) -> None:
        if self.body.toPlainText() == self._text:
            return
        self.body.setPlainText(self._text)
        self._fit()
        bar = self.body.verticalScrollBar()
        if not self.locked or bar.value() >= bar.maximum() - 4:
            bar.setValue(bar.maximum())

    def finish(self, sources: list[str] | None = None, text: str | None = None, note: str = "") -> None:
        """End the stream. `text` replaces what was streamed (e.g. trimmed to whole sentences);
        `note` goes in the footer before the sources."""
        self.streaming = False
        self._repaint.stop()
        if text is not None:
            self._text = text
        self._flush()
        self._sources, self._note = sources, note
        self.footer.setText(self._footer(sources, note))
        if not self.locked and self.linger_ms > 0:
            self._linger.start(self.linger_ms)

    def show_message(self, title: str, message: str, sources: list[str] | None = None, note: str = "",
                     mode: str = "") -> None:
        self.begin(title, message, mode)
        self._text = message
        self._fit()
        self.finish(sources, note=note)

    def set_placeholder(self, text: str) -> None:
        """Replace the waiting placeholder (only while nothing has streamed yet)."""
        if self.streaming and not self._text:
            self.body.setPlainText(text)
            self._fit()

    def _footer(self, sources: list[str] | None, note: str = "") -> str:
        parts = [note] if note else []
        if sources:
            names = ", ".join(s.rsplit("/", 1)[-1].replace("_", " ").replace("%27", "'") for s in sources[:3])
            parts.append(f"Lore: {names} (warcraft.wiki.gg, CC BY-SA)")
        if self.locked:
            parts.append("Locked: scroll to read, lock key again to release.")
        return "   ".join(parts)

    # ---- lock / dismiss ---------------------------------------------------------------------
    def toggle_lock(self) -> None:
        self.set_locked(not self.locked)

    def set_locked(self, on: bool) -> None:
        self.locked = on
        self.set_click_through(not on)
        if on:
            self._linger.stop()
            if not self.isVisible() and self._text:
                self.setWindowOpacity(1.0)
                self.show()
        elif not self.streaming and self.isVisible() and self.linger_ms > 0:
            self._linger.start(self.linger_ms)
        self.footer.setText(self._footer(self._sources, self._note))

    def dismiss(self) -> None:
        self._linger.stop()
        if self.isVisible():
            self._animate(0.0, 400)

    def _animate(self, to: float, ms: int) -> None:
        self._fade.stop()
        self._fade.setDuration(ms)
        self._fade.setStartValue(self.windowOpacity())
        self._fade.setEndValue(to)
        self._fade.start()

    def _fade_done(self) -> None:
        if self.windowOpacity() <= 0.01:
            self.hide()
            if self.locked:
                self.set_locked(False)
            self.dismissed.emit()


class QuestLogPanel(Parchment):
    """Active quests with objectives, and which of them are close to the player."""

    def __init__(self, anchor: str = "topright", font_size: int = 14):
        super().__init__(click_through=True)
        self.anchor = anchor
        self.setFixedSize(380, 420)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 14, 20, 14)
        title = QLabel("Quest Log")
        f = QFont(theme.TITLE_FONT, font_size + 3)
        f.setBold(True)
        title.setFont(f)
        title.setStyleSheet(f"color: {theme.INK};")
        self.body = QTextBrowser()
        self.body.setStyleSheet(theme.body_css(font_size))
        lay.addWidget(title)
        lay.addWidget(self.body, 1)
        self._html = ""

    def set_quests(self, rows: list[dict]) -> None:
        """rows: {title, level, objectives (list[str]), near (str|None)}"""
        if not rows:
            html = f"<p style='color:{theme.INK_SOFT}'>No active quests.</p>"
        else:
            parts = []
            for r in rows:
                lvl = f" <span style='color:{theme.INK_SOFT}'>[{r['level']}]</span>" if r.get("level") else ""
                near = (f"<br><i style='color:#7a3b0c'>Near you: {_esc(r['near'])}</i>" if r.get("near") else "")
                objs = "".join(f"<br>&nbsp;&nbsp;• {_esc(o)}" for o in r.get("objectives", []))
                parts.append(f"<p><b>{_esc(r['title'])}</b>{lvl}{objs}{near}</p>")
            html = "".join(parts)
        if html != self._html:
            self._html = html
            self.body.setHtml(html)

    def toggle(self) -> None:
        if self.isVisible():
            self.hide()
        else:
            place_window(self, self.anchor)
            self.show()
            self.raise_()


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


class BioEditor(QDialog):
    saved = pyqtSignal(str)

    def __init__(self, text: str):
        super().__init__(None, Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("Character bio")
        self.resize(560, 520)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("This text is added to every prompt. Markdown is fine."))
        self.edit = QPlainTextEdit(text)
        self.edit.setFont(QFont(theme.BODY_FONT, 12))
        lay.addWidget(self.edit, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def _save(self) -> None:
        self.saved.emit(self.edit.toPlainText())
        self.accept()


class NpcPrompt(QDialog):
    """Small always-on-top box: what do you say to <NPC>? Enter sends; empty text = just greet."""

    said = pyqtSignal(str)

    def __init__(self, npc_name: str):
        super().__init__(None, Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.FramelessWindowHint)
        self.setStyleSheet("QDialog { background: #efe0bc; border: 2px solid #6e4e26; border-radius: 8px; }"
                           "QLabel { color: #2b1d0e; font-family: Georgia; font-size: 14px; }"
                           "QLineEdit { background: #fbf3df; color: #2b1d0e; font-size: 14px; padding: 4px; }")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Say to {npc_name} (Enter to speak, Esc to cancel):"))
        self.line = QLineEdit()
        self.line.returnPressed.connect(self._send)
        lay.addWidget(self.line)
        self.setFixedWidth(460)

    def _send(self) -> None:
        self.said.emit(self.line.text())
        self.accept()

    def open_centered(self) -> None:
        screen = QApplication.primaryScreen()
        if screen:
            g = screen.availableGeometry()
            self.adjustSize()
            self.move(g.center().x() - self.width() // 2, int(g.top() + g.height() * 0.62))
        self.show()
        self.raise_()
        self.activateWindow()
        self.line.setFocus()
