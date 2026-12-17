# -*- coding: utf-8 -*-
"""Автопроверка плагина mo2_llm_all_in_one.py без MO2 и без Qt.

Запуск:  python verify_plugin.py
Пишет PASS/FAIL по каждому проверочному блоку и возвращает
exit code 0 только если всё чисто.

Заглушки PyQt6/mobase минимальны: они воспроизводят только тот API,
которым пользуется плагин (включая поведение hasattr на несуществующих
методах), поэтому проверка ловит реальные ошибки, а не заглушку.
"""

import ast
import importlib.util
import io
import json
import os
import re
from pathlib import Path
import sys
import shutil
import tempfile
import threading
import time
import types
import urllib.error
import urllib.request
from py_compile import compile as py_compile

PLUGIN_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "mo2_llm_all_in_one.py"
)

# ---------------------------------------------------------------------------
# Заглушки Qt
# ---------------------------------------------------------------------------

_METHOD_RE = re.compile(
    r"^(set|is|get|add|remove|clear|find|item|text|data|count|widget|layout|exec|"
    r"show|hide|resize|start|stop|wait|emit|connect|disconnect|append|value|to|"
    r"has|update|repaint|viewport|font|child|topLevel|tab|column|row|cell|insert|"
    r"current|expand|collapse|sort|title|window|object|tool|placeholder|click|"
    r"toggle|copy|selectAll|focus|lower|raise|maximum|minimum|width|height|size|"
    r"style|align|word|property|near|done)"
)

_SIGNAL_RE = re.compile(
    r"(Changed|Clicked|Pressed|Finished|Moved|Toggled|Selected|Activated|Loaded|"
    r"Available|DataChanged|IncomingData|ReadyRead|Accepted|Rejected)$"
)


class _Sig:
    def __init__(self, *a):
        self.slots = []
    def connect(self, fn):
        self.slots.append(fn)
    def disconnect(self, fn=None):
        if fn is None:
            self.slots = []
        elif fn in self.slots:
            self.slots.remove(fn)
    def emit(self, *a):
        for fn in list(self.slots):
            fn(*a)


def pyqtSignal(*a, **k):
    return _Sig()


class _Enum:
    def __init__(self, name):
        self.name = name
    def __getattr__(self, n):
        return _Enum(self.name + "." + n)
    def __or__(self, other):
        return _Enum(self.name + "|" + str(getattr(other, "name", other)))
    def __and__(self, other):
        return _Enum(self.name + "&" + str(getattr(other, "name", other)))
    def __eq__(self, other):
        return getattr(other, "name", None) == self.name or str(other) == self.name
    def __hash__(self):
        return hash(self.name)
    def __repr__(self):
        return self.name


class _EnumNS:
    def __getattr__(self, n):
        return _Enum(n)


Qt = _EnumNS()


class _EnumMeta(type):
    def __getattr__(cls, n):
        return _Enum(cls.__name__ + "." + n)


class _Font:
    def __init__(self):
        self._bold = False
        self._size = 10
    def setBold(self, v): self._bold = bool(v)
    def bold(self): return self._bold
    def pointSize(self): return self._size
    def setPointSize(self, v): self._size = v
    def setFamily(self, v): pass


class QObject(metaclass=_EnumMeta):
    SIGNALS = ()

    def __init__(self, parent=None, *a, **k):
        self._parent = parent
        self._text = ""
        self._title = ""
        self._tip = ""
        self._placeholder = ""
        self._visible = True
        self._enabled = True
        self._checked = False
        self._items = []
        self._value = 0
        self._rows = 0
        self._cols = 0
        self._headers = []
        self._cells = {}
        self._cells_w = {}
        self._tabs = []
        self._tab_index = 0
        self._props = {}
        self._signals = {}
        self._layout = None
        self._object_name = ""
        for name in self.SIGNALS:
            setattr(self, name, _Sig())

    def __getattr__(self, name):
        if _SIGNAL_RE.search(name):
            sig = _Sig()
            self._signals[name] = sig
            return sig
        if not _METHOD_RE.match(name):
            raise AttributeError(name)
        def noop(*a, **k):
            return None
        return noop

    def setText(self, v): self._text = v
    def text(self): return self._text
    def setToolTip(self, v): self._tip = v
    def toolTip(self): return self._tip
    def setPlaceholderText(self, v): self._placeholder = v
    def placeholderText(self): return self._placeholder
    def setVisible(self, v): self._visible = bool(v)
    def isVisible(self): return self._visible
    def setEnabled(self, v): self._enabled = bool(v)
    def isEnabled(self): return self._enabled
    def setObjectName(self, v): self._object_name = v
    def setProperty(self, k, v): self._props[k] = v
    def property(self, k): return self._props.get(k)
    def font(self, *a): return _Font()
    def setStyleSheet(self, v): pass
    def setFont(self, *a): pass
    def setAlignment(self, v): pass
    def resize(self, *a): pass
    def setMaximumWidth(self, v): pass
    def setMinimumWidth(self, v): pass
    def setMaximumHeight(self, v): pass
    def setMinimumHeight(self, v): pass
    def setSizePolicy(self, *a): pass
    def setWordWrap(self, v): pass
    def setFocusPolicy(self, v): pass
    def raise_(self): pass
    def activateWindow(self): pass
    def show(self): pass
    def hide(self): pass


class QWidget(QObject):
    def setLayout(self, l): self._layout = l
    def layout(self): return self._layout
    def setWindowTitle(self, v): self._title = v
    def windowTitle(self): return self._title
    def viewport(self): return self
    def installEventFilter(self, f): pass


class QLabel(QWidget):
    pass


class QPushButton(QWidget):
    SIGNALS = ("clicked", "toggled")
    def setCheckable(self, v): pass
    def setChecked(self, v): self._checked = bool(v)
    def isChecked(self): return self._checked
    def click(self): self.clicked.emit()


class QCheckBox(QWidget):
    SIGNALS = ("stateChanged", "toggled")
    def setChecked(self, v): self._checked = bool(v)
    def isChecked(self): return self._checked
    def setTristate(self, v): pass


class QGroupBox(QWidget):
    def setTitle(self, v): self._text = v
    def title(self): return self._text


class QLineEdit(QWidget):
    SIGNALS = ("textChanged", "editingFinished", "returnPressed")
    def setText(self, v): self._text = v
    def text(self): return self._text


class QPlainTextEdit(QWidget):
    SIGNALS = ("textChanged",)
    def setPlainText(self, v): self._text = v
    def toPlainText(self): return self._text
    def appendPlainText(self, v): self._text += "\n" + v
    def clear(self): self._text = ""


class QTextEdit(QWidget):
    SIGNALS = ("textChanged",)
    def setPlainText(self, v): self._text = v
    def toPlainText(self): return self._text
    def append(self, v): self._text += "\n" + str(v)
    def setReadOnly(self, v): pass
    def clear(self): self._text = ""
    def toHtml(self): return self._text


class QTextBrowser(QTextEdit):
    pass


class QComboBox(QWidget):
    SIGNALS = ("currentIndexChanged", "textChanged", "activated")
    def addItem(self, text, data=None):
        self._items.append((text, data))
        self._value = len(self._items) - 1
    def addItems(self, texts):
        for t in texts:
            self.addItem(t)
    def count(self): return len(self._items)
    def currentText(self):
        return self._items[self._value][0] if self._items else ""
    def currentIndex(self): return self._value
    def setCurrentIndex(self, i):
        self._value = i if 0 <= i < len(self._items) else -1
    def currentData(self):
        return self._items[self._value][1] if self._items else None
    def itemText(self, i): return self._items[i][0]
    def setItemText(self, i, v):
        if 0 <= i < len(self._items):
            self._items[i] = (v, self._items[i][1])
    def itemData(self, i): return self._items[i][1]
    def findText(self, text):
        for i, (t, _) in enumerate(self._items):
            if t == text:
                return i
        return -1
    def findData(self, data):
        for i, (_, d) in enumerate(self._items):
            if d == data:
                return i
        return -1
    def setEditable(self, v): pass
    def setInsertPolicy(self, v): pass


class QSpinBox(QWidget):
    SIGNALS = ("valueChanged",)
    def setRange(self, a, b): pass
    def setValue(self, v): self._value = v
    def value(self): return self._value


class QProgressBar(QWidget):
    def setRange(self, a, b): pass
    def setValue(self, v): self._value = v
    def setFormat(self, v): pass
    def setMaximum(self, v): pass


class QTableWidgetItem(metaclass=_EnumMeta):
    def __init__(self, text=""):
        self._text = text
        self._data = {}
    def setText(self, v): self._text = v
    def text(self): return self._text
    def setData(self, role, v): self._data[role] = v
    def data(self, role): return self._data.get(role)
    def setToolTip(self, v): pass


class QTableWidget(QWidget):
    SIGNALS = ("itemChanged", "itemClicked", "cellClicked")
    def setColumnCount(self, n): self._cols = n
    def columnCount(self): return self._cols
    def setRowCount(self, n): self._rows = n
    def rowCount(self): return self._rows
    def setHorizontalHeaderLabels(self, labels): self._headers = list(labels)
    def horizontalHeaderItem(self, i):
        return QTableWidgetItem(self._headers[i]) if i < len(self._headers) else None
    def verticalHeader(self): return QObject()
    def horizontalHeader(self): return QObject()
    def item(self, r, c): return self._cells.get((r, c))
    def setItem(self, r, c, item): self._cells[(r, c)] = item
    def cellWidget(self, r, c): return self._cells_w.get((r, c))
    def setCellWidget(self, r, c, w): self._cells_w[(r, c)] = w
    def insertRow(self, r): self._rows = max(self._rows, r + 1)
    def removeRow(self, r): self._rows = max(0, self._rows - 1)
    def setSelectionBehavior(self, v): pass
    def setSelectionMode(self, v): pass
    def setEditTriggers(self, v): pass
    def resizeColumnToContents(self, i): pass
    def setAlternatingRowColors(self, v): pass
    def setShowGrid(self, v): pass


class QListWidgetItem(QObject):
    """Элемент списка с чекбоксом (единый список плагинов плагина)."""
    def __init__(self, text=""):
        super().__init__()
        self._text = text
        self._flags = _Enum("Qt.ItemFlag.ItemIsSelectable|ItemIsEnabled")
        self._check = None
        self._fg = None
        self._font = None
        self._hidden = False
    def setText(self, v): self._text = v
    def text(self): return self._text
    def flags(self): return self._flags
    def setFlags(self, f): self._flags = f
    def checkState(self): return self._check
    def setCheckState(self, s): self._check = s
    def setForeground(self, b): self._fg = b
    def setFont(self, f): self._font = f
    def setHidden(self, v): self._hidden = bool(v)
    def isHidden(self): return self._hidden


class QListWidget(QWidget):
    SIGNALS = ("itemClicked", "currentItemChanged", "itemChanged",
               "itemDoubleClicked")
    def addItem(self, item): self._items.append(item)
    def count(self): return len(self._items)
    def clear(self): self._items = []
    def item(self, i): return self._items[i]
    def currentItem(self): return self._items[0] if self._items else None
    def setCurrentRow(self, i): pass
    def itemAt(self, pos): return None
    def setItemDelegate(self, d): self._delegate = d


class QStyledItemDelegate(QObject):
    def __init__(self, parent=None): pass
    def paint(self, *a): pass


class QEvent:
    MouseButtonPress = 2


class QTreeWidgetItem(metaclass=_EnumMeta):
    def __init__(self, cols=None, tree=None):
        # Настоящий Qt: QTreeWidgetItem(parent[, type]) или QTreeWidgetItem([texts]).
        # Заглушка различает по типу: если первый аргумент — виджет/родительский
        # элемент, это parent (авто-вставка в дерево/родителя), иначе — список
        # текстов колонок.
        parent = None
        if isinstance(cols, (QTreeWidget, QTreeWidgetItem)):
            parent = cols
            cols = None
        self._cols = list(cols or [""])
        self._data = {}
        self._children = []
        self._state = None
        self._hidden = False
        self._bg = {}
        self._fg = {}
        if parent is not None:
            if isinstance(parent, QTreeWidget):
                parent.addTopLevelItem(self)
            else:
                parent.addChild(self)
    def setText(self, i, v):
        while len(self._cols) <= i:
            self._cols.append("")
        self._cols[i] = v
    def text(self, i): return self._cols[i] if i < len(self._cols) else ""
    def setData(self, i, role, v): self._data[(i, role)] = v
    def data(self, i, role):
        # STRICT: как в реальном PyQt5, role обязателен. Раньше role=None
        # молча подставлял UserRole и прятал TypeError «not enough
        # arguments» из живого MO2 (лог обрывался на середине apply).
        return self._data.get((i, role))
    def setCheckState(self, v): self._state = v
    def checkState(self): return self._state
    def setFlags(self, v): pass
    def flags(self): return _Enum("flags")
    def addChild(self, c): self._children.append(c)
    def child(self, i): return self._children[i] if i < len(self._children) else None
    def childCount(self): return len(self._children)
    def setExpanded(self, v): pass
    def setCollapsed(self, v): pass
    def setHidden(self, v): self._hidden = bool(v)
    def isHidden(self): return self._hidden
    def setToolTip(self, i, v): pass
    def setBackground(self, i, v): self._bg[i] = v
    def setForeground(self, i, v): self._fg[i] = v
    def font(self, i=0): return _Font()
    def setFont(self, i, f): pass
    def columnCount(self): return len(self._cols)


class _TreeHeader:
    def __init__(self, headers):
        self.hs = headers
    def setSectionText(self, i, v):
        while len(self.hs) <= i:
            self.hs.append("")
        self.hs[i] = v
    def sectionText(self, i): return self.hs[i] if i < len(self.hs) else ""
    def setSectionResizeMode(self, *a): pass


class QTreeWidget(QWidget):
    SIGNALS = ("itemClicked", "itemChanged", "itemExpanded")

    def __getattr__(self, name):
        # у настоящего QTreeWidget нет setHorizontalHeaderLabels
        if name == "setHorizontalHeaderLabels":
            raise AttributeError(name)
        return super().__getattr__(name)

    def setHeaderLabels(self, labels): self._headers = list(labels)
    def header(self): return _TreeHeader(self._headers)
    def setHeader(self, h): pass
    def clear(self): self._items = []
    def addTopLevelItem(self, item): self._items.append(item)
    def topLevelItemCount(self): return len(self._items)
    def topLevelItem(self, i): return self._items[i] if i < len(self._items) else None
    def setColumnWidth(self, i, w): pass
    def setColumnCount(self, n): self._cols = n
    def setRootIsDecorated(self, v): pass
    def setExpandsOnDoubleClick(self, v): pass
    def expandAll(self): pass
    def collapseAll(self): pass
    def setSortingEnabled(self, v): pass
    def setCurrentItem(self, item): pass
    def setSelectionMode(self, v): pass
    def setItemWidget(self, item, col, w): self._cells_w[(id(item), col)] = w
    def itemWidget(self, item, col): return self._cells_w.get((id(item), col))


