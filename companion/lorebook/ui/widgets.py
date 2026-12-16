"""PyQt6 overlays: narrative parchment, quest log panel, bio editor and NPC prompt."""
from __future__ import annotations

from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (QApplication, QDialog, QDialogButtonBox, QLabel, QLineEdit, QPlainTextEdit,
                             QTextBrowser, QVBoxLayout, QWidget)

from . import theme

OVERLAY_FLAGS = (Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool)


class Parchment(QWidget):
    """Frameless, always-on-top, translucent window that paints a parchment card."""

    def __init__(self, click_through: bool):
        super().__init__(None)
        self._click_through = click_through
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


def place_window(w: QWidget, anchor: str, margin: int = 24) -> None:
    screen = QApplication.primaryScreen()
    geo = screen.availableGeometry() if screen else None
    if geo is None:
        return
    x = geo.left() + margin if "left" in anchor else geo.right() - w.width() - margin
    y = geo.top() + margin if "top" in anchor else geo.bottom() - w.height() - margin
    w.move(x, y)


class NarrativeOverlay(Parchment):
    """Streams the narrator's text. Click-through until locked; locked = stays up and scrolls."""

    dismissed = pyqtSignal()

    def __init__(self, width: int = 560, anchor: str = "bottomright", font_size: int = 15,
                 linger_seconds: float = 25.0):
        super().__init__(click_through=True)
        self.anchor = anchor
        self.linger_ms = int(linger_seconds * 1000)
        self.locked = False
        self.streaming = False
        self._text = ""
        self._sources: list[str] | None = None
        self._note = ""
        self.setFixedWidth(width)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 16, 22, 14)
        lay.setSpacing(6)
        self.title = QLabel("")
        tf = QFont(theme.TITLE_FONT, font_size + 3)
        tf.setBold(True)
        self.title.setFont(tf)
        self.title.setStyleSheet(f"color: {theme.INK};")
        self.body = QTextBrowser()
        self.body.setStyleSheet(theme.body_css(font_size))
        self.body.setOpenExternalLinks(False)
        self.body.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.footer = QLabel("")
        self.footer.setStyleSheet(f"color: {theme.INK_SOFT}; font-size: {max(font_size - 4, 10)}px;")
        self.footer.setWordWrap(True)
        lay.addWidget(self.title)
        lay.addWidget(self.body, 1)
        lay.addWidget(self.footer)
        self._max_h = int(width * 0.62)
        self._min_h = 150
        self.setFixedHeight(self._min_h)
        self._fade = QPropertyAnimation(self, b"windowOpacity", self)
        self._fade.setEasingCurve(QEasingCurve.Type.InOutQuad)
        self._fade.finished.connect(self._fade_done)
        self._linger = QTimer(self, singleShot=True)
        self._linger.timeout.connect(self.dismiss)

    # ---- content -----------------------------------------------------------------------------
    @property
    def text(self) -> str:
        return self._text

    @property
    def showing(self) -> bool:
        """Visible and not fading out."""
        fading_out = (self._fade.state() == QPropertyAnimation.State.Running and self._fade.endValue() == 0.0)
        return self.isVisible() and not fading_out

    def begin(self, title: str, placeholder: str = "…") -> None:
        self._linger.stop()
        self._fade.stop()
        self.streaming = True
        self._text = ""
        self.title.setText(title)
        self.body.setPlainText(placeholder)
        self.setFixedHeight(self._min_h)
        self._sources, self._note = None, ""
        self.footer.setText(self._hint())
        place_window(self, self.anchor)
        self.setWindowOpacity(0.0)
        self.show()
        self.raise_()
        self._animate(1.0, 250)

    def _fit(self) -> None:
        """Grow with the text up to the maximum height; scroll beyond that."""
        doc = self.body.document()
        doc.setTextWidth(self.body.viewport().width() or self.width() - 50)
        chrome = self.height() - self.body.height()
        want = int(doc.size().height()) + chrome + 8
        h = max(self._min_h, min(self._max_h, want))
        if h != self.height():
            self.setFixedHeight(h)
            place_window(self, self.anchor)

    def append(self, token: str) -> None:
        self._text += token
        self.body.setPlainText(self._text)
        self._fit()
        bar = self.body.verticalScrollBar()
        if not self.locked or bar.value() >= bar.maximum() - 4:
            bar.setValue(bar.maximum())

    def finish(self, sources: list[str] | None = None, text: str | None = None, note: str = "") -> None:
        """End the stream. `text` replaces what was streamed (e.g. trimmed to whole sentences);
        `note` goes in the footer before the sources."""
        self.streaming = False
        if text is not None and text != self._text:
            self._text = text
            self.body.setPlainText(text)
            self._fit()
        self._sources, self._note = sources, note
        self.footer.setText(self._footer(sources, note))
        if not self.locked and self.linger_ms > 0:
            self._linger.start(self.linger_ms)

    def show_message(self, title: str, message: str, sources: list[str] | None = None, note: str = "") -> None:
        self.begin(title, message)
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
        if self._hint():
            parts.append(self._hint())
        return "   ".join(parts)

    def _hint(self) -> str:
        return "Locked: scroll to read, lock key again to release." if self.locked else ""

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
