"""The Home ribbon tab. Every control here performs a real, undoable operation."""
from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QComboBox, QFontComboBox, QMenu

from ..commands import NUMBER_FORMATS
from ..icons import icon
from .ribbon import ColorMenu, RibbonBar, color_bar_icon, large_button, menu_button, small_button

if TYPE_CHECKING:
    from ..commands import SheetCommands
    from ..main_window import MainWindow

FONT_SIZES = ["8", "9", "10", "11", "12", "14", "16", "18", "20", "22", "24", "26", "28", "36", "48", "72"]


class HomeTab:
    def __init__(self, ribbon: RibbonBar, win: "MainWindow", cmds: "SheetCommands"):
        self.win, self.cmds = win, cmds
        page = ribbon.add_page("Home")
        c = cmds

        # Clipboard
        g = page.add_group("Clipboard")
        paste_menu = QMenu(win)
        paste_menu.addAction(win.act_paste)
        paste_menu.addAction(c.paste_values)
        paste_menu.addAction(c.paste_formulas)
        paste_menu.addAction(c.paste_formats)
        win.act_paste.setData("split")
        g.add_large(large_button(win.act_paste, "Paste", paste_menu))
        g.add_small(small_button(win.act_cut, True))
        g.add_small(small_button(win.act_copy, True))
        g.add_small(small_button(c.format_painter, True))
        g.end_column()

        # Font
        g = page.add_group("Font")
        self.font_box = QFontComboBox()
        self.font_box.setFixedWidth(150)
        self.font_box.setToolTip("Font")
        self.font_box.setEditable(True)
        self.font_box.textActivated.connect(c.set_font_family)
        self.size_box = QComboBox()
        self.size_box.setEditable(True)
        self.size_box.addItems(FONT_SIZES)
        self.size_box.setFixedWidth(56)
        self.size_box.setToolTip("Font Size")
        self.size_box.textActivated.connect(c.set_font_size)
        self.size_box.lineEdit().returnPressed.connect(lambda: c.set_font_size(self.size_box.currentText()))
        g.add_row([self.font_box, self.size_box, small_button(c.grow_font)], rows=2)

        border_menu = QMenu(win)
        for text, kind, ic in (("Bottom Border", "bottom", "grid-2x2"), ("Top Border", "top", "grid-2x2"),
                               ("Left Border", "left", "grid-2x2"), ("Right Border", "right", "grid-2x2"),
                               (None, None, None),
                               ("No Border", "none", "square-dashed"), ("All Borders", "all", "grid-3x3"),
                               ("Outside Borders", "outside", "square"),
                               ("Thick Outside Borders", "thick_outside", "square")):
            if text is None:
                border_menu.addSeparator()
                continue
            border_menu.addAction(icon(ic), text, lambda k=kind: c.border(k))
        self.fill_menu = ColorMenu("No Fill", win)
        self.fill_menu.colorChosen.connect(self._fill_chosen)
        self.font_color_menu = ColorMenu("Automatic", win)
        self.font_color_menu.colorChosen.connect(self._font_color_chosen)
        self.fill_btn = small_button(c.fill_color, menu=self.fill_menu, split=True)
        self.font_color_btn = small_button(c.font_color, menu=self.font_color_menu, split=True)
        g.add_row([small_button(c.bold), small_button(c.italic), small_button(c.underline), small_button(c.strike),
                   small_button(c.borders, menu=border_menu, split=True), self.fill_btn, self.font_color_btn], rows=2)
        g.end_column()
        self._refresh_color_icons()

        # Alignment
        g = page.add_group("Alignment")
        g.add_row([small_button(c.align_top), small_button(c.align_middle), small_button(c.align_bottom),
                   small_button(c.wrap, True)], rows=2)
        g.add_row([small_button(c.align_left), small_button(c.align_center), small_button(c.align_right),
                   small_button(c.indent_less), small_button(c.indent_more)], rows=2)
        g.end_column()

        # Number
        g = page.add_group("Number")
        self.numfmt_box = QComboBox()
        self.numfmt_box.setFixedWidth(150)
        self.numfmt_box.setToolTip("Number Format")
        for label, code in NUMBER_FORMATS:
            self.numfmt_box.addItem(label, code)
        self.numfmt_box.activated.connect(lambda i: c.set_number_format(self.numfmt_box.itemData(i)))
        self.numfmt_box.addItem("More Number Formats…", "__more__")
        self.numfmt_box.activated.disconnect()
        self.numfmt_box.activated.connect(self._numfmt_activated)
        g.add_row([self.numfmt_box], rows=2)
        g.add_row([small_button(c.currency), small_button(c.percent), small_button(c.comma),
                   small_button(c.dec_more), small_button(c.dec_less)], rows=2)
        g.end_column()

        # Cells
        g = page.add_group("Cells")
        ins = QMenu(win)
        ins.addAction(c.insert_rows)
        ins.addAction(c.insert_cols)
        ins.addAction(win.act_new_sheet)
        dele = QMenu(win)
        dele.addAction(c.delete_rows)
        dele.addAction(c.delete_cols)
        dele.addAction(icon("trash-2"), "Delete Sheet", lambda: win.delete_sheet(win.sheet_index))
        fmt = QMenu(win)
        fmt.addSection("Cell Size")
        for a in (c.row_height, c.autofit_rows, c.col_width, c.autofit_cols):
            fmt.addAction(a)
        fmt.addSection("Visibility")
        for a in (c.hide_rows, c.unhide_rows, c.hide_cols, c.unhide_cols):
            fmt.addAction(a)
        fmt.addSection("Organize Sheets")
        fmt.addAction("Rename Sheet", lambda: win.rename_sheet(win.sheet_index))
        fmt.addAction("Tab Color…", lambda: win.tab_color(win.sheet_index))
        fmt.addSeparator()
        fmt.addAction(win.feat.format_cells)
        g.add_large(menu_button("Insert", "square-plus", ins, large=True))
        g.add_large(menu_button("Delete", "trash-2", dele, large=True))
        g.add_large(menu_button("Format", "table", fmt, large=True))

        # Editing
        g = page.add_group("Editing")
        sum_menu = QMenu(win)
        for name in ("SUM", "AVERAGE", "COUNT", "MAX", "MIN"):
            label = {"SUM": "Sum", "AVERAGE": "Average", "COUNT": "Count Numbers", "MAX": "Max", "MIN": "Min"}[name]
            sum_menu.addAction(label, lambda n=name: c.autosum_fn(n))
        c.autosum.setData("split")
        g.add_small(small_button(c.autosum, True, menu=sum_menu, split=True))
        fill_menu = QMenu(win)
        fill_menu.addAction(c.fill_down)
        fill_menu.addAction(c.fill_right)
        fill_menu.addAction(icon("arrow-down-to-line"), "Up", lambda: c.fill("up"))
        fill_menu.addAction(icon("arrow-right-to-line"), "Left", lambda: c.fill("left"))
        g.add_small(menu_button("Fill", "arrow-down-to-line", fill_menu))
        clear_menu = QMenu(win)
        for a in (c.clear_all, c.clear_formats, c.clear_contents, c.clear_notes):
            clear_menu.addAction(a)
        g.add_small(menu_button("Clear", "eraser", clear_menu))
        g.end_column()
        sort_menu = QMenu(win)
        sort_menu.addAction(c.sort_az)
        sort_menu.addAction(c.sort_za)
        sort_menu.addAction(win.feat.custom_sort)
        sort_menu.addSeparator()
        sort_menu.addAction(win.feat.filter)
        sort_menu.addAction(win.feat.clear_filter)
        sort_menu.addAction(win.feat.reapply)
        self.sort_menu = sort_menu
        g.add_large(menu_button("Sort & Filter", "arrow-down-a-z", sort_menu, large=True))
        find_menu = QMenu(win)
        for a in (win.feat.find, win.feat.replace, win.feat.goto):
            find_menu.addAction(a)
        g.add_large(menu_button("Find & Select", "search", find_menu, large=True))

    def _numfmt_activated(self, i: int) -> None:
        code = self.numfmt_box.itemData(i)
        if code == "__more__":
            self.win.feat.format_cells.trigger()
            self.sync()
        elif code:
            self.cmds.set_number_format(code)

    # ------------------------------------------------------------------ colour buttons
    def _fill_chosen(self, color) -> None:
        self.cmds.set_fill(color)
        self._refresh_color_icons()

    def _font_color_chosen(self, color) -> None:
        self.cmds.set_font_color(color)
        self._refresh_color_icons()

    def _refresh_color_icons(self) -> None:
        self.cmds.fill_color.setIcon(color_bar_icon(icon("paint-bucket"), self.cmds.last_fill))
        self.cmds.font_color.setIcon(color_bar_icon(icon("baseline"), self.cmds.last_font_color))

    def retint(self) -> None:
        self._refresh_color_icons()

    # ------------------------------------------------------------------ state sync
    def sync(self) -> None:
        sheet = self.win.current_sheet
        cell = sheet.get(*self.win.grid.sel.active)
        st = cell.style if cell else None
        family = (st.font_family if st and st.font_family else self.win.doc.wb.default_font_family)
        size = (st.font_size if st and st.font_size else self.win.doc.wb.default_font_size)
        for box, text in ((self.font_box, family), (self.size_box, f"{size:g}")):
            if not box.hasFocus():
                box.blockSignals(True)
                if box is self.font_box:
                    box.setCurrentFont(QFont(text))
                    box.setEditText(text)
                else:
                    box.setEditText(text)
                box.blockSignals(False)
        code = st.number_format if st else "General"
        idx = self.numfmt_box.findData(code)
        self.numfmt_box.blockSignals(True)
        if idx >= 0:
            self.numfmt_box.setCurrentIndex(idx)
        else:
            ci = self.numfmt_box.findText("Custom", Qt.MatchExactly)
            if ci < 0:
                ci = self.numfmt_box.count() - 1          # before "More Number Formats…"
                self.numfmt_box.insertItem(ci, "Custom", code)
            self.numfmt_box.setItemData(ci, code)
            self.numfmt_box.setItemData(ci, f"Custom format: {code}", Qt.ToolTipRole)
            self.numfmt_box.setCurrentIndex(ci)
        self.numfmt_box.blockSignals(False)