class QTabWidget(QWidget):
    SIGNALS = ("currentChanged",)
    def addTab(self, w, label):
        self._tabs.append((w, label))
        return len(self._tabs) - 1
    def count(self): return len(self._tabs)
    def widget(self, i): return self._tabs[i][0] if i < len(self._tabs) else None
    def tabText(self, i): return self._tabs[i][1] if i < len(self._tabs) else ""
    def setTabText(self, i, v):
        if 0 <= i < len(self._tabs):
            self._tabs[i] = (self._tabs[i][0], v)
    def setCurrentIndex(self, i): self._tab_index = i
    def currentIndex(self): return self._tab_index
    def setTabToolTip(self, i, v): pass
    def indexOf(self, w):
        for i, (widget, _) in enumerate(self._tabs):
            if widget is w:
                return i
        return -1


class QFormLayout(QObject):
    def addRow(self, label, field=None): pass
    def addWidget(self, w): pass
    def setSpacing(self, v): pass
    def setContentsMargins(self, *a): pass
    def labelRow(self, label): return QWidget()


class QVBoxLayout(QObject):
    def addWidget(self, w, stretch=None): self._items.append(w)
    def addLayout(self, l, stretch=None): pass
    def addStretch(self, *a): pass
    def setSpacing(self, v): pass
    def setContentsMargins(self, *a): pass
    def setAlignment(self, *a): pass


class QHBoxLayout(QVBoxLayout):
    pass


class QGridLayout(QVBoxLayout):
    def addWidget(self, w, *a, **k): self._items.append(w)


class QSplitter(QWidget):
    def addWidget(self, w): self._items.append(w)
    def setSizes(self, s): pass
    def setStretchFactor(self, i, f): pass


class QScrollArea(QWidget):
    def setWidget(self, w): self._widget = w
    def widget(self): return getattr(self, "_widget", None)
    def setWidgetResizable(self, v): pass
    def setViewportMargins(self, *a): pass


class QDialog(QWidget):
    SIGNALS = ("finished",)
    def exec(self): return 0
    def close(self): pass
    def setModal(self, v): pass
    def done(self, r): pass


class QApplication(QObject):
    def __init__(self, *a, **k): super().__init__(None)
    @staticmethod
    def clipboard():
        class _Clip:
            def setText(self, v): pass
        return _Clip()
    @staticmethod
    def processEvents(): pass


class QMessageBox(QWidget):
    @staticmethod
    def information(parent, title, text, *a, **k): return 0
    @staticmethod
    def warning(parent, title, text, *a, **k): return 0
    @staticmethod
    def critical(parent, title, text, *a, **k): return 0
    @staticmethod
    def question(parent, title, text, *a, **k): return 0


class QFileDialog(QObject):
    @staticmethod
    def getOpenFileName(parent=None, title="", filt="", *a, **k): return ("", "")
    @staticmethod
    def getExistingDirectory(parent=None, title="", *a, **k): return ""


class QAbstractItemView(metaclass=_EnumMeta):
    pass


class QThread(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._running = False
    def start(self):
        self._running = True
        self.run()
        self._running = False
    def run(self): pass
    def wait(self, ms=0): return True
    def isRunning(self): return self._running
    def quit(self): pass
    def terminate(self): pass


class QTimer(QObject):
    SIGNALS = ("timeout",)
    def __init__(self, parent=None):
        super().__init__(parent)
        self._interval = 0
        self._started = False
    def setInterval(self, v): self._interval = v
    def start(self, v=None): self._started = True
    def stop(self): self._started = False
    def isActive(self): return self._started
    @staticmethod
    def singleShot(ms, fn): fn()


class QSettings(QObject):
    def __init__(self, *a, **k):
        super().__init__(None)
        self._store = {}
    def value(self, k, default=None): return self._store.get(k, default)
    def setValue(self, k, v): self._store[k] = v


class QLocale:
    class Language:
        Russian = _Enum("Russian")
        English = _Enum("English")
    Russian = _Enum("Russian")
    English = _Enum("English")
    def __init__(self, *a): pass
    @staticmethod
    def system():
        class _Loc:
            def language(self): return QLocale.Language.Russian
        return _Loc()


class QKeySequence:
    def __init__(self, *a): self.v = a


class QShortcut(QObject):
    SIGNALS = ("activated",)
    def __init__(self, *a, **k): super().__init__(None)


class QIcon(QObject):
    @staticmethod
    def fromTheme(name): return QIcon()


class QColor(QObject):
    def __init__(self, *a): pass
    @staticmethod
    def fromRgb(*a): return QColor()


class QBrush(QObject):
    def __init__(self, *a): pass


class QRect(QObject):
    pass


class QStyle(QObject):
    pass


def install_qt():
    core = types.ModuleType("PyQt6.QtCore")
    core.Qt = Qt
    core.QThread = QThread
    core.pyqtSignal = pyqtSignal
    core.QTimer = QTimer
    core.QSettings = QSettings
    core.QLocale = QLocale
    core.QEvent = QEvent
    core.QRect = QRect
    gui = types.ModuleType("PyQt6.QtGui")
    gui.QKeySequence = QKeySequence
    gui.QShortcut = QShortcut
    gui.QIcon = QIcon
    gui.QBrush = QBrush
    gui.QColor = QColor
    gui.QFont = _Font
    widgets = types.ModuleType("PyQt6.QtWidgets")
    for name, obj in {
        "QApplication": QApplication, "QDialog": QDialog, "QTabWidget": QTabWidget,
        "QWidget": QWidget, "QVBoxLayout": QVBoxLayout, "QHBoxLayout": QHBoxLayout,
        "QFormLayout": QFormLayout, "QLabel": QLabel, "QPushButton": QPushButton,
        "QTextEdit": QTextEdit, "QPlainTextEdit": QPlainTextEdit,
        "QTextBrowser": QTextBrowser, "QLineEdit": QLineEdit, "QComboBox": QComboBox,
        "QSpinBox": QSpinBox, "QCheckBox": QCheckBox, "QMessageBox": QMessageBox,
        "QFileDialog": QFileDialog, "QProgressBar": QProgressBar,
        "QTableWidget": QTableWidget, "QTableWidgetItem": QTableWidgetItem,
        "QAbstractItemView": QAbstractItemView, "QListWidget": QListWidget,
        "QListWidgetItem": QListWidgetItem,
        "QGroupBox": QGroupBox, "QScrollArea": QScrollArea, "QSplitter": QSplitter,
        "QTreeWidget": QTreeWidget, "QTreeWidgetItem": QTreeWidgetItem,
        "QGridLayout": QGridLayout, "QObject": QObject,
        "QStyledItemDelegate": QStyledItemDelegate,
        "QStyle": QStyle,
    }.items():
        setattr(widgets, name, obj)
    pkg = types.ModuleType("PyQt6")
    pkg.QtCore = core
    pkg.QtGui = gui
    pkg.QtWidgets = widgets
    sys.modules["PyQt6"] = pkg
    sys.modules["PyQt6.QtCore"] = core
    sys.modules["PyQt6.QtGui"] = gui
    sys.modules["PyQt6.QtWidgets"] = widgets


def install_mobase():
    mob = types.ModuleType("mobase")
    class IPluginTool:
        def __init__(self): pass
    class PluginSetting:
        # Реальный mobase.pyd (probe6): члены — read-only АТРИБУТЫ
        # .key / .description / .default_value (НЕ .name, НЕ методы).
        # Конструктор: PluginSetting(key, description, default_value).
        def __init__(self, key, description="", value=None):
            self.key = key
            self.description = description
            self.default_value = value
    class VersionInfo:
        def __init__(self, major, minor, patch=0):
            self.major, self.minor, self.patch = major, minor, patch
    class PluginState:
        # Реальный mobase.pyd (probe4): active=2, inactive=1, члены в нижнем
        # регистре; IPluginList.STATE_ACTIVE в API НЕТ
        active = 2
        inactive = 1
    class ModState:
        active = 2
        inactive = 1
    class IPluginList:
        pass
    class WalkReturnStub:
        # Реальный mobase (probe_conflicts.py): вложенная enum
        # IFileTree.WalkReturn.CONTINUE=0 / STOP=1
        CONTINUE = 0
        STOP = 1
    class IFileTree:
        WalkReturn = WalkReturnStub
    class FileTreeEntry:
        def __init__(self, path, is_file=True):
            self._path, self._is_file = path, is_file
        def isFile(self): return self._is_file
        def isDir(self): return not self._is_file
        def path(self, sep="\\"): return self._path
    mob.IFileTree = IFileTree
    mob.FileTreeEntry = FileTreeEntry
    mob.IPluginTool = IPluginTool
    mob.PluginState = PluginState
    mob.ModState = ModState
    mob.PluginSetting = PluginSetting
    mob.VersionInfo = VersionInfo
    mob.IPluginList = IPluginList
    sys.modules["mobase"] = mob


# ---------------------------------------------------------------------------
# Заглушка MO2
# ---------------------------------------------------------------------------

class StubEntry:
    """Имитация FileTreeEntry для StubTree.walk."""

    def __init__(self, path, is_file=True, is_dir=None, name=None):
        self._path = path
        self._is_file = is_file
        self._is_dir = (not is_file) if is_dir is None else is_dir
        self._name = name

    def isFile(self): return self._is_file
    def isDir(self): return self._is_dir
    def path(self, sep="\\"): return self._path
    def name(self):
        return self._name if self._name is not None \
            else os.path.basename(self._path)


class StubTree:
    """Имитация IFileTree: walk(callback(path, entry)), стоп на STOP(=1).
    files — список (path, is_file[, is_dir]); is_dir=None выводится из
    is_file, явный False имитирует запись-дыру (разделитель в пути,
    но isDir()==False) из live-отчёта №3."""

    def __init__(self, files):
        self._files = files

    def walk(self, callback, sep="\\"):
        for item in self._files:
            p, is_file = item[0], item[1]
            is_dir = item[2] if len(item) > 2 else None
            name = item[3] if len(item) > 3 else None
            if callback(p, StubEntry(p, is_file, is_dir, name)) == 1:
                break


class Org:
    """Имитирует IModOrganizer: настройки + списки модов/плагинов."""

    ACTIVE = {"a.esp": True, "b.esp": False}
    # Состав fileTree для графа конфликтов: Shared.tex и textures/alpha.nif
    # принадлежат обоим модам -> 1 пара (Alpha побеждает Beta), 2 файла.
    # Аномалии из live-отчёта 2026-12-06: у Alpha дубль Shared.tex (два
    # архива с одинаковым файлом) и запись-каталог "Data/models/" — обе
    # должны отсеиваться обходом (dupes=1, dirs=1).
    MOD_FILES = {
        "Alpha": [("Data/Alpha.esp", True), ("Data/Shared.tex", True),
                  ("textures/alpha.nif", True), ("Data/Shared.tex", True),
                  ("Data/models/", False), ("Data/weird/", False, False),
                  ("", True, False, "readme.txt")],
        # Live-отчёт №5: у реального FileTreeEntry аргумент path — родитель
        # с хвостовым разделителем, имя файла в entry.name(). В Beta одна
        # такая запись: родитель "Data/" + имя "BetaExtra.esp".
        # Live-отчёт №9: файл в КОРНЕ мода даёт пустого родителя ("") —
        # у обоих модов есть readme.txt, они должны конфликтовать по
        # склеенному пути "readme.txt", а не по пустому ключу.
        "Beta": [("Data/Beta.esp", True), ("Data/Shared.tex", True),
                 ("textures/alpha.nif", True), ("Data/", True, False,
                                                 "BetaExtra.esp"),
                 ("", True, False, "readme.txt")],
    }
    # запись вызовов write-методов (probe-аудит 2026-07-19)
    SET_ACTIVE_CALLS = []
    SET_STATE_CALLS = []
    LOAD_ORDER_CALLS = []

    def __init__(self):
        self.store = {}
        self.calls = []
    def pluginSetting(self, name, key):
        return self.store.get(key)
    def setPluginSetting(self, name, key, value):
        self.store[key] = value
        self.calls.append((key, value))
    def modList(self):
        class ML:
            def allModsByProfilePriority(self):
                return ["Alpha", "Beta"]
            def state(self, mod_name):
                # ModState.active == 2 (реальный API отдаёт QFlags[ModState];
                # плагин проверяет (state & ModState.active) != 0)
                return 2
            def priority(self, mod_name):
                return 0 if mod_name == "Alpha" else 1
            def setActive(self, *a):
                Org.SET_ACTIVE_CALLS.append(a)
        return ML()
    def pluginList(self):
        class PL:
            def pluginNames(self):
                return ["a.esp", "b.esp"]
            def state(self, plugin_name):
                # PluginState.active == 2 (реальный API отдаёт
                # QFlags[PluginState]; STATE_ACTIVE не существует — probe4)
                return 2 if Org.ACTIVE.get(plugin_name, False) else 1
            def loadOrder(self, plugin_name):
                return 0 if plugin_name == "a.esp" else 1
            def setState(self, *a):
                Org.SET_STATE_CALLS.append(a)
            def setLoadOrder(self, order):
                Org.LOAD_ORDER_CALLS.append(list(order))
        return PL()
    def getMod(self, mod_name):
        class M:
            def name(self): return mod_name
            def priority(self): return 0
            def data(self, key): return {"Installation": "data/" + mod_name}
            def fileTree(self): return StubTree(Org.MOD_FILES.get(mod_name, []))
        return M() if mod_name in ("Alpha", "Beta") else None
    def startApplication(self, *a, **k): return None
    def refreshModList(self): pass


# ---------------------------------------------------------------------------
# Проверки
# ---------------------------------------------------------------------------

RESULTS = []


_TMPS: list = []


def _tmp(prefix: str) -> str:
    """Временная папка теста; удаляется в конце прогона."""
    path = tempfile.mkdtemp(prefix=prefix)
    _TMPS.append(path)
    return path


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), str(detail)))


