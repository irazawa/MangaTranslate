"""One catalogue of workspace actions shared by both layouts and the pin editor."""
from PyQt5.QtCore import QEvent, QObject, QSize, Qt, QTimer
from PyQt5.QtWidgets import (
    QAction, QAbstractButton, QComboBox, QDialog, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMenu, QPushButton, QScrollArea, QToolBar,
    QToolButton, QVBoxLayout, QWidget,
)

from src.core import config
from src.ui import theme
from src.ui.icons import app_icon
from src.ui.texts import PinText as T
from src.ui.workspace_pages import ModernPages
from src.ui.workspace_ocr import ModernOcr


class PinEditor(QDialog):
    """Edit a draft list. Checked rows are shown first and retain their order."""
    def __init__(self, controller):
        super().__init__(controller.window)
        self.setWindowTitle(T.MANAGE)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.resize(450, 540)
        self.controller = controller
        layout = QVBoxLayout(self)
        hint = QLabel(T.HELP)
        hint.setWordWrap(True)
        layout.addWidget(hint)
        self.search = QLineEdit()
        self.search.setPlaceholderText(T.SEARCH)
        self.search.setClearButtonEnabled(True)
        layout.addWidget(self.search)
        self.tools = QListWidget()
        layout.addWidget(self.tools)
        self.empty = QLabel(T.EMPTY)
        self.empty.hide()
        layout.addWidget(self.empty)
        for key in dict.fromkeys([*controller.pins, *controller.actions]):
            action = controller.actions[key]
            row = QListWidgetItem(action.icon(), f"{controller.groups[key]}   ·   {action.text()}")
            row.setData(Qt.UserRole, key)
            row.setCheckState(Qt.Checked if key in controller.pins else Qt.Unchecked)
            self.tools.addItem(row)
        self.tools.itemChanged.connect(self._reorder)
        self.search.textChanged.connect(self._filter)
        commands = QHBoxLayout()
        layout.addLayout(commands)
        self.up = QPushButton(T.UP)
        self.down = QPushButton(T.DOWN)
        clear = QPushButton(T.CLEAR)
        for button in (self.up, self.down, clear):
            commands.addWidget(button)
            button.setAutoDefault(False)
        self.up.clicked.connect(lambda: self._move(-1))
        self.down.clicked.connect(lambda: self._move(1))
        clear.clicked.connect(self._clear)
        self.tools.currentRowChanged.connect(self._sync)
        self._sync()
        footer = QHBoxLayout()
        footer.addStretch()
        layout.addLayout(footer)
        cancel = QPushButton(T.CANCEL)
        apply = QPushButton(T.APPLY)
        apply.setDefault(True)
        cancel.clicked.connect(self.reject)
        apply.clicked.connect(self.accept)
        footer.addWidget(cancel)
        footer.addWidget(apply)

    def selected_keys(self):
        return [row.data(Qt.UserRole) for row in self._rows() if row.checkState() == Qt.Checked]

    def _rows(self):
        return [self.tools.item(i) for i in range(self.tools.count())]

    def _sync(self):
        i = self.tools.currentRow()
        count = len(self.selected_keys())
        can_move = not self.search.text() and 0 <= i < count
        self.up.setEnabled(can_move and i > 0)
        self.down.setEnabled(can_move and i < count - 1)

    def _move(self, offset):
        i = self.tools.currentRow()
        self.tools.insertItem(i + offset, self.tools.takeItem(i))
        self.tools.setCurrentRow(i + offset)
        self._sync()

    def _reorder(self, row):
        checked = row.checkState() == Qt.Checked
        position = len(self.selected_keys()) - int(checked)
        item = self.tools.takeItem(self.tools.row(row))
        self.tools.insertItem(position, item)
        self.tools.setCurrentItem(item)
        self._filter(self.search.text())

    def _filter(self, text):
        for row in self._rows():
            row.setHidden(text.strip().casefold() not in row.text().casefold())
        self.empty.setVisible(all(row.isHidden() for row in self._rows()))
        self._sync()

    def _clear(self):
        for row in self._rows():
            if row.checkState() == Qt.Checked:
                row.setCheckState(Qt.Unchecked)

    def accept(self):
        self.controller.save_pins(self.selected_keys())
        super().accept()


