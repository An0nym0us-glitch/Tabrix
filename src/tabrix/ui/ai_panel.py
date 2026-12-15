"""The TABRIX AI side panel.

Talks to :class:`tabrix.ai.assistant.AssistantService`, which runs a locally
installed model. When no usable model/runtime exists, the panel says so and
sends nothing: replies are never simulated.
"""
from __future__ import annotations

import logging
import re
import time
from typing import TYPE_CHECKING, Callable, Optional

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QMenu, QMessageBox, QPlainTextEdit,
                               QPushButton, QScrollArea, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from tabrix import APP_NAME
from tabrix.ai.actions import ActionError, apply_actions, extract_actions, strip_action_blocks
from tabrix.ai.assistant import AssistantService, AssistantState, AssistantUnavailable, Task
from tabrix.ai.context import build_context
from tabrix.ai.runtime.base import CancelToken
from tabrix.engine.address import cell_name
from tabrix.engine.document import FormulaSyntaxError

from .icons import set_button_icon
from .workers import start_worker

if TYPE_CHECKING:
    from .main_window import MainWindow

log = logging.getLogger(__name__)

TASKS = [
    (Task.CHAT, "Ask a question", "Ask anything about this sheet or about spreadsheets…"),
    (Task.GENERATE_FORMULA, "Write a formula", "Describe what the formula should calculate…"),
    (Task.EXPLAIN_FORMULA, "Explain a formula", "Paste a formula, or leave empty to explain the active cell…"),
    (Task.DEBUG_FORMULA, "Fix a formula", "Describe the problem, or leave empty to check the active cell…"),
    (Task.PERFORM_ACTION, "Do it for me", "Describe the change to make (e.g. 'total each column in row 10')…"),
]
FORMULA_LINE = re.compile(r"^\s*`*(=[^`\n]+?)`*\s*$", re.MULTILINE)


class GenerationWorker(QObject):
    token = Signal(str)
    finished = Signal(object)
    failed = Signal(object)

    def __init__(self, service: AssistantService, task: Task, text: str, context: Optional[str],
                 cancel: CancelToken):
        super().__init__()
        self.service, self.task, self.text, self.context, self.cancel = service, task, text, context, cancel

    @Slot()
    def run(self) -> None:
        try:
            result = self.service.send(self.task, self.text, self.context, self.token.emit, self.cancel)
        except BaseException as exc:
            self.failed.emit(exc)
            return
        self.finished.emit(result)


class Bubble(QFrame):
    def __init__(self, role: str, text: str = ""):
        super().__init__()
        self.role = role
        self.setObjectName({"user": "BubbleUser", "assistant": "BubbleAssistant"}.get(role, "BubbleError"))
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(10, 8, 10, 8)
        self.lay.setSpacing(6)
        self.label = QLabel(text)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
        self.lay.addWidget(self.label)
        self.text = text

    def set_text(self, text: str) -> None:
        self.text = text
        self.label.setText(text)

    def append(self, text: str) -> None:
        self.set_text(self.text + text)