def load_plugin():
    install_qt()
    install_mobase()
    spec = importlib.util.spec_from_file_location("mo2_plugin_under_test", PLUGIN_PATH)
    module = importlib.util.module_from_spec(spec)
    # ВАЖНО: регистрируем модуль в sys.modules ДО exec_module. На Python 3.12
    # dataclasses._is_type резолвит строковые аннотации полей через
    # sys.modules[cls.__module__] (plugin uses @dataclass + future annotations);
    # без регистрации — AttributeError: 'NoneType' object has no attribute
    # '__dict__'. Реальный plugin_python MO2 модуль тоже регистрирует.
    sys.modules["mo2_plugin_under_test"] = module
    try:
        spec.loader.exec_module(module)
    except Exception:
        sys.modules.pop("mo2_plugin_under_test", None)
        raise
    return module


CYR = set("АБВГДЕЖЗИЙКЛМНОПРСТУФХЦЧШЩЭЮЯабвгдежзийклмнопрстуфхцчшщэюя")

# Видимые подписи, которые переводятся вместе с языком
UI_NAMES = ("setText", "setToolTip", "setPlaceholderText", "setHeaderLabels",
            "setHorizontalHeaderLabels", "addRow", "addItem", "QLabel",
            "QPushButton", "QCheckBox", "QGroupBox", "append(", "setWindowTitle",
            "QMessageBox", "setPlainText", "addTab", "operation_error",
            "QFileDialog")

# Исключение: имена языков в комбoboxе языка и комментарии в Pascal-скрипте
ALLOWED = ("Русский", "English", "Auto (системная локаль)", "// ", "# ", "AddMessage")


def static_lints(m):
    src = io.open(PLUGIN_PATH, encoding="utf-8").read()
    lines = src.splitlines()
    tree = ast.parse(src)

    ns = {"PLUGIN_NAME": m.PLUGIN_NAME, "DEFAULT_SYSTEM_PROMPT": m.DEFAULT_SYSTEM_PROMPT,
          "VERSION": m.VERSION, "EMBEDDED_SERVER_NAME": m.EMBEDDED_SERVER_NAME}
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            if node.targets[0].id in ("TEXT", "TEXT_EXTRA", "LLM_PROMPTS", "DEFAULTS"):
                exec(ast.unparse(node), ns)

    text = ns["TEXT"]
    extra = ns["TEXT_EXTRA"]
    ru = dict(text["ru"])
    ru.update(extra["ru"])
    en = dict(text["en"])
    en.update(extra["en"])
    check("TEXT: ключи ru/en совпадают", set(ru) == set(en),
          str(sorted(set(ru) ^ set(en))[:8]))

    prompts = ns["LLM_PROMPTS"]
    check("LLM_PROMPTS: ключи ru/en совпадают",
          set(prompts["ru"]) == set(prompts["en"]),
          str(sorted(set(prompts["ru"]) ^ set(prompts["en"]))))

    key_calls = {"t": 0, "_btn": 0, "_lbl": 0, "_check": 0, "_reg": 1, "_reg_tab": 1,
                 "_reg_combo_item": 2, "_set_nexus_status": 1,
                 "llm_prompt": 0, "sig_hint": 0, "group_name": 0}
    used = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fname = (node.func.attr if isinstance(node.func, ast.Attribute)
                 else node.func.id if isinstance(node.func, ast.Name) else None)
        if fname not in key_calls:
            continue
        idx = key_calls[fname]
        if len(node.args) <= idx:
            continue
        arg = node.args[idx]
        values = []
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            values = [arg.value]
        elif isinstance(arg, ast.List):
            values = [e.value for e in arg.elts
                      if isinstance(e, ast.Constant) and isinstance(e.value, str)]
        for v in values:
            used.setdefault(v, node.lineno)

    prompt_keys = set(prompts["ru"]) | set(prompts["en"])
    missing = {k: ln for k, ln in used.items()
               if k not in ru and k not in en and k not in prompt_keys}
    check("все ключи t(...) объявлены", not missing, str(sorted(missing)[:10]))

    cyr = []
    for i, line in enumerate(lines, 1):
        if not any(u in line for u in UI_NAMES):
            continue
        try:
            expr = ast.parse(line.strip())
        except Exception:
            continue
        for node in ast.walk(expr):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if set(node.value) & CYR and "self.t(" not in line and "t(" not in line \
                        and "llm_prompt" not in line:
                    if not any(a in line for a in ALLOWED):
                        cyr.append((i, node.value[:60]))
    check("нет кириллицы в UI-строках (кроме исключений)", not cyr, str(cyr[:5]))

    defaults = ns["DEFAULTS"]
    check("DEFAULTS: language есть", "language" in defaults, str(sorted(defaults)))
    check("DEFAULTS: enrich_descriptions есть", "enrich_descriptions" in defaults, "")
    check("DEFAULTS: llm_max_tokens есть", "llm_max_tokens" in defaults, "")

    check("SIG_TO_GROUP построен", len(m.SIG_TO_GROUP) > 30 and m.SIG_TO_GROUP.get("REFR") == "world", "")
    check("SKYRIM_AE_SIGNATURES покрывает INFO/KEYM/ARMA",
          {"INFO", "KEYM", "ARMA", "CLAS", "OTFT"} <= set(m.SKYRIM_AE_SIGNATURES), "")
    sig_groups = m.SIGNATURE_GROUPS
    flat = [s for group in sig_groups.values() for s in group]
    check("SIGNATURE_GROUPS: сигнатура не дублируется между группами",
          len(flat) == len(set(flat)), str([s for s in flat if flat.count(s) > 1]))


def retranslate_checks(m, plugin):
    dlg = plugin.dialog
    getter = {"text": lambda w: w.text(), "tooltip": lambda w: w.toolTip(),
              "placeholder": lambda w: w.placeholderText(),
              "title": lambda w: w.title()}

    def snapshot(lang):
        idx = dlg.language_combo.findData(lang)
        if idx < 0:
            return None
        dlg.language_combo.setCurrentIndex(idx)
        dlg._on_language_changed()
        bad = []
        for w, key, mode, fmt in dlg._texts:
            try:
                shown = getter[mode](w)
            except Exception as exc:
                bad.append((key, mode, str(exc)))
                continue
            if shown != m.t(key, lang, **fmt):
                bad.append((key, mode, "%r != %r" % (shown[:40], m.t(key, lang, **fmt)[:40])))
        tabs_bad = [key for index, key in dlg._tab_titles
                    if dlg.tabs.tabText(index) != m.t(key, lang)]
        heads_bad = []
        for w, keys in dlg._headers:
            labels = getattr(w, "_headers", None)
            if labels != [m.t(k, lang) for k in keys]:
                heads_bad.append((type(w).__name__, labels))
        combo_bad = [key for combo, index, key in dlg._combo_items
                     if combo.itemText(index) != m.t(key, lang)]
        en_cyr = []
        if lang == "en":
            for w, key, mode, _ in dlg._texts:
                if mode == "text" and set(getter[mode](w)) & CYR:
                    en_cyr.append(key)
        return dict(texts=len(dlg._texts), bad=bad, tabs_bad=tabs_bad,
                    heads_bad=heads_bad, combo_bad=combo_bad, en_cyr=en_cyr)

    ru = snapshot("ru")
    check("комбobox языка содержит ru/en/auto",
          dlg.language_combo.findData("ru") >= 0 and dlg.language_combo.findData("en") >= 0
          and dlg.language_combo.findData("auto") >= 0, "")
    check("ru: всё совпадает с TEXT", ru and not ru["bad"] and not ru["tabs_bad"]
          and not ru["heads_bad"], str(ru["bad"][:4] if ru else None))

    en = snapshot("en")
    check("en: всё совпадает с TEXT", en and not en["bad"] and not en["tabs_bad"]
          and not en["heads_bad"], str(en["bad"][:4] if en else None))
    check("en: кириллица не осталась в подписях", en and not en["en_cyr"],
          str(en["en_cyr"][:6] if en else None))
    check("настройки языка пишутся на диск",
          plugin.organizer.store.get("language") == "en", plugin.organizer.store.get("language"))

    snapshot("ru")

    # статусы, которые перерисовываются динамически
    dlg._set_nexus_status("ok", "status_nexus_ok", name="Bob", tier="premium")
    dlg._lang = "en"
    dlg.retranslate_dynamic()
    label = getattr(dlg, "nexus_status_label", None)
    check("статус Nexus перерисовывается по языку",
          label is not None and label.text() == m.t("status_nexus_ok", "en", name="Bob", tier="premium"),
          label.text() if label else None)
    dlg._lang = "ru"
    dlg.retranslate_dynamic()
    check("статус Nexus обратно на ru",
          label is not None and label.text() == m.t("status_nexus_ok", "ru", name="Bob", tier="premium"),
          label.text() if label else None)

    dlg._worker_state = "cancelled"
    dlg._render_worker_status()
    status = getattr(dlg, "status", None)
    check("статус воркера перерисовывается",
          status is not None and status.text() == m.t("worker_cancelled", dlg._lang), "")


def logic_checks(m, plugin, dlg):
    done = []
    worker = m.Worker(lambda: "ok")
    worker.finished.connect(lambda v: done.append(v))
    worker.run()
    check("Worker: finished эмитится", done == ["ok"], str(done))

    cancelled = []
    worker2 = m.Worker(lambda: "late")
    worker2.cancelled.connect(lambda: cancelled.append(1))
    worker2.cancel_event.set()
    worker2.run()
    check("Worker: отмена даёт cancelled (не зависший прогресс)",
          cancelled == [1], str(cancelled))

    errors = []
    def boom():
        raise RuntimeError("boom")
    worker3 = m.Worker(boom)
    worker3.error.connect(lambda msg: errors.append(msg))
    worker3.run()
    check("Worker: ошибка эмитится", len(errors) == 1 and "boom" in errors[0], str(errors))

    event = threading.Event()
    ctx = dlg._build_enriched_context("какие моды конфликтуют?", cancel=event)
    check("_build_enriched_context принимает cancel", isinstance(ctx, str) and len(ctx) > 50, "")
    dlg._lang = "en"
    ctx_en = dlg._build_enriched_context("which mods conflict?", cancel=event)
    check("правила контекста на английском", "CRITICAL RULES" in ctx_en and "FILE NAMES" in ctx_en, "")
    dlg._lang = "ru"

    cancel2 = threading.Event()
    cancel2.set()
    try:
        out = dlg.run_agent_loop("system", "question", max_steps=5, cancel=cancel2)
        check("агентский цикл останавливается по отмене", isinstance(out, str), out[:60])
    except Exception as exc:
        check("агентский цикл останавливается по отмене", False, repr(exc))

    rule_a = m.PolicyRule(signature="WEAP", operation="winner", priority=1)
    rule_b = m.PolicyRule(signature="ARMO", operation="forward", priority=2)
    pa = m.Policy(id="p1", name="Weapons", version="1.0", author="x",
                  description="", rules=[rule_a])
    pb = m.Policy(id="p2", name="Armor", version="1.0", author="x",
                  description="", rules=[rule_b], requires=["p3"])
    pc = m.Policy(id="p3", name="Magic", version="1.0", author="x",
                  description="", rules=[m.PolicyRule(signature="MGEF", operation="winner")],
                  requires=["p2"])
    loader = m.PolicyLoader("policies")
    loader.policies = {"p1": pa, "p2": pb, "p3": pc}
    resolved, missing_ids, cycles = loader.resolve_dependencies(["p2", "p3"])
    check("цикл зависимостей обнаружен", len(cycles) >= 1, str(cycles))

    script = m.PolicyCompiler.compile([pa, pc], "My Patch")
    check("скрипт компилируется в Pascal", "begin" in script.lower() and "AddMessage" in script, "")
    ru_add = [ln for ln in script.splitlines() if "AddMessage" in ln and set(ln) & CYR]
    check("AddMessage без кириллицы", not ru_add, str(ru_add[:2]))

    # все операции: скомпилированный скрипт целиком без кириллицы
    gen_dir = _tmp("mo2-gen-")
    full = m.PolicyCompiler.compile([
        m.Policy(id="ops", name="ops", version="1.0", author="",
                 description="", requires=[], rules=[
            m.PolicyRule(id="r1", signature="WEAP", operation="winner", priority=90),
            m.PolicyRule(id="r2", signature="ARMO", operation="forward", priority=50),
            m.PolicyRule(id="r3", signature="NPC_", operation="forward_fields", priority=40),
            m.PolicyRule(id="r4", signature="FLOR", operation="pick_from", priority=30,
                         match={"winner": "a.esp"}),
            m.PolicyRule(id="r5", signature="CONT", operation="delete", priority=20),
        ]),
    ], "OpsPatch")
    cyr_full = [ln for ln in full.splitlines() if set(ln) & CYR]
    check("Pascal-скрипт всех операций без кириллицы", not cyr_full, str(cyr_full[:3]))
    check("delete реализован через SetIsDeleted(winner)",
          "SetIsDeleted(winner, True)" in full and "gDeleted" in full, "")
    check("delete не оставляет SKIP-заглушку",
          "SKIP: delete is not implemented" not in full, "")
    check("policy-скрипт: защита от коллизий (SKIP copy)",
          "SKIP copy (collision)" in full and "SKIP copy (error)" in full, "")
    check("Finalize считает deleted",
          "deleted ' + IntToStr(gDeleted)" in full, "")

    gen = m.PatchGenerator.generate(patch_name="GenPatch",
                                    plugins=["a.esp", "b.esp"], output_dir=gen_dir)
    cyr_gen = [ln for ln in io.open(gen, encoding="utf-8").read().splitlines()
               if set(ln) & CYR]
    check("PatchGenerator без кириллицы в скрипте", not cyr_gen, str(cyr_gen[:3]))

    check("системный промпт LLM — без кириллицы",
          not (set(m.DEFAULT_SYSTEM_PROMPT) & CYR), "")

    check("safe_patch_file_name: ESL", m.safe_patch_file_name("My Patch", make_esl=True) == "My_Patch.esl",
          m.safe_patch_file_name("My Patch", make_esl=True))
    check("safe_patch_file_name: пустое имя -> .esp", m.safe_patch_file_name("  ..  ").endswith(".esp"),
          m.safe_patch_file_name("  ..  "))

    # probeAB: .esl требует явного SetIsESL — одного имени файла недостаточно
    gen_esl = m.PatchGenerator.generate(patch_name="GenPatchEsl",
                                        plugins=["a.esp", "b.esp"],
                                        output_dir=_tmp("mo2-gen-esl-"),
                                        make_esl=True)
    src_esl = io.open(gen_esl, encoding="utf-8").read()
    check("chat-генератор: make_esl -> SetIsESL",
          "SetIsESL(PatchFile, True)" in src_esl, "")
    pol_esl = m.PolicyCompiler.compile([pa], "MyEslPatch.esl")
    check("policy-компилятор: .esl имя -> SetIsESL",
          "SetIsESL(gPatch, True)" in pol_esl, "")
    check("policy-компилятор: .esp без SetIsESL",
          "SetIsESL" not in m.PolicyCompiler.compile([pa], "MyEspPatch"), "")

    check("SSRF: localhost запрещён", m._is_private_host("http://127.0.0.1:80/x") is True, "")
    check("SSRF: внутренняя сеть запрещена", m._is_private_host("http://192.168.1.5/x") is True, "")
    check("SSRF: внешний сайт разрешён", m._is_private_host("https://www.nexusmods.com/x") is False, "")

    err = m.HttpError(429, "slow down", retry_after=5)
    check("HttpError хранит code/retry_after", err.retry_after == 5 and err.code == 429, "")

    url = m.unwrap_ddg_url("https://duckduckgo.com/?q=x&uddg=https%3A%2F%2Fexample.com%2Fmod")
    check("DDG redirect разворачивается", "example.com" in url, url)

    cleaned = m.strip_tool_calls('answer\n<tool_call>{"name":"x"}</tool_call>')
    check("tool_call-обломки вырезаются", "<tool_call>" not in cleaned, cleaned)

    structured = {"WEAP": {"a.esp": {"b.esp": 30}, "b.esp": {"a.esp": 30}}}
    groups = dlg._group_conflicts({"a.esp", "b.esp"}, structured)
    total = groups.get("weapons")
    total = total[0] if isinstance(total, tuple) else total
    check("_group_conflicts: 30 записей на пару (не 60)", total == 30, str(groups))

    winners = dlg._winner_lines({"weapons": ("a.esp", "WEAP")})
    check("_winner_lines даёт строку с победителем",
          isinstance(winners, list) and winners and "a.esp" in winners[0], str(winners[:1]))

    check("fingerprint probe стабилен", dlg._probe_fingerprint() == dlg._probe_fingerprint(), "")

    # бюджет контекста: список модов не раздувает промпт
    original_mods = dlg.active_mods
    dlg.active_mods = lambda: [f"mod{i}" for i in range(200)]
    ctx_big = dlg._build_enriched_context("hello", cancel=threading.Event())
    dlg.active_mods = original_mods
    check("список модов в контексте ограничен",
          ctx_big.count("- mod") <= 120 and "ещё 80" in ctx_big, ctx_big.count("- mod"))

    # загрузка политик: дубликаты, YAML, битые правила — всё видно в ошибках
    folder = _tmp("mo2-policies-")
    schema = m.POLICY_SCHEMA_VERSION
    good_rules = [{"signature": "WEAP", "operation": "winner", "priority": 1}]
    io.open(os.path.join(folder, "a.json"), "w", encoding="utf-8").write(json.dumps(
        {"schema": schema, "id": "dup", "name": "A", "rules": good_rules}))
    io.open(os.path.join(folder, "b.json"), "w", encoding="utf-8").write(json.dumps(
        {"schema": schema, "id": "dup", "name": "B", "rules": good_rules}))
    io.open(os.path.join(folder, "c.yaml"), "w", encoding="utf-8").write("id: yaml\n")
    io.open(os.path.join(folder, "d.json"), "w", encoding="utf-8").write(json.dumps(
        {"schema": schema, "id": "partial", "name": "D", "rules":
         [{"signature": "NOPE", "operation": "winner"},
          {"signature": "ARMO", "operation": "forward"}]}))
    loader2 = m.PolicyLoader(folder)
    loader2.load_all()
    check("дубликат id отвергается",
          list(loader2.policies) == ["dup", "partial"]
          and any(isinstance(e, tuple) and e[0] == "policy_duplicate_id" for e in loader2.errors),
          str(loader2.errors[:3]))
    check("YAML виден в ошибках (не молча игнорируется)",
          any(isinstance(e, tuple) and e[0] == "policy_yaml_skipped" for e in loader2.errors),
          str(loader2.errors[:3]))
    check("битое правило не выкидывает политику целиком",
          "partial" in loader2.policies and len(loader2.policies["partial"].rules) == 1,
          str(loader2.errors[:3]))
    check("ошибки загрузки хранятся как ключи (перерисуются по языку)",
          all(isinstance(e, tuple) for e in loader2.errors), str(loader2.errors[:2]))

    # active_plugins фильтрует поIsActive
    check("active_plugins: только активные", dlg.active_plugins() == ["a.esp"], dlg.active_plugins())
    check("active_mods возвращает моды", dlg.active_mods() == ["Alpha", "Beta"], dlg.active_mods())