class WorkspaceController(QObject):
    DEFAULTS = ('mode:hand', 'mode:ocr-rect', 'mode:text', 'mode:brush',
                'panel:rocket', 'chapter_qc_button')
    MODE_IDS = ('bubble-rect', 'bubble-oval', 'ocr-rect', 'ocr-oval', 'text',
                'text-pen', 'pen', 'hand', 'translate', 'brush', 'brush-ocr')

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.pages = ModernPages(window)
        self.ocr = ModernOcr(window)
        self.actions, self.groups, self.icons, self.targets = {}, {}, {}, {}
        self.editor = None
        self.bar = QToolBar(T.TITLE, window)
        self.bar.setObjectName('PinnedTools')
        self.bar.setMovable(False)
        self.bar.setFloatable(False)
        self.bar.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.bar.setIconSize(QSize(16, 16))
        self.bar.toggleViewAction().setVisible(False)
        window.addToolBar(self.bar)
        self.manage = QAction(T.MANAGE, self)
        self.manage.triggered.connect(self.edit)
        window.view_menu.addSeparator()
        window.view_menu.addAction(self.manage)
        self._register_tools()
        self.panel_pin = QToolButton()
        self.panel_pin.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.panel_pin.setCursor(Qt.PointingHandCursor)
        self.panel_pin.clicked.connect(lambda: self.toggle_pin(self._current_panel()))
        window.workspace_header.layout().addWidget(self.panel_pin)
        window.right_stack.currentChanged.connect(self._update_panel_pin)
        self._build_navigation()
        window.center_stack.currentChanged.connect(self._show_bar)
        self.set_layout(config.SETTINGS.get('appearance', {}).get('workspace_layout'))

    def _register(self, key, group, label, icon, callback):
        action = QAction(label, self)
        action.setIconText(T.SHORT.get(key, label))
        action.triggered.connect(lambda checked=False: callback())
        self.actions[key] = action
        self.groups[key] = group
        self.icons[key] = icon
        return action

    def _bind(self, target, key, group, label, icon, callback):
        action = self._register(key, group, label, icon, callback)
        action.setEnabled(target.isEnabled())
        if isinstance(target, QAction):
            target.changed.connect(lambda: action.setEnabled(target.isEnabled()))
            return
        self.targets[target] = key
        target.installEventFilter(self)
        if isinstance(target, QAbstractButton) and target.isCheckable():
            action.setCheckable(True)
            action.setChecked(target.isChecked())
            target.toggled.connect(lambda: action.setChecked(target.isChecked()))
        if target.toolTip():
            action.setToolTip(target.toolTip())

    def _register_tools(self):
        w = self.window
        for button in w._sidebar_buttons:
            icon = button.property('icon_name')
            self._bind(button, 'panel:' + icon, T.GROUPS[0], button.text(), icon,
                       lambda b=button: self._reveal(b.property('page')))
        for index, mode in enumerate(self.MODE_IDS):
            icon = ('paintbrush' if 'brush' in mode else 'type' if 'text' in mode
                    else 'focus' if mode == 'hand' else 'scan')
            action = self._register('mode:' + mode, T.GROUPS[1], w.selection_mode_combo.itemText(index),
                                    icon, lambda i=index: w.set_selection_mode_by_index(i))
            action.setCheckable(True)
            action.triggered.connect(self._sync_mode)
        w.selection_mode_combo.currentIndexChanged.connect(self._sync_mode)
        for group, entries in T.TOOLS.items():
            for key, label, icon in entries:
                target = getattr(w, key, None)
                if target is None:
                    continue
                if isinstance(target, QAction):
                    callback = target.trigger
                elif isinstance(target, QAbstractButton):
                    callback = target.click
                else:
                    callback = lambda t=target: self._focus_control(t)
                self._bind(target, key, group, label, icon, callback)
        # The OCR shortcut opens the Full panel, even when wrapped in a scroll area.
        self.targets[w.open_full_button] = 'panel:rocket'
        w.open_full_button.installEventFilter(self)
        self._sync_mode()
        for key, label in [('fit-page', T.FIT_PAGE), ('fit-width', T.FIT_WIDTH)]:
            self._register(key, T.GROUPS[-1], label, 'focus', lambda k=key: self.fit(k))

    def sync_checks(self):
        # Focus, compare and settings restore controls under QSignalBlocker.
        for button, key in self.targets.items():
            if isinstance(button, QAbstractButton) and button.isCheckable():
                self.actions[key].setChecked(button.isChecked())

    def _sync_mode(self):
        current = self.window.selection_mode_combo.currentIndex()
        for index, mode in enumerate(self.MODE_IDS):
            action = self.actions['mode:' + mode]
            action.setChecked(index == current)
            action.setEnabled(self.window.selection_mode_combo.isEnabled())
        for key in ('inpaint_confirm_button', 'inpaint_clear_button'):
            self.actions[key].setEnabled(getattr(self.window, key).isEnabled()
                                         and not self.window.brush_controls_widget.isHidden())
        self.actions['inpaint_confirm_button'].setText(self.window.inpaint_confirm_button.text())

    def _reveal(self, index):
        w = self.window
        if w.right_panel_scroll.isHidden():
            w.toggle_right_panel()
        w._on_sidebar_nav(index)
        for button in w._sidebar_buttons:
            self.actions[self.targets[button]].setChecked(button.isChecked())

    def _focus_control(self, widget):
        stack = self.window.right_stack
        for i in range(stack.count()):
            page = stack.widget(i)
            if page.isAncestorOf(widget):
                self._reveal(i)
                if isinstance(page, QScrollArea):
                    page.ensureWidgetVisible(widget)
                widget.setFocus()
                if isinstance(widget, QComboBox):
                    widget.showPopup()
                return

    def eventFilter(self, obj, event):
        # Qt can deliver teardown events after Python clears the controller's attributes.
        if event.type() not in (QEvent.EnabledChange, QEvent.ContextMenu) or not hasattr(self, 'targets'):
            return False
        key = self.targets.get(obj)
        if key and event.type() == QEvent.EnabledChange:
            self.actions[key].setEnabled(obj.isEnabled())
            if key in ('selection_mode_combo', 'inpaint_confirm_button', 'inpaint_clear_button'):
                self._sync_mode()
        if key and event.type() == QEvent.ContextMenu:
            self._pin_menu(key, event.globalPos())
            return True
        return False

    def _pin_menu(self, key, pos):
        menu = QMenu(self.window)
        item = menu.addAction(T.UNPIN if key in self.pins else T.PIN)
        menu.addAction(self.manage)
        if menu.exec_(pos) is item:
            self.toggle_pin(key)
        menu.deleteLater()

    def _current_panel(self):
        button = self.window._stack_page_map.get(self.window.right_stack.currentIndex())
        return self.targets.get(button)

    def _update_panel_pin(self):
        key = self._current_panel()
        self.panel_pin.setVisible(self.modern and bool(key))
        pinned = key in self.pins
        self.panel_pin.setText(T.UNPIN_PANEL if pinned else T.PIN_PANEL)
        self.panel_pin.setIcon(app_icon('pin', theme.COLORS['accent' if pinned else 'text']))

    def toggle_pin(self, key):
        if self.editor is not None:
            # Keep pending edits intact when pinning while the editor is open.
            for item in self.editor._rows():
                if item.data(Qt.UserRole) == key:
                    item.setCheckState(Qt.Unchecked if item.checkState() else Qt.Checked)
                    self.edit()
                    return
        pins = list(self.pins)
        if key in pins:
            pins.remove(key)
        else:
            pins.append(key)
        self.save_pins(pins)

    def edit(self):
        if self.editor is None:
            self.editor = PinEditor(self)
            self.editor.finished.connect(self._editor_closed)
            self.editor.show()
        self.editor.raise_()
        self.editor.activateWindow()
        self.editor.search.setFocus()

    def _editor_closed(self):
        self.editor = None

    def save_pins(self, keys):
        config.SETTINGS['workspace_pins'] = list(dict.fromkeys(k for k in keys if k in self.actions))
        config.save_settings(config.SETTINGS)
        self._populate()

    def _populate(self):
        raw = config.SETTINGS.get('workspace_pins')
        if not isinstance(raw, list):
            raw = self.DEFAULTS if self.modern else ()
        self.pins = list(dict.fromkeys(k for k in raw if isinstance(k, str) and k in self.actions))
        self._update_panel_pin()
        self.bar.clear()
        self.bar.addAction(self.manage)
        self.bar.addSeparator()
        for key in self.pins:
            self.bar.addAction(self.actions[key])
            self._context(self.bar.widgetForAction(self.actions[key]), key)
        if not self.pins:
            hint = QLabel(T.HINT)
            hint.setObjectName('PinHint')
            self.bar.addWidget(hint)
        self._show_bar()

    def _context(self, button, key):
        button.setContextMenuPolicy(Qt.CustomContextMenu)
        button.customContextMenuRequested.connect(
            lambda pos: self._pin_menu(key, button.mapToGlobal(pos)))

    def _show_bar(self):
        self.bar.setVisible(self.window.center_stack.currentWidget() is self.window.image_scroll
                            and (self.modern or bool(self.pins)))

    def _build_navigation(self):
        w = self.window
        nav = QWidget()
        nav.setObjectName('CompactNav')
        layout = QHBoxLayout(nav)
        layout.setContentsMargins(6, 4, 6, 4)
        layout.setSpacing(3)

        def button(key):
            btn = QToolButton()
            btn.setDefaultAction(self.actions[key])
            btn.setIconSize(QSize(16, 16))
            btn.setCursor(Qt.PointingHandCursor)
            self._context(btn, key)
            layout.addWidget(btn)
            return btn

        button('toggle_left_btn')
        layout.addStretch()
        button('prev_button')
        self.page = QLabel()
        layout.addWidget(self.page)
        button('next_button')
        layout.addStretch()
        button('zoom_out_button')
        self.zoom = QToolButton()
        self.zoom.setToolTip(T.ZOOM)
        self.zoom.setPopupMode(QToolButton.InstantPopup)
        menu = QMenu(self.zoom)
        menu.addAction(self.actions['fit-page'])
        menu.addAction(self.actions['fit-width'])
        self.zoom.setMenu(menu)
        layout.addWidget(self.zoom)
        button('zoom_in_button')
        layout.addStretch()
        button('focus_mode_btn')
        button('compare_mode_btn')
        layout.addStretch()
        button('toggle_right_btn')
        w.nav_zoom_widget.addWidget(nav)
        w.file_list_widget.currentRowChanged.connect(self._update_page)
        # Batch inserts and let the timer die with the list before model teardown.
        self.page_timer = QTimer(w.file_list_widget)
        self.page_timer.setSingleShot(True)
        self.page_timer.timeout.connect(self._update_page)
        model = w.file_list_widget.model()
        for signal in (model.rowsInserted, model.rowsRemoved, model.modelReset):
            signal.connect(self._queue_page)
        self._update_page()
        self.update_zoom()

    def _queue_page(self):
        self.page_timer.start(0)

    def _update_page(self):
        pages = self.window.file_list_widget
        self.page.setText(f'{pages.currentRow()+1} / {pages.count()}')

    def update_zoom(self):
        self.zoom.setText(f'{self.window.zoom_factor:.0%}')

    def fit(self, key):
        w = self.window
        pixmap = w.typeset_pixmap
        if pixmap is None or pixmap.isNull():
            return
        viewport = w.image_scroll.viewport()
        if viewport.width() < 1 or viewport.height() < 1:
            return
        scale = viewport.width() / pixmap.width()
        if key == 'fit-page':
            scale = min(scale, viewport.height() / pixmap.height())
        w.zoom_factor = min(8., max(0.001, scale))
        w.update_display()

    def set_layout(self, value):
        self.modern = value != 'classic'
        self.sync_checks()
        self.pages.set_active(self.modern)
        self.ocr.set_active(self.modern)
        self.window.nav_zoom_widget.setCurrentIndex(int(self.modern))
        colors = theme.COLORS
        self.manage.setIcon(app_icon('pin', colors['accent']))
        self.zoom.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.zoom.setIcon(app_icon('chevron-down', colors['text'], 12))
        self.zoom.setIconSize(QSize(12, 12))
        self.panel_pin.setStyleSheet("""
            QToolButton { color: %(text)s; background: %(card)s; font-size: 9pt;
                border: 1px solid %(border)s; padding: 4px 7px; border-radius: 6px; }
            QToolButton:hover { border-color: %(accent)s; }
        """ % colors)
        for key, action in self.actions.items():
            action.setIcon(app_icon(self.icons[key], colors['text'], 16, colors['accent']))
        style = """
          QToolBar#PinnedTools, QWidget#CompactNav {
            border: none; background: %(panel)s; padding: 3px; spacing: 4px;
          }
          QToolBar#PinnedTools { border-bottom: 1px solid %(border)s; }
          #PinnedTools QToolButton, #CompactNav QToolButton {
            color: %(text)s; border: 1px solid transparent; background: transparent;
            border-radius: 6px; padding: 5px; font-size: 9pt;
          }
          #PinnedTools QToolButton:hover, #CompactNav QToolButton:hover {
            background: %(card)s; border-color: %(border)s;
          }
          #PinnedTools QToolButton:checked, #CompactNav QToolButton:checked {
            background: %(card_alt)s; color: %(accent)s; border-color: %(accent)s;
          }
          #PinnedTools QToolButton:disabled, QLabel#PinHint { color: %(muted)s; }
          #CompactNav QToolButton::menu-indicator { image: none; }
          #CompactNav QLabel { color: %(text)s; padding: 2px; }
        """ % colors
        self.window.nav_zoom_widget.widget(1).setStyleSheet(style)
        self.bar.setStyleSheet(style)
        self._populate()