class AIPanel(QFrame):
    closeRequested = Signal()
    settingsRequested = Signal()
    statusChanged = Signal(str, str)   # short text, tooltip

    def __init__(self, win: "MainWindow", service: AssistantService):
        super().__init__(win)
        self.win, self.service = win, service
        self.setObjectName("AIPanel")
        self.setMinimumWidth(300)
        self.past_sessions: list[tuple[str, list]] = []
        self._cancel: Optional[CancelToken] = None
        self._current: Optional[Bubble] = None
        self._busy = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        header = QFrame()
        header.setObjectName("AIHeader")
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 8, 6, 8)
        icon_lbl = QToolButton()
        icon_lbl.setAutoRaise(True)
        set_button_icon(icon_lbl, "sparkles")
        icon_lbl.setEnabled(True)
        hl.addWidget(icon_lbl)
        title = QLabel("TABRIX AI")
        title.setStyleSheet("font-weight: 700; font-size: 11pt;")
        hl.addWidget(title)
        hl.addStretch(1)
        self.history_btn = QToolButton()
        self.history_btn.setAutoRaise(True)
        set_button_icon(self.history_btn, "history")
        self.history_btn.setToolTip("Conversation history (this session)")
        self.history_btn.setPopupMode(QToolButton.InstantPopup)
        self.history_menu = QMenu(self)
        self.history_menu.aboutToShow.connect(self._fill_history_menu)
        self.history_btn.setMenu(self.history_menu)
        hl.addWidget(self.history_btn)
        clear = QToolButton()
        clear.setAutoRaise(True)
        set_button_icon(clear, "trash-2")
        clear.setToolTip("Clear conversation")
        clear.clicked.connect(self.clear_conversation)
        self.clear_btn = clear
        hl.addWidget(clear)
        close = QToolButton()
        close.setAutoRaise(True)
        set_button_icon(close, "x")
        close.setToolTip("Close TABRIX AI")
        close.clicked.connect(self.closeRequested.emit)
        hl.addWidget(close)
        lay.addWidget(header)

        model_row = QHBoxLayout()
        model_row.setContentsMargins(12, 8, 12, 4)
        self.model_label = QLabel()
        self.model_label.setWordWrap(True)
        model_row.addWidget(self.model_label, 1)
        manage = QPushButton("Models…")
        manage.setToolTip("Settings → AI Models")
        manage.clicked.connect(self.settingsRequested.emit)
        model_row.addWidget(manage)
        lay.addLayout(model_row)

        self.state_box = QFrame()
        self.state_box.setObjectName("WarningBanner")
        sb = QVBoxLayout(self.state_box)
        sb.setContentsMargins(10, 8, 10, 8)
        self.state_label = QLabel()
        self.state_label.setWordWrap(True)
        sb.addWidget(self.state_label)
        self.state_btn = QPushButton("Open AI Model Settings")
        self.state_btn.clicked.connect(self.settingsRequested.emit)
        sb.addWidget(self.state_btn, 0, Qt.AlignLeft)
        wrap = QVBoxLayout()
        wrap.setContentsMargins(12, 4, 12, 4)
        wrap.addWidget(self.state_box)
        lay.addLayout(wrap)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("ChatView")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.chat = QWidget()
        self.chat.setObjectName("ChatView")
        self.chat_lay = QVBoxLayout(self.chat)
        self.chat_lay.setContentsMargins(12, 12, 12, 12)
        self.chat_lay.setSpacing(10)
        self.empty_hint = QLabel("Ask TABRIX AI to write or explain formulas, answer questions about your data, or "
                                 "make changes to the sheet. Everything runs on this computer.")
        self.empty_hint.setObjectName("Muted")
        self.empty_hint.setWordWrap(True)
        self.empty_hint.setAlignment(Qt.AlignCenter)
        self.chat_lay.addWidget(self.empty_hint)
        self.chat_lay.addStretch(1)
        self.scroll.setWidget(self.chat)
        lay.addWidget(self.scroll, 1)

        bottom = QFrame()
        bl = QVBoxLayout(bottom)
        bl.setContentsMargins(12, 8, 12, 12)
        bl.setSpacing(6)
        row = QHBoxLayout()
        self.task_box = QComboBox()
        for task, label, _ in TASKS:
            self.task_box.addItem(label, task)
        self.task_box.currentIndexChanged.connect(self._task_changed)
        row.addWidget(self.task_box, 1)
        self.context_cb = QCheckBox("Use sheet data")
        self.context_cb.setToolTip("Include the active sheet's contents (up to a size limit) in the request. "
                                   "The data stays on this computer.")
        self.context_cb.setChecked(bool(win.config.get("ai.include_sheet_context", True)))
        self.context_cb.toggled.connect(lambda v: (win.config.set("ai.include_sheet_context", bool(v)),
                                                   win.config.save()))
        row.addWidget(self.context_cb)
        bl.addLayout(row)
        self.input = ChatInput(self.send)
        self.input.setFixedHeight(76)
        bl.addWidget(self.input)
        srow = QHBoxLayout()
        self.hint = QLabel("Enter to send · Shift+Enter for a new line")
        self.hint.setObjectName("Muted")
        srow.addWidget(self.hint, 1)
        self.send_btn = QPushButton("Send")
        self.send_btn.setProperty("primary", True)
        self.send_btn.clicked.connect(self._send_or_stop)
        srow.addWidget(self.send_btn)
        bl.addLayout(srow)
        lay.addWidget(bottom)
        self._task_changed(0)
        self.refresh_status()

    # ------------------------------------------------------------------ status
    def refresh_status(self) -> None:
        st = self.service.status()
        edition = self.win.config.get("ai.active_edition", "lite").title()
        model = st.model.display_name if st.model else "No model"
        self.model_label.setText(f"<b>{edition}</b> · {model}")
        can = st.can_send or st.state is AssistantState.READY
        self.state_box.setVisible(not can)
        self.state_label.setText(st.message)
        self.send_btn.setEnabled(self._busy or can)
        self.input.setPlaceholderText(self._placeholder() if can else "TABRIX AI is unavailable until a compatible "
                                                                      "model is installed.")
        short = {
            AssistantState.NO_MODEL: "AI: No model",
            AssistantState.INVALID_MODEL: "AI: Invalid model",
            AssistantState.RUNTIME_UNAVAILABLE: "AI: Unavailable",
            AssistantState.NOT_LOADED: f"AI: {edition}",
            AssistantState.LOADING: "AI: Loading…",
            AssistantState.READY: f"AI: {edition} ready",
            AssistantState.ERROR: "AI: Error",
        }[st.state]
        self.statusChanged.emit(short, st.message)

    def _placeholder(self) -> str:
        return TASKS[self.task_box.currentIndex()][2]

    def _task_changed(self, _i: int) -> None:
        if self.service.status().can_send:
            self.input.setPlaceholderText(self._placeholder())

    # ------------------------------------------------------------------ chat view
    def _add_bubble(self, role: str, text: str) -> Bubble:
        self.empty_hint.hide()
        b = Bubble(role, text)
        row = QHBoxLayout()
        if role == "user":
            row.addStretch(1)
            row.addWidget(b, 5)
        else:
            row.addWidget(b, 5)
            row.addStretch(0)
        holder = QWidget()
        holder.setLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        self.chat_lay.insertWidget(self.chat_lay.count() - 1, holder)
        QTimer.singleShot(0, self._scroll_bottom)
        return b

    def _scroll_bottom(self) -> None:
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    def clear_conversation(self) -> None:
        if self._busy:
            return
        if self.service.history:
            first = next((t.text for t in self.service.history if t.role == "user"), "Conversation")
            self.past_sessions.append((time.strftime("%H:%M ") + first[:40], list(self.service.history)))
        self.service.clear()
        self._reset_view()

    def _reset_view(self) -> None:
        while self.chat_lay.count() > 2:
            item = self.chat_lay.takeAt(1)
            if item.widget():
                item.widget().deleteLater()
        self.empty_hint.show()

    def _fill_history_menu(self) -> None:
        self.history_menu.clear()
        if not self.past_sessions:
            a = self.history_menu.addAction("No earlier conversations in this session")
            a.setEnabled(False)
            return
        for title, turns in reversed(self.past_sessions):
            self.history_menu.addAction(title, lambda t=turns: self._show_past(t))

    def _show_past(self, turns: list) -> None:
        if self._busy:
            return
        if self.service.history:
            self.clear_conversation()
        self._reset_view()
        self.service.history = list(turns)
        for t in turns:
            self._add_bubble(t.role, t.text if t.role != "assistant" else strip_action_blocks(t.text) or t.text)

    # ------------------------------------------------------------------ sending
    def _send_or_stop(self) -> None:
        if self._busy:
            if self._cancel:
                self._cancel.cancel()
            return
        self.send()

    def _context_text(self) -> Optional[str]:
        if not self.context_cb.isChecked():
            return None
        w = self.win
        ctx = build_context(w.doc.wb, w.current_sheet, list(w.grid.sel.ranges), w.grid.sel.active,
                            int(w.config.get("ai.max_context_cells", 400)))
        return ctx.to_prompt_text()

    def send(self) -> None:
        if self._busy:
            return
        task: Task = TASKS[self.task_box.currentIndex()][0]   # (Qt turns str-enums into plain str)
        text = self.input.toPlainText().strip()
        if not text and task in (Task.EXPLAIN_FORMULA, Task.DEBUG_FORMULA):
            cell = self.win.current_sheet.get(*self.win.grid.sel.active)
            if cell is not None and cell.formula:
                text = f"{cell_name(*self.win.grid.sel.active)}: {cell.formula}"
        if not text:
            return
        st = self.service.status()
        if not st.can_send:
            self._add_bubble("error", st.message)
            self.refresh_status()
            return
        self.input.clear()
        self._add_bubble("user", text)
        self._current = self._add_bubble("assistant", "")
        self._current.set_text("…")
        self._streamed = ""
        self._busy = True
        self._cancel = CancelToken()
        self.send_btn.setText("Stop")
        self.clear_btn.setEnabled(False)
        self._task = task
        worker = GenerationWorker(self.service, task, text, self._context_text(), self._cancel)
        self._relay = _GenRelay(self._on_token, self._on_done, self._on_fail, self)
        worker.token.connect(self._relay.token)
        worker.finished.connect(self._relay.done)
        worker.failed.connect(self._relay.fail)
        start_worker(self, worker)
        QTimer.singleShot(50, self.refresh_status)

    def _on_token(self, text: str) -> None:
        if self._current is None:
            return
        self._streamed += text
        self._current.set_text(self._streamed)
        self._scroll_bottom()

    def _finish(self) -> None:
        self._busy = False
        self._cancel = None
        self.send_btn.setText("Send")
        self.clear_btn.setEnabled(True)
        self.refresh_status()

    def _on_fail(self, exc: object) -> None:
        bubble, self._current = self._current, None
        if bubble is not None:
            bubble.setObjectName("BubbleError")
            bubble.style().unpolish(bubble)
            bubble.style().polish(bubble)
            bubble.set_text(str(exc) if isinstance(exc, (AssistantUnavailable, Exception)) else "Request failed.")
        self._finish()

    def _on_done(self, result) -> None:
        bubble, self._current = self._current, None
        self._finish()
        if bubble is None:
            return
        text = result.text
        shown = strip_action_blocks(text) if self._task is Task.PERFORM_ACTION else text
        if result.finish_reason == "cancelled":
            shown += "\n\n(stopped)"
        bubble.set_text(shown or "(empty reply)")
        self._add_reply_tools(bubble, text)

    def _add_reply_tools(self, bubble: Bubble, text: str) -> None:
        try:
            actions = extract_actions(text)
        except ActionError as exc:
            note = QLabel(f"The proposed changes could not be used: {exc}")
            note.setWordWrap(True)
            note.setObjectName("Muted")
            bubble.lay.addWidget(note)
            actions = []
        if actions:
            box = QLabel("Proposed changes:\n" + "\n".join(f"• {a.describe()}" for a in actions))
            box.setWordWrap(True)
            bubble.lay.addWidget(box)
            row = QHBoxLayout()
            apply_btn = QPushButton("Apply Changes")
            apply_btn.setProperty("primary", True)
            dismiss = QPushButton("Dismiss")
            row.addWidget(apply_btn)
            row.addWidget(dismiss)
            row.addStretch(1)
            bubble.lay.addLayout(row)

            def do_apply():
                try:
                    apply_actions(self.win.doc, self.win.current_sheet, actions)
                except (FormulaSyntaxError, ActionError, ValueError) as exc:
                    QMessageBox.warning(self, APP_NAME, f"The changes could not be applied: {exc}")
                    return
                self.win.grid.refresh()
                self.win._refresh_all()
                apply_btn.setEnabled(False)
                dismiss.setEnabled(False)
                apply_btn.setText("Applied (Ctrl+Z to undo)")
            apply_btn.clicked.connect(do_apply)
            dismiss.clicked.connect(lambda: (apply_btn.setEnabled(False), dismiss.setEnabled(False)))
            return
        formulas = FORMULA_LINE.findall(text)
        if formulas:
            f = formulas[0].strip()
            btn = QPushButton(f"Insert {f[:40]}{'…' if len(f) > 40 else ''} into the active cell")
            btn.clicked.connect(lambda: self._insert_formula(f))
            bubble.lay.addWidget(btn)

    def _insert_formula(self, formula: str) -> None:
        w = self.win
        r, c = w.grid.sel.active
        try:
            w.doc.set_input(w.current_sheet, r, c, formula)
        except FormulaSyntaxError as exc:
            QMessageBox.warning(self, APP_NAME, f"That formula can't be used: {exc}")
            return
        w.grid.refresh()
        w._on_selection()


class _GenRelay(QObject):
    def __init__(self, on_token: Callable, on_done: Callable, on_fail: Callable, parent: QObject):
        super().__init__(parent)
        self._t, self._d, self._f = on_token, on_done, on_fail

    @Slot(str)
    def token(self, text: str) -> None:
        self._t(text)

    @Slot(object)
    def done(self, r: object) -> None:
        self._d(r)

    @Slot(object)
    def fail(self, e: object) -> None:
        self._f(e)


class ChatInput(QPlainTextEdit):
    def __init__(self, on_send: Callable[[], None]):
        super().__init__()
        self.on_send = on_send

    def keyPressEvent(self, e: QKeyEvent) -> None:
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not (e.modifiers() & Qt.ShiftModifier):
            self.on_send()
            return
        super().keyPressEvent(e)