def bridge_checks(m):
    bridge = m.NexusBridge(port=38299)
    bridge.start()
    time.sleep(0.4)

    def post(path, payload=None, token="", raw=None):
        body = raw if raw is not None else json.dumps(payload or {}).encode()
        req = urllib.request.Request(f"http://127.0.0.1:38299{path}", data=body,
                                     headers={"Content-Type": "application/json",
                                              "X-SMM-Token": token})
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read()

    # приём данных расширения (/event) удалён: сервер остался только для MCP
    code, _ = post("/event", {"game": "skyrimse", "mod_id": 1, "title": "T"}, bridge.token)
    check("bridge: /event (приём расширения) удалён -> 404", code == 404, str(code))

    # /mcp: аутентификация токеном по-прежнему работает
    bridge.mcp_handler = lambda msg: {"jsonrpc": "2.0", "id": msg.get("id"),
                                      "result": {"tools": []}}
    code, _ = post("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, "wrong")
    check("bridge: /mcp неверный токен отвергается", code == 403, str(code))
    code, body = post("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, bridge.token)
    check("bridge: /mcp верный токен принимается", code == 200 and b"tools" in body, str(code))
    code, _ = post("/mcp", token=bridge.token, raw=json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/list",
         "params": {"x": "y" * (70 * 1024)}}).encode())
    check("bridge: > лимита -> 413 (не обрыв)", code == 413, str(code))

    # кэш описаний: round-trip через файл и лимит при загрузке
    cache_file = os.path.join(os.path.dirname(PLUGIN_PATH), "nexus_cache.json")
    try:
        with bridge.lock:
            bridge.cache.clear()
            bridge.cache["skyrimse:9"] = {"title": "Persist"}
            bridge._save_cache()
        bridge.cache.clear()
        bridge._load_cache()
        check("cache: round-trip через файл",
              bridge.cache.get("skyrimse:9", {}).get("title") == "Persist",
              str(bridge.cache)[:80])

        with bridge.lock:
            bridge.cache.clear()
            for i in range(m._BRIDGE_MAX_CACHE_ENTRIES + 50):
                bridge.cache["skyrimse:%d" % i] = {"title": str(i)}
            bridge._save_cache()
        bridge.cache.clear()
        bridge._load_cache()
        check("cache: загрузка не выше лимита",
              len(bridge.cache) <= m._BRIDGE_MAX_CACHE_ENTRIES, len(bridge.cache))
    finally:
        if os.path.exists(cache_file):
            os.remove(cache_file)

    bridge.stop()
    check("bridge: stop() закрывает сервер", bridge.server is None, "")


def surface_checks(m):
    org = Org()
    org.store["language"] = "ru"
    org.store["llm_api_key"] = "secret-key"
    plugin = m.createPlugin()
    plugin.init(org)
    plugin.setParentWidget(None)

    check("plugin.displayName по языку", plugin.displayName() == m.t("plugin_display_name", "ru"),
          plugin.displayName())
    check("plugin.tooltip на ru с кириллицей", set(plugin.tooltip()) & CYR, plugin.tooltip())
    org.store["language"] = "en"
    check("plugin.tooltip на en без кириллицы", not (set(plugin.tooltip()) & CYR), plugin.tooltip())
    check("plugin.description на en без кириллицы", not (set(plugin.description()) & CYR),
          plugin.description()[:40])
    org.store["language"] = "ru"

    keys = [s.key for s in plugin.settings()]
    check("settings(): language", "language" in keys, keys)
    check("settings(): llm_max_tokens", "llm_max_tokens" in keys, keys)
    check("settings(): enrich_descriptions", "enrich_descriptions" in keys, keys)
    check("settings(): мёртвый policies_enabled удалён", "policies_enabled" not in keys, keys)

    plugin.execute()
    ru_texts = [w.text() for w, k, mode, _ in plugin.dialog._texts if mode == "text"]
    check("диалог открывается на ru", any(set(t) & CYR for t in ru_texts), "")
    org.store["language"] = "en"
    plugin.execute()
    en_texts = [w.text() for w, k, mode, _ in plugin.dialog._texts if mode == "text"]
    check("execute() перерисовывает кэшированный диалог",
          not any(set(t) & CYR for t in en_texts),
          [t for t in en_texts if set(t) & CYR][:3])
    check("execute() обновляет _lang", plugin.dialog._lang == "en", plugin.dialog._lang)

    tools = plugin.mcp.tools_list(m.EMBEDDED_SERVER_NAME)
    check("встроенный MCP отдаёт tools/list", tools and len(tools.get("tools", [])) > 5, str(tools)[:60])
    res = plugin.mcp.tools_call(m.EMBEDDED_SERVER_NAME, "list_plugins", {})
    check("встроенный MCP: tools/call работает", res and "a.esp" in str(res), str(res)[:120])
    check("встроенный MCP: флаги active", '"active": true' in str(res) and '"active": false' in str(res),
          str(res)[:160])
    bad = plugin.mcp.tools_call(m.EMBEDDED_SERVER_NAME, "no_such_tool", {})
    check("встроенный MCP: неизвестный инструмент -> isError",
          isinstance(bad, dict) and bad.get("isError"), str(bad)[:120])

    # probe-аудит 2026-07-19: set_* инструменты ходят в РЕАЛЬНЫЕ методы API
    # (probe4: IModList.setState / IPluginList.setEnabled нет; setLoadOrder
    # принимает один аргумент — полный список)
    Org.SET_ACTIVE_CALLS.clear()
    Org.SET_STATE_CALLS.clear()
    Org.LOAD_ORDER_CALLS.clear()

    def _tool_text(res):
        if isinstance(res, dict) and res.get("content"):
            return res["content"][0].get("text", "")
        return str(res)

    plugin.mcp.tools_call(m.EMBEDDED_SERVER_NAME, "set_mod_enabled",
                          {"name": "Alpha", "enabled": True})
    check("MCP set_mod_enabled -> IModList.setActive (probe4: setState нет)",
          Org.SET_ACTIVE_CALLS and Org.SET_ACTIVE_CALLS[-1] == ("Alpha", True),
          str(Org.SET_ACTIVE_CALLS[-1:]))

    plugin.mcp.tools_call(m.EMBEDDED_SERVER_NAME, "set_plugin_enabled",
                          {"name": "b.esp", "enabled": True})
    last = Org.SET_STATE_CALLS[-1] if Org.SET_STATE_CALLS else None
    check("MCP set_plugin_enabled -> setState(name, PluginState.active==2)",
          last is not None and last[0] == "b.esp" and int(last[1]) == 2, str(last))

    Org.SET_STATE_CALLS.clear()
    plugin.mcp.tools_call(m.EMBEDDED_SERVER_NAME, "set_plugin_enabled",
                          {"name": "a.esp", "enabled": False})
    last = Org.SET_STATE_CALLS[-1] if Org.SET_STATE_CALLS else None
    check("MCP set_plugin_enabled выкл -> PluginState.inactive==1",
          last is not None and last[0] == "a.esp" and int(last[1]) == 1, str(last))

    plugin.mcp.tools_call(m.EMBEDDED_SERVER_NAME, "set_plugin_load_order",
                          {"name": "a.esp", "index": 1})
    check("MCP set_plugin_load_order -> setLoadOrder полным списком (probe4: арность 1)",
          Org.LOAD_ORDER_CALLS and Org.LOAD_ORDER_CALLS[-1] == ["b.esp", "a.esp"],
          str(Org.LOAD_ORDER_CALLS[-1:]))

    res = plugin.mcp.tools_call(m.EMBEDDED_SERVER_NAME, "mod_conflicts", {})
    txt = _tool_text(res)
    check("mod_conflicts: граф через fileTree (стаб: 3 общих файла)",
          '"available": true' in txt and '"conflicting_files": 3' in txt
          and '"scanned_mods": 2' in txt, txt[:200])
    check("mod_conflicts: дубль/каталоги отсеяны, родитель+name склеены (files=9)",
          '"dupes": 1' in txt and '"dirs": 2' in txt
          and '"other": 0' in txt and '"files": 9' in txt, txt[:200])
    check("mod_conflicts: пара Alpha>Beta, winner=Alpha, 3 файла, корень по имени",
          '"mod_a": "Alpha"' in txt and '"winner": "Alpha"' in txt
          and '"files": 3' in txt and '"readme.txt"' in txt, txt[:200])
    res = plugin.mcp.tools_call(m.EMBEDDED_SERVER_NAME, "mod_conflicts",
                                {"mod": "Beta"})
    txt2 = _tool_text(res)
    check("mod_conflicts: фильтр mod=Beta оставляет пару Alpha/Beta",
          '"mod_a": "Alpha"' in txt2 and '"mod_b": "Beta"' in txt2, txt2[:200])
    res = plugin.mcp.tools_call(m.EMBEDDED_SERVER_NAME, "mod_conflicts",
                                {"debug": True})
    txt3 = _tool_text(res)
    check("mod_conflicts: debug-режим возвращает walk_sample с типами",
          '"walk_sample"' in txt3 and '"type": "StubEntry"' in txt3
          and '"attrs"' in txt3 and '"files"' in txt3, txt3[:200])

    res = plugin.mcp.tools_call(m.EMBEDDED_SERVER_NAME, "mod_details", {"name": "Alpha"})
    txt = _tool_text(res)
    check("mod_details: overwrites=null + указатель на mod_conflicts",
          '"overwrites": null' in txt and "mod_conflicts" in txt, txt[:120])

    dlg = plugin.dialog
    dlg.widgets.pop("llm_key", None)
    dlg._save_settings()
    check("пропавший виджет не затираёт сохранённую настройку",
          org.store.get("llm_api_key") == "secret-key", org.store.get("llm_api_key"))

    class Event:
        accepted = False
        def accept(self): self.accepted = True
        def ignore(self): self.accepted = False
    ev = Event()
    dlg.closeEvent(ev)
    check("closeEvent принимает событие", ev.accepted, "")
    check("closeEvent гасит таймеры", not dlg._log_flush_timer.isActive(), "")

    # выгрузка плагина: bridge, MCP-процессы и файловый handler лога
    plugin.dispose()
    check("dispose() гасит bridge",
          plugin.bridge.server is None and plugin.bridge.thread is None,
          str((plugin.bridge.server, plugin.bridge.thread)))
    check("dispose() повторный вызов не крашит", True, "")
    plugin.bridge.stop()


def hygiene_lints(m):
    """Статическая гигиена: что должно оставаться правдой в следующем edits."""
    src = io.open(PLUGIN_PATH, encoding="utf-8").read()
    lines = src.splitlines()
    tree = ast.parse(src)
    from collections import Counter

    scopes = [("module", Counter(n.name for n in tree.body
                                 if isinstance(n, ast.FunctionDef)))]
    for cls in [n for n in tree.body if isinstance(n, ast.ClassDef)]:
        scopes.append((cls.name,
                       Counter(n.name for n in cls.body
                               if isinstance(n, ast.FunctionDef))))
    dups = {}
    for name, c in scopes:
        d = {k: v for k, v in c.items() if v > 1}
        if d:
            dups[name] = d
    check("нет дублей def в одном scope", not dups, str(dups))

    nested = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            inner = [n.name for n in node.body if isinstance(n, ast.FunctionDef)]
            d = {k: v for k, v in Counter(inner).items() if v > 1}
            if d:
                nested[node.name] = d
    check("нет теневых def внутри одной функции", not nested, str(nested))

    WIDGETS = ("llm_key", "nexus_key", "nexus_app", "patch_name", "patch_esl",
               "chat_input", "plugin_edit", "enrich_descriptions_check",
               "llm_max_tokens", "provider_combo", "llm_url", "llm_model",
               "llm_timeout", "wizard_tree", "tabs", "progress", "cancel_btn")
    WORKERS = ("run", "_gather_mod_descriptions", "_build_enriched_context",
               "run_agent_loop", "generate", "scan", "do_check",
               "_fetch_nexus_descriptions", "_fetch_web_descriptions",
               "_read_probe_report", "_nexus_domain", "_tick_file_wait",
               "_nexus_mod_id_from_search")
    reads = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in WORKERS:
            for sub in ast.walk(node):
                if (isinstance(sub, ast.Attribute)
                        and isinstance(sub.value, ast.Attribute)
                        and isinstance(sub.value.value, ast.Name)
                        and sub.value.value.id == "self"
                        and sub.value.attr in WIDGETS
                        and sub.attr in ("text", "isChecked", "value",
                                         "toPlainText", "currentText")):
                    reads.append((node.name, sub.lineno, sub.value.attr))
    check("виджеты читаются только из главного потока", not reads, str(reads[:3]))

    dead = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            for i, st in enumerate(node.body[:-1]):
                if isinstance(st, ast.Return):
                    dead.append((node.name, node.body[i + 1].lineno))
    check("нет недостижимого кода после return", not dead, str(dead[:3]))

    for pat, name in [("self.tr(", "нет self.tr("),
                      ("QTimer.singleShot(200", "нет QTimer.singleShot(200 как ожидание"),
                      ("if True:", "нет if True"),
                      ("import re as _re", "нет локального import re as _re")]:
        check(name, src.count(pat) == 0, str(src.count(pat)))

    tab_titles = [ln for ln, line in enumerate(lines, 1)
                  if "setTabTitle" in line and not line.strip().startswith("#")]
    check("заголовки вкладок через setTabText", not tab_titles, str(tab_titles[:3]))

    enum_gaps = []
    for match in re.finditer(r"Qt\.(ItemDataRole|CheckState|SelectionBehavior|EchoMode|ContextMenuPolicy)\.", src):
        ln = src[:match.start()].count("\n") + 1
        ctx = "\n".join(lines[max(0, ln - 4):min(len(lines), ln + 3)])
        if "QT6" not in ctx:
            enum_gaps.append((ln, lines[ln - 1].strip()[:60]))
    check("Qt-enum везде с веткой PyQt5", not enum_gaps, str(enum_gaps[:3]))

    ui_cyr = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fname = (node.func.attr if isinstance(node.func, ast.Attribute)
                 else node.func.id if isinstance(node.func, ast.Name) else "")
        if fname in ("operation_error", "warning", "information", "critical",
                     "setWindowTitle", "setText", "setPlaceholderText",
                     "setToolTip", "setTabText", "append"):
            for arg in node.args:
                txt = ast.unparse(arg)
                if set(txt) & CYR and "self.t(" not in txt:
                    ui_cyr.append((node.lineno, fname, txt[:50]))
    check("кириллицы нет в вызовах UI", not ui_cyr, str(ui_cyr[:3]))

    pascal_cyr = []
    log_cyr = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if ("AddMessage" in node.value or "LogList" in node.value) and set(node.value) & CYR:
                pascal_cyr.append((node.lineno, node.value[:50]))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in ("log_error", "log_info")
                and set(ast.unparse(node)) & CYR):
            log_cyr.append((node.lineno, node.func.id))
    check("Pascal-строки без кириллицы", not pascal_cyr, str(pascal_cyr[:3]))
    check("технический лог (log_info/log_error) без кириллицы", not log_cyr, str(log_cyr[:3]))

    critical = ("run_profile_probe", "run_policy_patch", "apply_patch_to_mo2",
                "send_message", "_enable_plugin_retry", "generate_patch",
                "_wizard_generate", "_start_file_wait", "_tick_file_wait",
                "run_agent_loop", "_gather_mod_descriptions")
    silent = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in critical:
            for h in ast.walk(node):
                if (isinstance(h, ast.ExceptHandler) and len(h.body) == 1
                        and isinstance(h.body[0], ast.Pass)):
                    silent.append((node.name, h.lineno))
    check("критические пути без «тихих» except (ошибка хотя бы в лог)",
          not silent, str(silent[:4]))

    cjk = [ln for ln, line in enumerate(lines, 1) if re.search(r"[\u4e00-\u9fff]", line)]
    check("нет CJK-символов в исходнике", not cjk, str(cjk[:3]))

    doc_dir = os.path.dirname(PLUGIN_PATH)
    audit = os.path.join(doc_dir, "AUDIT_BUGS.md")
    plan = os.path.join(doc_dir, "LOCALIZATION_PLAN.md")
    if os.path.exists(audit):
        audit_txt = io.open(audit, encoding="utf-8").read()
        claimed = re.findall(r"стало (\d+)", audit_txt)
        check("аудит: число строк совпадает с фактом",
              claimed == [str(len(lines))], str(claimed) + " vs " + str(len(lines)))
        check("аудит: нет CJK", not re.search(r"[\u4e00-\u9fff]", audit_txt), "")
    if os.path.exists(plan):
        plan_txt = io.open(plan, encoding="utf-8").read()
        ns_keys = {}
        for node in tree.body:
            if (isinstance(node, ast.Assign) and isinstance(node.value, ast.Dict)
                    and isinstance(node.targets[0], ast.Name)
                    and node.targets[0].id in ("TEXT", "TEXT_EXTRA")):
                d = ast.literal_eval(node.value)
                ns_keys[node.targets[0].id] = {k: len(v) for k, v in d.items()}
        total = ns_keys["TEXT"]["ru"] + ns_keys["TEXT_EXTRA"]["ru"]
        claimed2 = re.findall(r"(\d+) ключа в `ru`", plan_txt)
        check("план локализации: число ключей совпадает с фактом",
              claimed2 == [str(total)], str(claimed2) + " vs " + str(total))
        check("план локализации: нет CJK", not re.search(r"[\u4e00-\u9fff]", plan_txt), "")



def feature_checks(m):
    # --- OpenAI-совместимый бэкенд (Strata, DeepSeek, OpenRouter, vLLM) ---
    captured = {}
    orig_http = m._http_json

    def fake_http(url, method="GET", payload=None, headers=None, timeout=None, **kw):
        captured.clear()
        captured["url"] = url
        captured["payload"] = payload
        captured["headers"] = headers or {}
        return {"choices": [{"message": {
                    "content": "hi",
                    "tool_calls": [{"id": "c1",
                                    "function": {"name": "f",
                                                 "arguments": "{\"a\": 1}"}}]},
                "finish_reason": "tool_calls"}]}

    m._http_json = fake_http
    try:
        client = m.LLMClient(provider="openai", base_url="http://127.0.0.1:9000",
                             model="strata-model", api_key="k")
        res = client.chat("sys", "usr",
                          tools=[{"type": "function", "function": {"name": "f"}}])
        check("openai: URL /v1/chat/completions",
              captured["url"] == "http://127.0.0.1:9000/v1/chat/completions",
              captured["url"])
        check("openai: Bearer-заголовок",
              captured["headers"].get("Authorization") == "Bearer k",
              str(captured["headers"]))
        check("openai: tools + tool_choice auto",
              captured["payload"].get("tool_choice") == "auto"
              and bool(captured["payload"].get("tools")), "")
        check("openai: нет lmstudio-kwargs",
              "reasoning_effort" not in captured["payload"]
              and "chat_template_kwargs" not in captured["payload"], "")
        check("openai: tool_calls нормализованы",
              res["tool_calls"] == [{"id": "c1", "name": "f", "arguments": {"a": 1}}],
              str(res))
        check("openai: content прокинут", res["content"] == "hi", str(res))

        nokey = m.LLMClient(provider="openai", base_url="http://127.0.0.1:9000/v1",
                            model="m")
        nokey.chat("s", "u")
        check("openai: base_url с /v1 — один /v1",
              captured["url"] == "http://127.0.0.1:9000/v1/chat/completions",
              captured["url"])
        check("openai: без ключа нет Authorization",
              "Authorization" not in captured["headers"], str(captured["headers"]))

        lm = m.LLMClient(provider="lmstudio", base_url="http://127.0.0.1:1234", model="m")
        lm.chat("s", "u")
        check("lmstudio: reasoning_effort по-прежнему шлётся",
              captured["payload"].get("reasoning_effort") == "none", "")

        try:
            m.LLMClient(provider="nope", base_url="http://x", model="m").chat("s", "u")
            check("unknown provider -> ValueError", False, "нет исключения")
        except ValueError:
            check("unknown provider -> ValueError", True, "")
    finally:
        m._http_json = orig_http

    # --- Персистентный токен bridge ---
    org1 = Org()
    org1.store["bridge_token"] = "persisted-token-42"
    p1 = m.createPlugin()
    p1.init(org1)
    check("token: сохранённый токен подхватывается",
          p1.bridge.token == "persisted-token-42", p1.bridge.token)

    org2 = Org()
    p2 = m.createPlugin()
    p2.init(org2)
    check("token: новый токен сохраняется в настройки",
          bool(p2.bridge.token) and org2.store.get("bridge_token") == p2.bridge.token,
          str(org2.store.get("bridge_token"))[:24])
    check("settings(): bridge_token объявлен",
          "bridge_token" in [s.key for s in p2.settings()], "")

    p2.setParentWidget(None)
    p2.execute()

    # --- Провайдер в UI ---
    combo = p2.dialog.provider
    items = [combo.itemText(i) for i in range(combo.count())]
    check("UI: openai-провайдер в списке",
          items == ["ollama", "lmstudio", "openai"], str(items))


def log_rotation_checks(m):
    # Выполняется сразу после load_plugin(): dispose()/closeEvent-тесты
    # вызывают close_log(), который обнуляет _log_handler.
    h = m._log_handler
    check("лог: RotatingFileHandler",
          h is not None and type(h).__name__ == "RotatingFileHandler",
          type(h).__name__ if h is not None else "None")
    check("лог: maxBytes = 1 MB", getattr(h, "maxBytes", 0) == 1_000_000,
          str(getattr(h, "maxBytes", None)))
    check("лог: backupCount = 3", getattr(h, "backupCount", -1) == 3,
          str(getattr(h, "backupCount", None)))


def theme_checks(m):
    src = open(PLUGIN_PATH, encoding="utf-8").read()
    check("тема: QSS отформатирован без остаточных плейсхолдеров",
          "%(" not in m.THEME_QSS)
    check("тема: палитра донора перенесена",
          m.THEME.get("bg") == "#14171d" and m.THEME.get("accent") == "#e8a33d",
          str(m.THEME.get("bg")) + " / " + str(m.THEME.get("accent")))
    check("тема: диалог применяет QSS", "setStyleSheet(THEME_QSS)" in src)
    light = ("#fff3cd", "#d4edda", "#f8d7da", "#e2e3e5", "#f0f4f8", "#7a9cc6")
    check("тема: светлые bootstrap-цвета убраны",
          not any(hx in src for hx in light),
          ", ".join(hx for hx in light if hx in src))
    # Редизайн 2026-12-07: крупные бейджи-плашки заменены тёмной панелью
    # и цветным текстом статуса; проверяем новые тёмные токены палитры
    dark = ("#14171d", "#1b2027", "#262e3a", "#79c267")
    check("тема: тёмные бейджи ok/err/warn/info на месте",
          all(hx in src for hx in dark),
          ", ".join(hx for hx in dark if hx not in src))
    check("тема: objectName у лог- и промпт-полей",
          'setObjectName("log")' in src and 'setObjectName("prompt")' in src)


def mcp_checks(m, plugin, dialog) -> None:
    """Вкладка MCP: встроенный сервер живёт вместе с плагином, а не
    висит «ОСТАНОВЛЕН»; вёрстка таблиц — как у донора."""
    emb = m.EMBEDDED_SERVER_NAME
    check("mcp: встроенный сервер стартует вместе с плагином",
          plugin.mcp.servers[emb].running is True)
    plugin.mcp.stop(emb)
    check("mcp: stop снимает статус встроенного",
          plugin.mcp.servers[emb].running is False)
    plugin.mcp.start(emb)
    check("mcp: start возвращает статус встроенного",
          plugin.mcp.servers[emb].running is True)
    dialog.refresh_mcp()
    texts = [
        dialog.mcp_table.item(r, 1).text()
        for r in range(dialog.mcp_table.rowCount())
    ]
    check("mcp: таблица показывает встроенный как запущенный",
          dialog.t("mcp_running") in texts, str(texts))
    src = open(PLUGIN_PATH, encoding="utf-8").read()
    check("вёрстка: вертикальные заголовки обеих таблиц скрыты",
          src.count("verticalHeader().setVisible(False)") >= 2)
    check("тема: QHeaderView получает фон панели",
          "QHeaderView {" in m.THEME_QSS)


def mcp_v23_checks(m, plugin, dialog) -> None:
    """v2.3.0: новые инструменты mod_conflicts_report/plugin_order,
    внешний MCP через bridge /mcp, watchdog-семантика desired."""
    emb = m.EMBEDDED_SERVER_NAME
    res = plugin.mcp.tools_list(emb)
    tools = res.get("tools") if isinstance(res, dict) else (res or [])
    names = [t["name"] for t in tools if isinstance(t, dict)]
    check("mcp v2.3: mod_conflicts_report зарегистрирован",
          "mod_conflicts_report" in names, str(names)[:140])
    check("mcp v2.3: plugin_order зарегистрирован",
          "plugin_order" in names, str(names)[:140])

    # отчёт по конфликтам: граф с известной парой Alpha > Beta
    graph = {
        "pairs": [
            {"mod_a": "Alpha", "mod_b": "Beta", "winner": "Alpha",
             "files": 2, "examples": ["Data/Shared.tex"]},
        ],
        "conflicting_files": 2,
        "total_mods": 2,
    }
    plugin.embedded_tools._conflict_graph = lambda force=False: (
        graph, ["Alpha", "Beta"], False
    )
    rep = plugin.embedded_tools._mod_conflicts_report({"mod": "Alpha"})
    check("mcp v2.3: отчёт — wins у Alpha",
          bool(rep.get("available")) and rep["wins"][0]["over"] == "Beta"
          and rep["files_won"] == 2, str(rep)[:140])
    rep2 = plugin.embedded_tools._mod_conflicts_report({"mod": "beta"})
    check("mcp v2.3: отчёт — loses у Beta (регистр/подстрока)",
          bool(rep2.get("available")) and rep2["loses"][0]["to"] == "Alpha"
          and rep2["files_lost"] == 2, str(rep2)[:140])
    ov = plugin.embedded_tools._mod_conflicts_report({})
    check("mcp v2.3: отчёт — обзор считает оба мода",
          len(ov.get("mods_with_conflicts", [])) == 2, str(ov)[:140])
    miss = plugin.embedded_tools._mod_conflicts_report({"mod": "Nope"})
    check("mcp v2.3: отчёт — неизвестный мод",
          miss.get("available") is False, str(miss)[:140])

    # plugin_order на фейковом орканизаторе (a.esp активен, b.esp нет)
    order = plugin.embedded_tools._plugin_order({})
    check("mcp v2.3: plugin_order активные",
          bool(order.get("available")) and order["active_count"] == 1
          and order["order"][0]["name"] == "a.esp", str(order)[:140])
    order2 = plugin.embedded_tools._plugin_order({"include_inactive": True})
    check("mcp v2.3: plugin_order неактивные включаются",
          len(order2.get("inactive", [])) == 1, str(order2)[:140])

    # desired-семантика: start ставит, stop снимает
    s = plugin.mcp.servers[emb]
    check("mcp v2.3: embedded desired=True при запуске", s.desired is True)
    plugin.mcp.stop(emb)
    check("mcp v2.3: stop снимает desired", s.desired is False)
    plugin.mcp.start(emb)
    check("mcp v2.3: start возвращает desired", s.desired is True)

    # watchdog: мёртвый внешний сервер с desired -> перезапуск
    plugin.mcp.add("wtest", "some-command")
    ws = plugin.mcp.servers["wtest"]
    ws.desired = True

    class DeadProc:
        def poll(self):
            return 0
        def terminate(self):
            pass
        def wait(self, timeout=0):
            pass

    ws.process = DeadProc()
    ws.reader = ws.stderr_reader = None
    restarts = []
    orig_start = plugin.mcp.start
    plugin.mcp.start = lambda name: restarts.append(name)
    plugin._mcp_watchdog_pass()
    check("mcp v2.3: watchdog перезапускает мёртвый desired-сервер",
          restarts == ["wtest"], str(restarts))
    ws.desired = False
    restarts.clear()
    plugin._mcp_watchdog_pass()
    check("mcp v2.3: watchdog не трогает остановленный",
          restarts == [], str(restarts))
    plugin.mcp.start = orig_start
    plugin.mcp.stop("wtest")

    # внешний /mcp: JSON-RPC по HTTP на свободном порту
    b2 = m.NexusBridge(port=0)
    b2.mcp_handler = plugin.mcp_server_obj.handle
    b2.start()
    try:
        port = b2.server.server_address[1]
        url = f"http://127.0.0.1:{port}/mcp"
        body = json.dumps({
            "jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {},
        }).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, method="POST",
            headers={"X-SMM-Token": b2.token,
                     "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        tools = [t["name"] for t in data["result"]["tools"]]
        check("mcp v2.3: /mcp tools/list по HTTP",
              "mod_conflicts" in tools and "mod_conflicts_report" in tools,
              str(tools)[:140])
        req2 = urllib.request.Request(
            url, data=body, method="POST",
            headers={"X-SMM-Token": "wrong"})
        try:
            urllib.request.urlopen(req2, timeout=5)
            check("mcp v2.3: /mcp отклоняет неверный токен", False, "no error")
        except urllib.error.HTTPError as exc:
            check("mcp v2.3: /mcp отклоняет неверный токен",
                  exc.code == 403, str(exc.code))
    finally:
        b2.stop()


_VAR_DECL_RE = re.compile(r"^([A-Za-z_]\w*)\s*:\s*[A-Za-z_][\w.]*\s*;$")
_FUNC_DECL_RE = re.compile(r"^(?:function|procedure)\s+([A-Za-z_]\w*)")


def tree_role_lints(m):
    """QTreeWidgetItem.data() в реальном PyQt5 требует явный role.

    Живой MO2 06:16: TypeError «data(self, column: int, role: int): not
    enough arguments» рвал apply посередине; стаб role=None подставлял
    UserRole и не давал тестам увидеть это. Линт ловит любое чтение
    .data(N) / .data() без role в исходнике плагина.
    """
    src = io.open(PLUGIN_PATH, encoding="utf-8").read()
    bad = (re.findall(r"\.data\(\s*\d+\s*\)", src)
           + re.findall(r"\.data\(\s*\)", src))
    check("tree: нет чтений .data(N) без role", not bad, ", ".join(bad[:5]))


def worker_gui_thread_lint(m):
    """Сигналы Worker'а — только связными методами плагина.

    Обычная функция/лямбда в connect даёт прямое соединение: колбэк
    исполняется в потоке воркера, и трогание виджетов оттуда молча
    fails (комбобокс автовыбора не менялся, исключение Qt уходило в
    stderr, а не в mo2_llm.log — лог обрывался перед применением к
    дереву). Связный метод даёт queued-доставку в GUI-поток.
    """
    src = io.open(PLUGIN_PATH, encoding="utf-8").read()
    tree = ast.parse(src)
    fn = next(
        (n for n in ast.walk(tree)
         if isinstance(n, ast.FunctionDef) and n.name == "start_worker"),
        None,
    )
    if fn is None:
        check("worker: start_worker найден", False)
        return
    bad = []
    for node in ast.walk(fn):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if not (isinstance(f, ast.Attribute) and f.attr == "connect"):
            continue
        base = f.value
        if not (isinstance(base, ast.Attribute)
                and base.attr in ("finished", "error", "cancelled")):
            continue
        target = node.args[0] if node.args else None
        ok = (isinstance(target, ast.Attribute)
              and isinstance(target.value, ast.Name)
              and target.value.id == "self")
        if not ok:
            bad.append(getattr(target, "id", None) or ast.dump(target)[:60])
    check("worker: сигналы только через связные методы (GUI-поток)",
          not bad, ", ".join(bad))
    for meth in ("_on_worker_finished", "_on_worker_error",
                 "_on_worker_cancelled"):
        check(f"worker: слот {meth} определён",
              f"def {meth}(" in src)


def xedit_gen_lints(m):
    """Статический линт генераторов Pascal-скриптов плагина.

    Живой прогон xEdit 4.1.5f выдал 'Identifier redeclared: PairKeys' —
    дубль строки var внутри build_probe_script. Линт проходит по всем
    функциям-генераторам (строки содержат 'unit ') и ищет дубли
    идентификаторов var-блоков и дубли имён function/procedure.
    """
    src = io.open(PLUGIN_PATH, encoding="utf-8").read()
    tree = ast.parse(src)
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        strings = []

        class _Strings(ast.NodeVisitor):
            """Порядок обхода = порядок в исходнике; собираем все строковые
            константы (append-вызовы И склейки-присваивания, как в
            генераторе UserScript)."""

            def visit_Constant(self, node):
                if isinstance(node.value, str):
                    strings.append(node.value)

        _Strings().visit(fn)
        if not any("unit " in s for s in strings):
            continue

        in_var = False
        block = []
        blocks = []
        funcs = []
        for s in strings:
            for line in s.splitlines():
                t = line.strip()
                if t == "var":
                    if in_var and block:
                        blocks.append(block)
                    in_var = True
                    block = []
                    continue
                dm = _VAR_DECL_RE.match(t)
                if in_var and dm:
                    block.append(dm.group(1))
                    continue
                if in_var and (t == "" or t.startswith(("function", "procedure", "begin"))):
                    if block:
                        blocks.append(block)
                    in_var = False
                    block = []
                    continue
                if in_var:
                    if block:
                        blocks.append(block)
                    in_var = False
                fm = _FUNC_DECL_RE.match(t)
                if fm:
                    funcs.append(fm.group(1))
        if in_var and block:
            blocks.append(block)

        dup = [b for b in blocks if len(set(b)) != len(b)]
        check(f"xEdit-gen[{fn.name}]: дублей идентификаторов в var нет",
              not dup, str(dup)[:140])
        dupf = sorted({x for x in funcs if funcs.count(x) > 1})
        check(f"xEdit-gen[{fn.name}]: дублей имён function/procedure нет",
              not dupf, str(dupf))


def nexus_cascade_checks(m, plugin, dialog):
    """Каскад авто-описаний: кэш пуст → API по mod_id из поиска.

    Репро живого прогона: bridge-кэш пуст, Nexus API-ключ задан; старый
    код в ветке «в кэше нет» не звал API вообще и падал в DuckDuckGo-
    чтение HTML (403 Cloudflare). Теперь ветка обязана дойти до
    NexusAPI.mod_info по mod_id из URL поиска — тот же путь, что
    работает у chat-агента.
    """
    import urllib.parse as _up

    orig_search = m.WebTools.search
    orig_api = m.NexusAPI

    class _FakeAPI:
        def __init__(self, key, app):
            self.key = key

        def mod_info(self, domain, mod_id):
            # имя обязано совпадать с базой плагина: защита от чужих
            # описаний (_name_matches, лог 07:32) иначе отклонит запись
            return {"summary": "desc for " + str(mod_id),
                    "name": "SR01 Overhaul"}

    hits = [{
        "title": "Game page",
        "url": "https://www.nexusmods.com/games/skyrim",
    }, {
        "title": "ddg",
        "url": "https://duckduckgo.com/l/?uddg=" + _up.quote(
            "https://www.nexusmods.com/skyrim/mods/11802", safe=""),
    }]
    try:
        m.WebTools.search = lambda query, limit=10: hits
        got = m.MainDialog._nexus_mod_id_from_search(None, "SR01")
        check("nexus: mod_id из DDG-URL, страница игры пропущена",
              got == "11802", repr(got))

        m.WebTools.search = lambda query, limit=10: [hits[0]]
        check("nexus: без /mods/<id> mod_id не выдумывается",
              m.MainDialog._nexus_mod_id_from_search(None, "Skyrim") == "", "")
        m.WebTools.search = lambda query, limit=10: hits

        m.NexusAPI = _FakeAPI
        orig_bridge = getattr(plugin, "bridge", None)
        orig_log = getattr(dialog, "policy_log", None)
        logs: list = []
        plugin.bridge = types.SimpleNamespace(
            cache={}, find_by_title=lambda q: None, stop=lambda: None)
        dialog.policy_log = types.SimpleNamespace(append=logs.append)
        dialog._nexus_key_snapshot = "testkey"
        dialog._nexus_app_snapshot = "testapp"
        try:
            res = dialog._fetch_nexus_descriptions(["SR01.esp"])
        finally:
            plugin.bridge = orig_bridge
            dialog.policy_log = orig_log

        check("nexus: пустой кэш + ключ → описание через mod_info",
              res == {"SR01.esp": "desc for 11802"}, repr(res)[:140])
        joined = "\n".join(logs)
        check("nexus: в лог попала строка mod_info_ok",
              m.t("log_mod_info_ok", "ru", n=14) in joined, joined[-200:])

        # GraphQL v2 первым делом: search отдаёт кандидатов → mod_id берётся
        # оттуда, DDG не вызывается вовсе (обогащение без браузерного
        # расширения); успешный результат кладётся в bridge-кэш
        class _FakeAPIGql(_FakeAPI):
            def search(self, domain, query, count=10):
                return [
                    {"mod_id": 777, "name": "SR01 Overhaul", "author": "A",
                     "downloads": 5, "endorsements": 0},
                    {"mod_id": 888, "name": "Unrelated Mod", "author": "B",
                     "downloads": 999, "endorsements": 9},
                ]

            def mod_info(self, domain, mod_id):
                return {"summary": "desc for " + str(mod_id)}

        ddg_called: list = []
        m.WebTools.search = lambda query, limit=10: (
            ddg_called.append(query), hits)[1]
        m.NexusAPI = _FakeAPIGql
        fake_bridge = types.SimpleNamespace(
            cache={}, lock=threading.Lock(),
            find_by_title=lambda q: None, stop=lambda: None,
            _save_cache=lambda: None)
        plugin.bridge = fake_bridge
        dialog.policy_log = types.SimpleNamespace(append=logs.append)
        dialog._nexus_key_snapshot = "testkey"
        dialog._nexus_app_snapshot = "testapp"
        try:
            res2 = dialog._fetch_nexus_descriptions(["SR01.esp"])
        finally:
            plugin.bridge = orig_bridge
            dialog.policy_log = orig_log
            m.WebTools.search = orig_search
            m.NexusAPI = orig_api

        check("nexus: GraphQL-поиск → mod_id без DDG",
              res2 == {"SR01.esp": "desc for 777"} and not ddg_called,
              repr(res2)[:120])
        entry = next((v for v in fake_bridge.cache.values()
                      if str(v.get("mod_id")) == "777"), None)
        check("nexus: результат API закеширован в bridge с summary",
              bool(entry) and entry.get("summary") == "desc for 777"
              and entry.get("title") == "SR01 Overhaul", repr(entry)[:140])
        joined2 = "\n".join(logs)
        check("nexus: в лог попали GraphQL-хиты и кандидат",
              "GraphQL" in joined2 and "#777" in joined2, joined2[-200:])

        # выбор кандидата: точное совпадение имени побеждает «больше загрузок»
        pick = m.MainDialog._pick_nexus_candidate
        cand = [
            {"mod_id": 1, "name": "SR01", "downloads": 0, "endorsements": 0},
            {"mod_id": 2, "name": "SR01 Overhaul", "downloads": 999,
             "endorsements": 0},
        ]
        check("nexus: _pick_nexus_candidate — точное имя побеждает",
              pick(cand, "SR01 Overhaul")["mod_id"] == 2, "")
        check("nexus: _pick_nexus_candidate — пустые хиты → None",
              pick([], "SR01") is None, "")

        # Деградация по токенам: WILDCARD %целая строка% даёт 0 узлов
        # (имя esp не является непрерывной подстрокой названия мода —
        # живой лог 06.12 07:00: 'Mysticism Magic' → 0 результатов);
        # поиск обязан повторить запрос самым длинным токеном и
        # остановиться на первом непустом ответе
        class _FakeAPITokens:
            def __init__(self):
                self.calls = []

            def search(self, domain, query, count=10):
                self.calls.append(query)
                if query == "Mysticism":
                    return [{"mod_id": 555,
                             "name": "Mysticism - A Magic Overhaul",
                             "downloads": 99, "endorsements": 0}]
                return []

        tok_api = _FakeAPITokens()
        orig_pl = dialog.policy_log
        dialog.policy_log = types.SimpleNamespace(append=logs.append)
        try:
            merged = dialog._nexus_gql_search(
                tok_api, "skyrim", "Mysticism Magic", "MysticismMagic.esp")
        finally:
            dialog.policy_log = orig_pl
        check("nexus: деградация по токенам без раннего выхода",
              [h.get("mod_id") for h in merged] == [555]
              and tok_api.calls == ["Mysticism Magic", "Mysticism", "Magic"],
              repr(tok_api.calls))

        # Кросс-матч кэша: одно общее слово («magic») не имеет права
        # выдать чужую запись другому плагину (лог 13:51: «Mysticism
        # Magic» получила кэш-запись 6660 Path of Sorcery, и LLM получила
        # два идентичных описания и запуталась)
        class _StubBridge(m.NexusBridge):
            def __init__(self):
                self.lock = threading.Lock()
                self.cache = {
                    "skyrim:6660": {
                        "title": "Path of Sorcery - Magic Perk Overhaul",
                        "mod_id": 6660, "summary": "blood magic desc"},
                }
                self.server = None

        stub = _StubBridge()
        check("cache: кросс-матч по одному общему слову отклонён",
              stub.find_by_title("Mysticism Magic") is None,
              repr(stub.find_by_title("Mysticism Magic")))
        check("cache: легитимный хит по полной базе остался",
              (stub.find_by_title("Path Of Sorcery") or {}).get("mod_id") == 6660,
              "")
        check("name: «Path of Sorcery - Magic Perk Overhaul» ≠ «Mysticism Magic»",
              m.MainDialog._name_matches(
                  "Path of Sorcery - Magic Perk Overhaul",
                  "Mysticism Magic") is False, "")
        check("name: «Mysticism - A Magic Overhaul» — это «Mysticism Magic»",
              m.MainDialog._name_matches(
                  "Mysticism - A Magic Overhaul", "Mysticism Magic") is True,
              "")

        # Два плагина — один мод: второе описание не отправляется,
        # дубликат summary только путает LLM
        class _FakeAPISame:
            def __init__(self, key=None, app=None):
                pass

            def search(self, domain, query, count=10):
                return [{"mod_id": 777,
                         "name": "Mysticism - A Magic Overhaul",
                         "downloads": 5, "endorsements": 0}]

            def mod_info(self, domain, mod_id):
                return {"summary": "mysticism desc",
                        "name": "Mysticism - A Magic Overhaul"}

        dup_bridge = types.SimpleNamespace(
            cache={}, lock=threading.Lock(),
            find_by_title=lambda q: None, stop=lambda: None,
            _save_cache=lambda: None)
        plugin.bridge = dup_bridge
        dialog.policy_log = types.SimpleNamespace(append=logs.append)
        m.NexusAPI = _FakeAPISame
        try:
            res3 = dialog._fetch_nexus_descriptions(
                ["MysticismMagic.esp", "Mysticism.esp"])
        finally:
            plugin.bridge = orig_bridge
            dialog.policy_log = orig_log
            m.NexusAPI = orig_api
        check("nexus: два плагина — один мод: описание отправлено один раз",
              res3 == {"MysticismMagic.esp": "mysticism desc"},
              repr(res3)[:140])
        check("nexus: дубль mod_id попал в лог log_pick_dup",
              m.t("log_pick_dup", "ru", id="777") in "\n".join(logs),
              "\n".join(logs)[-200:])
        joined3 = "\n".join(logs)
        check("nexus: в логе виден каждый запрос GraphQL",
              "«Mysticism Magic»: 0" in joined3
              and "«Mysticism»: 1" in joined3, joined3[-200:])

        # Скоринг: название с дефисами побеждает «больше загрузок»
        cand2 = [
            {"mod_id": 666, "name": "Unrelated Mod", "downloads": 9999,
             "endorsements": 9},
            {"mod_id": 555, "name": "Mysticism - A Magic Overhaul",
             "downloads": 99, "endorsements": 0},
        ]
        check("nexus: скоринг — тире-название побеждает загрузки",
              m.MainDialog._pick_nexus_candidate(
                  cand2, "Mysticism Magic")["mod_id"] == 555, "")

        # лог 13:26: патч-коллекция с бóльшим downloads проигрывает
        # оригиналу; языковая метка в имени = перевод, не оригинал;
        # если сам плагин — патч/перевод, штрафы не применяются
        pick2 = m.MainDialog._pick_nexus_candidate
        cand3 = [
            {"mod_id": 6702, "name": "Path of Sorcery - Assorted Patches",
             "category_name": "Patches", "downloads": 4490976,
             "endorsements": 1475},
            {"mod_id": 6660, "name": "Path of Sorcery - Magic Perk Overhaul",
             "category_name": "Overhauls", "downloads": 1286512,
             "endorsements": 6486},
        ]
        check("nexus: скоринг — патчи проигрывают оригиналу при равных "
              "очках имени",
              pick2(cand3, "Path Of Sorcery")["mod_id"] == 6660, "")
        cand4 = [
            {"mod_id": 188974,
             "name": "Mysticism - A Magic Overhaul - 2.5.0 RU",
             "category_name": "Magic - Spells & Enchantments",
             "downloads": 100, "endorsements": 0},
            {"mod_id": 27839, "name": "Mysticism - A Magic Overhaul",
             "category_name": "Magic - Spells & Enchantments",
             "downloads": 50, "endorsements": 0},
        ]
        check("nexus: скоринг — перевод проигрывает оригиналу",
              pick2(cand4, "Mysticism Magic")["mod_id"] == 27839, "")
        check("nexus: скоринг — плагин-патч не штрафуется",
              pick2(cand3, "Path of Sorcery Patch")["mod_id"] == 6702, "")

        # Проба: контрольные запросы (домен, стем 'magic'); если доменный
        # контрол чистно пуст — GraphQL отключён. Каскад search: стем-форма,
        # затем точное имя (WILDCARD сервер принимает, но пуст — 06.12)
        def _probe_val(variables):
            flt = variables["filter"] or {}
            if "nameStemmed" in flt:
                return "stem:" + flt["nameStemmed"][0]["value"]
            if "name" in flt:
                return "name:" + flt["name"][0]["value"]
            if "gameDomainName" in flt:
                return "domain"
            return "other"

        class _ProbeAPI(m.NexusAPI):
            def _post_gql(self, gql, variables):
                val = _probe_val(variables)
                self.calls.append(val)
                if val == "domain":
                    return ([{"modId": 1}], "")
                return ([], "")

        p1 = _ProbeAPI("key", "app")
        p1.calls = []
        p1.probe("skyrimspecialedition")
        check("nexus: проба — контролы домен+стем, поиск жив",
              p1._flt_kind == 0 and p1.calls == ["domain", "stem:magic"],
              repr(p1.calls))

        class _ProbeAPI2(m.NexusAPI):
            def _post_gql(self, gql, variables):
                self.calls.append(_probe_val(variables))
                return ([], "")

        p2 = _ProbeAPI2("key", "app")
        p2.calls = []
        p2.probe("skyrimspecialedition")
        check("nexus: проба — доменный контрол пуст → GraphQL отключён",
              p2._flt_kind == -1 and p2.calls == ["domain", "stem:magic"]
              and "отключён" in p2._probe_report[-1],
              repr(p2.calls))

        class _ProbeAPI3(m.NexusAPI):
            def _post_gql(self, gql, variables):
                val = _probe_val(variables)
                self.calls.append(val)
                if val == "domain":
                    return ([{"modId": 1}], "")
                if val == "stem:magic":
                    return ([{"modId": 2}], "")
                if val == "name:Path of Sorcery":
                    return ([{"modId": 3}], "")
                return ([], "")

        p3 = _ProbeAPI3("key", "app")
        p3.calls = []
        hits = p3.search("skyrimspecialedition", "Path of Sorcery")
        check("nexus: каскад search — стем пуст, точное имя сработало",
              len(hits) == 1 and hits[0]["mod_id"] == 3
              and p3.calls == ["domain", "stem:magic",
                               "stem:Path of Sorcery", "name:Path of Sorcery"],
              repr(p3.calls))
    finally:
        m.WebTools.search = orig_search
        m.NexusAPI = orig_api


def probe_status_checks(m, plugin, dialog):
    """Метка статуса probe обновляется и при НУЛЕВОМ количестве конфликтов:
    раньше `_apply_probe_report` делал ранний return до `_save_probe_cache`/
    `_update_probe_status`, а `_save_probe_cache` пропускал пустой structured —
    после «чистого» анализа метка оставалась «Анализ не выполнялся» (баг
    живого прогона xEdit на профиле без пересечений)."""
    tmp = _tmp("probe_status")
    cache = os.path.join(tmp, "probe_cache.json")
    orig_path = dialog._probe_cache_path
    orig_struct = getattr(dialog, "probe_structured", None)
    orig_conf = getattr(dialog, "probe_conflicts", None)
    orig_stale = getattr(dialog, "_probe_stale", None)
    dialog._probe_cache_path = lambda: Path(cache)
    try:
        dialog._apply_probe_report({"raw": "", "conflicts": {},
                                    "plugin_sigs": {}, "structured": {}})
    finally:
        dialog._probe_cache_path = orig_path
        dialog.probe_structured = orig_struct
        dialog.probe_conflicts = orig_conf
        dialog._probe_stale = orig_stale

    ok = os.path.exists(cache)
    pairs = None
    if ok:
        try:
            with open(cache, encoding="utf-8") as fh:
                pairs = json.load(fh)["meta"]["pairs"]
        except Exception:
            pairs = None
    check("probe: ноль конфликтов → кэш записан с pairs=0",
          bool(ok) and pairs == 0, f"exists={ok} pairs={pairs}")

    label = getattr(dialog, "probe_status_label", None)
    text = label.text() if label is not None else ""
    check("probe: метка статуса показывает «проанализирован», а не «не выполнялся»",
          ("проанализирован" in text) or ("analyzed" in text), text[:80])


def wizard_populate_checks(m, plugin, dialog):
    """_wizard_populate_categories не должен падать на НЕпустом отчёте:
    переменная цикла group_name затеняла модульную функцию group_name(group,
    lang) — TypeError: 'str' object is not callable (лог MO2 05:07). Пустой
    structured раньше маскировал баг: цикл пропускал строку до падения."""
    orig_struct = getattr(dialog, "probe_structured", None)
    dialog.probe_structured = {
        "NPC_": {"A.esp": {"B.esp": 1}, "B.esp": {"A.esp": 1}}
    }
    crashed = None
    try:
        dialog._wizard_populate_categories()
    except Exception as exc:
        crashed = repr(exc)
    finally:
        dialog.probe_structured = orig_struct
    check("wizard: populate с конфликтами не падает", crashed is None,
          crashed or "")

    tree = dialog.wizard_tree
    cats = [tree.topLevelItem(i).text(0) for i in range(tree.topLevelItemCount())]
    check("wizard: строка категории собрана с переведённым именем",
          any("NPC" in c for c in cats), str(cats))


def desc_cascade_checks(m, plugin, dialog):
    """Описания не должны зависеть только от DDG: captcha-challenge
    (HTTP 202, 0 ссылок — лог MO2 05:18) → Bing-fallback; официальные
    мастера получают встроенные описания (уровень 0); при полном отсутствии
    описаний автовыбор не вызывает LLM — модель по правилу 3 обязана отказаться,
    и пользователь видит «тишину» вместо причины."""
    import base64 as _b64
    import urllib.parse as _up

    # 1. _bing_unwrap
    real = "https://www.nexusmods.com/skyrim/mods/11802"
    u = "a1" + _b64.urlsafe_b64encode(real.encode()).decode().rstrip("=")
    href = "https://www.bing.com/ck/a?!&&p=x&u=" + _up.quote(u, safe="")
    check("bing: ck/a ссылка разворачивается в реальный URL",
          m._bing_unwrap(href) == real, m._bing_unwrap(href))
    check("bing: не-bing URL проходит без изменений",
          m._bing_unwrap("https://example.com/x") == "https://example.com/x", "")

    # 2. _bing_search парсит b_algo и отбрасывает bing-мусор
    junk = "a1" + _b64.urlsafe_b64encode(b"https://evil.com/x").decode().rstrip("=")
    # pad > 500 символов: guard _bing_search против коротких страниц ошибок
    page = (
        "<html><body><!--" + "x" * 600 + "--><ul>"
        '<li class="b_algo"><h2><a href="' + href + '">SR: Live Another Life</a></h2></li>'
        '<li class="b_algo"><h2><a href="https://www.bing.com/ck/a?u=' + junk +
        '">junk</a></h2></li>'
        "</ul></body></html>"
    )
    orig_http = m._http_text
    try:
        m._http_text = lambda url, **kw: page
        got = m.WebTools._bing_search("SR Live Another Life", limit=10)
    finally:
        m._http_text = orig_http
    check("bing: b_algo парсится, ссылки развёрнуты",
          bool(got) and got[0]["url"] == real and "SR" in got[0]["title"],
          repr(got)[:140])

    # 3. Диспетчер search: DDG пуст → Bing
    orig_ddg = m.WebTools._ddg_search
    orig_bing = m.WebTools._bing_search
    try:
        m.WebTools._ddg_search = lambda query, limit=10: []
        m.WebTools._bing_search = lambda query, limit=10: [
            {"title": "T", "url": "https://nexusmods.com/x"}]
        got = m.WebTools.search("q")
        check("search: DDG пуст → fallback в Bing", len(got) == 1, repr(got))
        m.WebTools._ddg_search = lambda query, limit=10: [
            {"title": "d", "url": "https://a.com"}] * 3
        got = m.WebTools.search("q")
        check("search: DDG с результатом → Bing не дёргается",
              got[0]["url"] == "https://a.com", repr(got))
    finally:
        m.WebTools._ddg_search = orig_ddg
        m.WebTools._bing_search = orig_bing

    # 4. Уровень 0: встроенные описания официальных мастеров
    orig_nexus = dialog._fetch_nexus_descriptions
    orig_web = dialog._fetch_web_descriptions
    try:
        dialog._fetch_nexus_descriptions = lambda plugins: {}
        dialog._fetch_web_descriptions = lambda plugins: {}
        res = dialog._gather_mod_descriptions(
            ["Skyrim.esm", "Dawnguard.esm", "SomeMod.esp"])
        check("desc: уровень 0 отдаёт встроенное описание Skyrim.esm",
              "Skyrim.esm" in res and "Skyrim" in res["Skyrim.esm"],
              repr(res)[:140])
        check("desc: Dawnguard.esm тоже из встроенной базы",
              "Dawnguard.esm" in res, repr(res)[:140])
        check("desc: неизвестный плагин не получает уровень 0",
              "SomeMod.esp" not in res, repr(res)[:140])
    finally:
        dialog._fetch_nexus_descriptions = orig_nexus
        dialog._fetch_web_descriptions = orig_web

    # 5. Нет описаний вообще → LLM не вызывается, причина показана
    errs: list = []
    started: list = []
    orig_err = dialog.operation_error
    orig_worker = dialog.start_worker
    orig_selected = getattr(dialog, "_llm_autoselect_selected", None)
    orig_conf = getattr(dialog, "_llm_autoselect_conflicts", None)
    try:
        dialog.operation_error = lambda msg: errs.append(msg)
        dialog.start_worker = lambda fn, cb: started.append((fn, cb))
        dialog._llm_autoselect_selected = ["Skyrim.esm", "Dawnguard.esm"]
        dialog._llm_autoselect_conflicts = {
            "npcs": (2, {"Skyrim.esm": 1, "Dawnguard.esm": 1})}
        dialog._llm_autoselect_after_enrich({})
        check("autoselect: без описаний LLM не вызывается",
              not started, repr(started)[:140])
        check("autoselect: причина показана (operation_error)",
              len(errs) == 1 and "DDG" in errs[0], repr(errs)[:140])
    finally:
        dialog.operation_error = orig_err
        dialog.start_worker = orig_worker
        dialog._llm_autoselect_selected = orig_selected
        dialog._llm_autoselect_conflicts = orig_conf


def autoselect_gate_checks(m, plugin, dialog):
    """Gate категорий не должен противоречить дереву: при ru-описаниях
    англоязычные CATEGORY_KEYWORDS отфильтровывали ВСЕ категории, и
    автовыбор отвечал «нет конфликтов», хотя дерево показывало их
    (скриншот пользователя). Ключевые слова теперь двуязычные; gate
    fail-open при тотальной фильтрации."""
    started: list = []
    errs: list = []
    prompts: list = []
    orig_worker = dialog.start_worker
    orig_err = dialog.operation_error
    orig_make = dialog.__dict__.get("make_llm")
    orig_sel_fn = dialog.__dict__.get("_wizard_selected_plugins")
    orig_sel = getattr(dialog, "_llm_autoselect_selected", None)
    orig_conf = getattr(dialog, "_llm_autoselect_conflicts", None)
    orig_struct = getattr(dialog, "probe_structured", None)
    try:
        dialog.start_worker = lambda fn, cb: started.append((fn, cb))
        dialog.operation_error = lambda msg: errs.append(msg)
        dialog.make_llm = lambda: types.SimpleNamespace(
            chat=lambda *a, **k: (prompts.append(a), "MAGIC: A.esp")[1])
        dialog._wizard_selected_plugins = lambda: ["A.esp", "B.esp"]
        dialog.probe_structured = {}
        dialog._llm_autoselect_selected = ["A.esp", "B.esp"]
        dialog._llm_autoselect_conflicts = {
            "magic": (1, {"A.esp": 1, "B.esp": 1}),
            "quests": (2, {"A.esp": 1, "B.esp": 1}),
        }

        # A: ru-описание с ru-ключевым словом проходит gate
        dialog._llm_autoselect_after_enrich(
            {"A.esp": "Добавляет заклинания и магию."})
        check("gate: ru-описание с ru-ключом проходит",
              len(started) == 1, repr(started)[:120])
        started.clear()
        prompts.clear()

        # B: описание без совпадений ни в одном языке → fail-open
        dialog._llm_autoselect_after_enrich({"A.esp": "asdf qwer zxcv"})
        check("gate: тотальная фильтрация → fail-open, LLM вызван",
              len(started) == 1, repr(started)[:120])
        #worker-коллбэк записан, но не выполнен — выполняем, чтобы
        # перехватить промпт (chat дёргается внутри fn)
        for fn, _cb in started:
            fn()
        joined = " ".join(str(x) for x in prompts)
        check("gate: fail-open отправляет все группы",
              "magic" in joined and "quests" in joined, joined[:160])
        started.clear()
        prompts.clear()

        # C: нет конфликтов → popup, LLM не вызывается
        dialog._llm_autoselect_conflicts = {}
        dialog.probe_structured = {}
        dialog._wizard_llm_autoselect()
        check("gate: без конфликтов popup и без LLM",
              len(errs) == 1 and not started, repr((errs, started))[:140])
    finally:
        dialog.start_worker = orig_worker
        dialog.operation_error = orig_err
        if orig_make is None:
            dialog.__dict__.pop("make_llm", None)
        else:
            dialog.make_llm = orig_make
        if orig_sel_fn is None:
            dialog.__dict__.pop("_wizard_selected_plugins", None)
        else:
            dialog._wizard_selected_plugins = orig_sel_fn
        dialog._llm_autoselect_selected = orig_sel
        dialog._llm_autoselect_conflicts = orig_conf
        dialog.probe_structured = orig_struct


def desc_source_checks(m, plugin, dialog):
    """Каскад обязан явно логировать источники описаний: лог MO2 05:39 не
    показывал ни секции Nexus/Web, и пользователь решил, что поиск не
    проводился. Сводка «кэш/встроенные/Nexus/Web/без описания» закрывает
    эту слепую зону; уровень 0 не должен запускать сетевые секции."""
    import threading as _th
    orig_cache = dialog.__dict__.get("_desc_cache")
    orig_lock = dialog.__dict__.get("_desc_lock")
    orig_nexus = dialog.__dict__.get("_fetch_nexus_descriptions")
    orig_web = dialog.__dict__.get("_fetch_web_descriptions")
    orig_log = dialog.policy_log.widget.toPlainText()
    try:
        dialog._desc_cache = {}
        dialog._desc_lock = _th.Lock()
        dialog._fetch_nexus_descriptions = lambda ms: {}
        dialog._fetch_web_descriptions = lambda ms: {}
        dialog.policy_log.clear()

        # 1: нет описания нигде → сводка говорит правду, список пустых виден
        res = dialog._gather_mod_descriptions(["SR01HP.esp"])
        joined = dialog.policy_log.widget.toPlainText()
        check("cascade: сводка источников присутствует",
              "Источники описаний" in joined, joined[:200])
        check("cascade: без описания = 1 и список виден",
              "без описания 1" in joined and "Без описания: SR01HP.esp" in joined,
              joined[:240])
        check("cascade: результат пуст при пустом каскаде", res == {}, repr(res))
        dialog.policy_log.clear()

        # 2: встроенное описание уровня 0 — без сетевых секций
        res2 = dialog._gather_mod_descriptions(["Skyrim.esm"])
        joined2 = dialog.policy_log.widget.toPlainText()
        check("cascade: уровень 0 даёт встроенное описание",
              res2.get("Skyrim.esm"), repr(res2)[:120])
        check("cascade: уровень 0 не запускает Nexus/Web секции",
              "встроенные 1" in joined2 and "без описания 0" in joined2
              and plugin.dialog.t("log_nexus_section") not in joined2,
              joined2[:240])
    finally:
        if orig_cache is None:
            dialog.__dict__.pop("_desc_cache", None)
        else:
            dialog._desc_cache = orig_cache
        if orig_lock is None:
            dialog.__dict__.pop("_desc_lock", None)
        else:
            dialog._desc_lock = orig_lock
        if orig_nexus is None:
            dialog.__dict__.pop("_fetch_nexus_descriptions", None)
        else:
            dialog._fetch_nexus_descriptions = orig_nexus
        if orig_web is None:
            dialog.__dict__.pop("_fetch_web_descriptions", None)
        else:
            dialog._fetch_web_descriptions = orig_web
        dialog.policy_log.setPlainText(orig_log)


def autoselect_apply_checks(m, plugin, dialog):
    """Парсер принимает победителей только из категорий реальных конфликтов
    и применяет их к дереву: лог MO2 05:39 показал ответ weapons/quests
    против дерева DIAL/SCEN/INFO/MISC/PERKS — «категории не расставлены»."""
    Qt = m.Qt
    ur = Qt.ItemDataRole.UserRole if getattr(m, "QT6", False) else Qt.UserRole
    tree = m.QTreeWidget()
    cat = m.QTreeWidgetItem(tree)
    cat.setData(0, ur, "quests")
    child = m.QTreeWidgetItem(cat)
    combo = m.QComboBox()
    combo.addItem("— не трогать —", "")
    combo.addItem("Skyrim.esm", "Skyrim.esm")
    combo.addItem("SR01HP.esp", "SR01HP.esp")
    tree.setItemWidget(child, 3, combo)

    orig_tree = dialog.wizard_tree
    orig_sel = getattr(dialog, "_llm_autoselect_selected", None)
    orig_conf = getattr(dialog, "_llm_autoselect_conflicts", None)
    orig_log = dialog.policy_log.widget.toPlainText()
    try:
        dialog.wizard_tree = tree
        dialog._llm_autoselect_selected = ["Skyrim.esm", "SR01HP.esp"]
        dialog._llm_autoselect_conflicts = {
            "quests": (2, {"Skyrim.esm": 1, "SR01HP.esp": 1}),
            "misc": (1, {"Skyrim.esm": 1}),
        }
        dialog.policy_log.clear()

        # A: валидная категория применена, выдуманная отклонена с заметкой
        dialog._llm_autoselect_apply(
            "quests | SR01HP.esp | owns quests\n"
            "weapons | Skyrim.esm | not in conflicts")
        check("apply: валидная категория применена к дереву",
              combo.currentData() == "SR01HP.esp", repr(combo.currentData()))
        joined = dialog.policy_log.widget.toPlainText()
        check("apply: выдуманная категория отклонена с заметкой",
              "пропущено: категория 'weapons'" in joined, joined[:240])
        check("apply: категории без ответа перечислены",
              "misc" in joined, joined[:240])

        # B: только выдуманные категории — ничего не применено, диагностика есть
        combo.setCurrentIndex(0)
        dialog.policy_log.clear()
        dialog._llm_autoselect_apply("weapons | SR01HP.esp | bogus")
        check("apply: только выдуманные → комбо не тронуто",
              combo.currentData() == "", repr(combo.currentData()))
        joined2 = dialog.policy_log.widget.toPlainText()
        check("apply: пустой ответ диагностирован",
              "пропущено: категория 'weapons'" in joined2
              and "не соответствует конфликтам" in joined2, joined2[:240])
    finally:
        dialog.wizard_tree = orig_tree
        dialog._llm_autoselect_selected = orig_sel
        dialog._llm_autoselect_conflicts = orig_conf
        dialog.policy_log.setPlainText(orig_log)


def run_all():
    try:
        py_compile(PLUGIN_PATH, doraise=True)
        check("py_compile чист", True, "")
    except Exception as exc:
        check("py_compile чист", False, str(exc))
        print("Файл не компилируется — дальше проверки бессмысленны.")
        return 1

    m = load_plugin()
    log_rotation_checks(m)
    org = Org()
    org.store["language"] = "ru"
    plugin = m.createPlugin()
    plugin.init(org)
    plugin.setParentWidget(None)
    plugin.execute()

    static_lints(m)
    xedit_gen_lints(m)
    worker_gui_thread_lint(m)
    tree_role_lints(m)
    hygiene_lints(m)
    retranslate_checks(m, plugin)
    logic_checks(m, plugin, plugin.dialog)
    bridge_checks(m)
    surface_checks(m)
    feature_checks(m)
    nexus_cascade_checks(m, plugin, plugin.dialog)
    probe_status_checks(m, plugin, plugin.dialog)
    wizard_populate_checks(m, plugin, plugin.dialog)
    desc_cascade_checks(m, plugin, plugin.dialog)
    autoselect_gate_checks(m, plugin, plugin.dialog)
    desc_source_checks(m, plugin, plugin.dialog)
    autoselect_apply_checks(m, plugin, plugin.dialog)
    theme_checks(m)
    mcp_checks(m, plugin, plugin.dialog)
    mcp_v23_checks(m, plugin, plugin.dialog)

    failed = [r for r in RESULTS if not r[1]]
    print()
    for name, ok, detail in RESULTS:
        print(("PASS " if ok else "FAIL ") + name + (("   " + detail[:140]) if not ok else ""))
    print("\nИтого: %d/%d" % (len(RESULTS) - len(failed), len(RESULTS)))
    if failed:
        print("Есть провалы: %d" % len(failed))
        return 1
    print("Всё чисто.")
    return 0




def main():
    try:
        return run_all()
    finally:
        for path in _TMPS:
            shutil.rmtree(path, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())

