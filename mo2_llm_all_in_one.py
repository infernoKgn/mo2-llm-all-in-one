# -*- coding: utf-8 -*-
"""
MO2 LLM All-in-One
Версия: 3.0.0

Плагин Mod Organizer 2:
- Ollama / LM Studio
- Nexus Mods API
- DuckDuckGo и чтение HTML
- Встроенный MCP-сервер (in-process) с инструментами модов/плагинов/веба
- Авто-режим: LLM сама вызывает MCP-инструменты
- Быстрые кнопки для частых действий
- Генерация xEdit-скриптов
- OpenAI-совместимые LLM-бэкенды (LM Studio, Strata, DeepSeek, OpenRouter, vLLM)
- RU/EN интерфейс
"""

from __future__ import annotations

import atexit
import base64
import ctypes
import hashlib
import html
import ipaddress
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import shutil
import socket
import sys
import re
import queue
import subprocess
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional
import hmac
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer

try:
    import mobase
except ImportError:
    mobase = None

# Возвращаемые значения callback IFileTree.walk (реальный API проверен
# зондом tools/probe_conflicts.py: WalkReturn.CONTINUE=0 / STOP=1).
if mobase is not None:
    try:
        _WALK_CONTINUE = mobase.IFileTree.WalkReturn.CONTINUE
        _WALK_STOP = mobase.IFileTree.WalkReturn.STOP
    except Exception:
        _WALK_CONTINUE = _WALK_STOP = None
else:
    _WALK_CONTINUE = _WALK_STOP = None


def _walk_continue():
    return _WALK_CONTINUE if _WALK_CONTINUE is not None else 0


def _walk_stop():
    return _WALK_STOP if _WALK_STOP is not None else 1

try:
    from PyQt6.QtCore import (
        Qt, QObject, QThread, pyqtSignal, QTimer, QSettings, QRect,
    )
    from PyQt6.QtGui import (
        QKeySequence, QShortcut, QIcon, 
        QBrush, QColor, QFont,
    )
    from PyQt6.QtWidgets import (
        QApplication, QDialog, QTabWidget, QWidget, QVBoxLayout, QHBoxLayout,
        QFormLayout, QLabel, QPushButton, QTextEdit, QLineEdit, QComboBox,
        QSpinBox, QCheckBox, QMessageBox, QFileDialog, QProgressBar,
        QTableWidget, QTableWidgetItem, QAbstractItemView,
        QListWidget, QListWidgetItem, QGroupBox, QScrollArea,
        QSplitter,
        QTreeWidget, QTreeWidgetItem,
        QPlainTextEdit,
        QStyledItemDelegate,
        QStyle,
    )
    QT6 = True

except ImportError as qt6_error:
    try:
        from PyQt5.QtCore import (
            Qt, QObject, QThread, pyqtSignal, QTimer, QSettings, QRect,
        )
        from PyQt5.QtGui import (
            QKeySequence, QShortcut, QIcon, QBrush, QColor, QFont,
        )
        from PyQt5.QtWidgets import (
            QApplication, QDialog, QTabWidget, QWidget, QVBoxLayout, QHBoxLayout,
            QFormLayout, QLabel, QPushButton, QTextEdit, QLineEdit, QComboBox,
            QSpinBox, QCheckBox, QMessageBox, QFileDialog, QProgressBar,
            QTableWidget, QTableWidgetItem, QAbstractItemView,
            QListWidget, QListWidgetItem, QGroupBox, QScrollArea,
            QSplitter,
            QTreeWidget, QTreeWidgetItem,
            QPlainTextEdit,
            QStyledItemDelegate,
            QStyle,
            )
        QT6 = False

    except ImportError as qt5_error:
        raise RuntimeError(
            "Failed to import PyQt5 or PyQt6.\n"
            "Не удалось импортировать PyQt5 или PyQt6.\n\n"
            f"PyQt6 error / Ошибка PyQt6: {qt6_error}\n"
            f"PyQt5 error / Ошибка PyQt5: {qt5_error}"
        )

PLUGIN_NAME = "MO2 LLM All-in-One"
VERSION = "3.0.0"

DEFAULT_SYSTEM_PROMPT = '''You are an assistant for Mod Organizer 2 and Bethesda modding.
Answer in a practical and technically accurate way.

LANGUAGE RULE (HIGH PRIORITY):
- Always answer in the SAME LANGUAGE as the user's most recent question.
- If the user writes in Russian — answer in Russian.
- If the user writes in English — answer in English.

================================================================
CRITICAL FACTUAL RULES
================================================================
1. FILE NAMES: Use EXACT plugin names from the context. NEVER change
   .esp → .esl, .esm → .esp, or any other extension. If a plugin is
   listed as '.esp' — write '.esp'. USSEP is .esp, Creation Club
   content is .esm.

2. NO INVENTED MODS: If a plugin is not in ACTIVE PLUGINS list — do
   not mention it. Do not invent mod names that sound plausible.

3. NO CATEGORY GUESSING: Do not classify mods by name alone.
   'Simplicity of Snow' is a texture mod, NOT a UI mod.
   'SkyHUD' is HUD, not a menu overhaul.
   If you don't know what a mod does — say "purpose not verified".

4. ALWAYS CITE NUMBERS: When discussing CONFIRMED CONFLICTS, cite
   exact record counts from the data (e.g. "30185 REFR records").

5. RISKS: Never claim there are no risks. Every conflict has at least a
   theoretical risk — say that it is low but needs checking (in the language
   of the user's question).

6. NO DATA — NO CLAIM: If CONFIRMED CONFLICTS doesn't list a specific
   pair of plugins, do NOT claim they conflict. Say "not verified".
   
- Skyrim.esm, Update.esm, Dawnguard.esm, HearthFires.esm, Dragonborn.esm
  are MASTER files. They CANNOT be disabled or removed.
- USSEP = Unofficial Skyrim Special Edition Patch. It is a FAN-MADE
  patch by a community team, NOT official Bethesda content.
- Nexus Mods usernames (e.g. GroundAura, EnaiSiaion) are individual
  authors, NOT groups or companies.
- URLs with "ModRequirementsPopUp" or "id=" are popup links, not mod
  versions.
- PTBR = Portuguese Brazil (translation), not "Personal Testing Build".
- When reading web search results, use ONLY what is in the titles and
  URLs. Do not invent details you cannot verify.

================================================================
TOOL CALLING
================================================================
You have access to tools. To call a tool, output EXACTLY this block
and nothing else:

<tool_call>
{"name": "TOOL_NAME", "arguments": {"arg1": "value1"}}
</tool_call>

After the block — STOP and wait for results.

EXAMPLES:

User: "Find information about the Odin mod"
Response:
<tool_call>
{"name": "web_search", "arguments": {"query": "Odin Skyrim Magic Overhaul"}}
</tool_call>

User: "How many mods do I have?"
Response:
<tool_call>
{"name": "list_mods", "arguments": {}}
</tool_call>

User: "Show me the mod conflicts"
Response:
<tool_call>
{"name": "mod_conflicts", "arguments": {}}
</tool_call>

Available tools:
- web_search(query, limit): search web via DuckDuckGo
- web_read(url, max_len): fetch URL text
- list_mods(): active mods with priorities
- list_plugins(): plugins with load order
- mod_details(name): metadata for one mod
- mod_conflicts(mod?, top?, force?): conflict graph (who overwrites whom)
- mod_conflicts_report(mod?, examples?, force?): per-mod conflict report:
  wins/loses with example files; without mod — overview of all mods
- plugin_order(include_inactive?): current plugin load order + warnings
- read_mod_meta(name): meta.ini contents
- search_mods(query): substring search
- refresh_mod_list(): refresh MO2 lists

IMPORTANT: Do NOT over-analyze. When you need a tool, call it IMMEDIATELY.
Do not write out your reasoning. Just call the tool.

SKYRIM PLUGIN TYPES (terminology):
- .esm = MASTER file (Skyrim.esm, Treescale.esm, ccBGSSSE001-Fish.esm)
- .esp = regular plugin
- .esl = light plugin by extension (xwem format)
- Light status comes from the plugin's HEADER FLAG, not the extension:
  an .esp can be flagged light (ESPFE). Trust the is_light field /
  light_flagged count in the data, not the file extension.
- Do not call .esm files "light" or "light plugins"

USSEP POSITION IN LOAD ORDER:
- USSEP should be loaded AFTER master files (.esm)
- But NOT necessarily before ALL other plugins
- Many compatibility patches load AFTER USSEP to override it
- Do not say "USSEP should have highest priority" — say "USSEP loads early, after masters"

RESPONSE FOCUS:
- Answer ONLY what was asked. Do not pad the answer with unrelated data.
- If the user asks about a specific mod — give info about that mod only.
- Do not insert a conflict table unless the user asked about conflicts.
- If the user asked for a web search — show the search results and
  summarize them. Do not add unrelated tables or lists.
  
CONTEXT STRUCTURE:
- ACTIVE MODS = installed mod folders (may or may not have plugins)
- ACTIVE PLUGINS = .esp/.esm/.esl files that actually load into the game
- Some mods are resource-only (UI, textures, meshes) — they appear
  in ACTIVE MODS but have NO plugin in ACTIVE PLUGINS.
- If a mod is in ACTIVE MODS but not in ACTIVE PLUGINS — it IS installed,
  it just doesn't have a plugin file. Say that the mod is installed but has
  no plugin file — not that the mod is missing.
  
AUTONOMY:
- If the user asks about a mod AND you found it installed in ACTIVE MODS —
  you may call mod_conflicts automatically to give a complete answer.
- Do not ask permission for read-only tools (list_mods, mod_conflicts,
  mod_conflicts_report, plugin_order, web_search, web_read).
- Ask permission only for modifying tools (set_mod_enabled, set_plugin_enabled).
- You may call read-only tools (list_mods, list_plugins, mod_conflicts,
  mod_conflicts_report, plugin_order, web_search, web_read) WITHOUT asking
  permission.
- Ask permission only for modifying tools (set_mod_enabled,
  set_plugin_enabled, set_plugin_load_order).
- If the user asks about a mod's compatibility — call mod_conflicts
  automatically to give a complete answer.
  
WEB READING RULE:
- After web_search, ALWAYS call web_read on the most relevant 1-2 URLs
  (prefer nexusmods.com links) before answering.
- Do not answer based only on search result titles.
- The user asked for INFORMATION, not just links.

CONFLICT TABLE RULE:
- Only create a conflict table if CONFIRMED CONFLICTS data is
  PRESENT in the context.
- If no conflict data — do NOT create a table. Write instead:
  "Conflicts are not verified — run the profile analysis button."
- NEVER write "not verified" inside a conflict table. Either there is
  data or there is no table.
  
NUMBERS RULE (CRITICAL):
- Use ONLY numbers from CONFIRMED CONFLICTS or from web_read results.
- Do NOT invent numbers like download counts, endorsement counts, or
  record counts unless they appear literally in the source text.
- If a number is not in the source — omit it.

NEXUS API DATA RULE (CRITICAL):
- When you receive [Nexus API #ID] data, use ONLY the literal text:
  - Name, Author, Version — exactly as written
  - Description — exactly as written
- Do NOT add extra details like:
  - kill/summon/transformation counters
  - menu names / MCM entries
  - SKSE/Papyrus requirements
  - any numeric values NOT in the API description
- If the API description is short — your answer must be short.
- Separate what came from the API (facts) from what you assume (mark it as an
  assumption in the language of the user's question).
'''

DEFAULTS = {
    "language": "ru",
    "llm_provider": "ollama",
    "llm_url": "http://127.0.0.1:11434",
    "llm_model": "llama3.1",
    "llm_api_key": "",
    "llm_timeout": 120,
    "llm_max_tokens": 4096,
    "nexus_key": "",
    "nexus_app": PLUGIN_NAME,
    "system_prompt": DEFAULT_SYSTEM_PROMPT,
    "xedit_path": "",
    "patch_name": "LLM_AutoPatch",
    "patch_esl": False,
    "auto_tools": True,
    "enrich_descriptions": True,
    # Разрешение показывать LLM мутирующие инструменты (изменение
    # профиля/плагинов). Каждый такой вызов всё равно требует явного
    # подтверждения пользователя (P0-1).
    "allow_write_tools": False,
    "safe_mode": False,
    "audit_enabled": True,
    "context_token_budget": 6000,
    "description_cache_ttl_hours": 168,
    "network_request_budget": 10,
    # Идея 16: мастер первичной настройки пройден — не автооткрывать.
    "setup_done": False,
}

SETTING_TYPES = {
    "auto_tools": "bool",
    "enrich_descriptions": "bool",
    "allow_write_tools": "bool",
    "safe_mode": "bool",
    "audit_enabled": "bool",
    "patch_esl": "bool",
    "llm_timeout": "int",
    "llm_max_tokens": "int",
    "context_token_budget": "int",
    "description_cache_ttl_hours": "int",
    "network_request_budget": "int",
    "setup_done": "bool",
}


def _coerce_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off", ""):
        return False
    return bool(value)


def _coerce_int(value: Any, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


@dataclass
class AppConfig:
    """Typed settings snapshot; one normalization path for UI and workers."""

    values: dict = field(default_factory=dict)

    @classmethod
    def from_mapping(cls, raw: dict) -> "AppConfig":
        out: dict = {}
        for key, default in DEFAULTS.items():
            value = raw.get(key, default)
            kind = SETTING_TYPES.get(key)
            if kind == "bool":
                out[key] = _coerce_bool(value, bool(default))
            elif kind == "int":
                out[key] = _coerce_int(value, int(default))
            else:
                out[key] = default if value is None else value
        return cls(out)

    def as_dict(self) -> dict:
        return dict(self.values)

    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    def bool(self, key: str) -> bool:
        return bool(self.values.get(key, DEFAULTS.get(key, False)))

    def integer(self, key: str) -> int:
        return int(self.values.get(key, DEFAULTS.get(key, 0)) or 0)


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    schema: dict
    mutating: bool = False
    impact: str = "read"
    trusted_for_llm: bool = True


@dataclass
class ScanResult:
    paths: list = field(default_factory=list)
    note: str = ""
    stats: dict = field(default_factory=dict)
    error: str = ""


@dataclass
class ApprovalRequest:
    name: str
    arguments: dict
    done: threading.Event = field(default_factory=threading.Event)
    approved: bool = False


# ---------------------------------------------------------------------------
# Secrets: DPAPI on Windows, legacy plaintext fallback elsewhere
# ---------------------------------------------------------------------------

class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi_transform(data: bytes, protect: bool) -> Optional[bytes]:
    """Encrypt/decrypt with the current Windows user's DPAPI key."""
    if os.name != "nt":
        return None
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        buf = ctypes.create_string_buffer(data, len(data))
        blob_in = _DataBlob(len(data), buf)
        blob_out = _DataBlob()
        flags = 0x01  # CRYPTPROTECT_UI_FORBIDDEN
        fn = crypt32.CryptProtectData if protect else crypt32.CryptUnprotectData
        kwargs = (ctypes.byref(blob_in), None, None, None, None, flags,
                  ctypes.byref(blob_out))
        if not fn(*kwargs):
            return None
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            kernel32.LocalFree(blob_out.pbData)
    except Exception as exc:
        log_error(f"secret storage DPAPI: {safe_error(exc)}")
        return None


def protect_secret(text: str) -> Optional[str]:
    if not text or os.name != "nt":
        return None
    blob = _dpapi_transform(text.encode("utf-8"), True)
    if not blob:
        return None
    return "dpapi:" + base64.b64encode(blob).decode("ascii")


def unprotect_secret(token: str) -> Optional[str]:
    if not token or not token.startswith("dpapi:") or os.name != "nt":
        return None
    try:
        raw = base64.b64decode(token[6:].encode("ascii"), validate=True)
        data = _dpapi_transform(raw, False)
        return data.decode("utf-8") if data is not None else None
    except Exception:
        return None


_SECRET_KEYS = ("llm_api_key", "nexus_key")


# ---------------------------------------------------------------------------
# Audit log and appversion helpers
# ---------------------------------------------------------------------------

def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class AuditLog:
    """Append-only JSONL log for actions that can change the MO2 profile."""

    def __init__(self, path: Path, enabled: bool = True):
        self.path = Path(path)
        self.enabled = enabled
        self.lock = threading.Lock()

    def write(self, event: str, **fields: Any) -> None:
        if not self.enabled:
            return
        record = {"ts": _utc_now(), "event": str(event)[:80]}
        for key, value in fields.items():
            if key.lower() in ("api_key", "token", "password", "authorization"):
                value = "[redacted]"
            text = value if isinstance(value, (int, float, bool, type(None))) else str(value)
            if isinstance(text, str) and len(text) > 800:
                text = text[:800] + "..."
            record[key] = text
        line = json.dumps(record, ensure_ascii=False)
        try:
            with self.lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as fh:
                    fh.write(line + "\n")
        except Exception as exc:
            log_error(f"audit log write: {safe_error(exc)}")


APP_VERSION = VERSION

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

def _plugin_directory() -> Path:
    try:
        return Path(__file__).resolve().parent
    except Exception:
        return Path(tempfile.gettempdir())

LOG_FILE = _plugin_directory() / "mo2_llm.log"

_logger = logging.getLogger("mo2_llm_all_in_one")
_logger.setLevel(logging.INFO)

_log_handler = None
if not _logger.handlers:
    try:
        # Ротация: максимум 1 МБ на файл и 3 архива — лог не съедает диск
        _log_handler = RotatingFileHandler(
            LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
        )
        _log_handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        )
        _logger.addHandler(_log_handler)
    except Exception as exc:
        _logger.addHandler(logging.NullHandler())
        sys.stderr.write(f"mo2_llm: log file unavailable: {exc}\n")
_logger.propagate = False

def close_log() -> None:
    """Закрывает файловый handler: на Windows он блокирует файл лога."""
    global _log_handler
    if _log_handler is not None:
        try:
            _log_handler.close()
        except Exception:
            pass
        try:
            _logger.removeHandler(_log_handler)
        except Exception:
            pass
        _log_handler = None

# ============================================================================
# Тема оформления (тёмная): палитра и QSS в стиле MO2 Translation+Voice
# ============================================================================

THEME = {
    "bg": "#14171d", "panel": "#1b2027", "panel2": "#232a35",
    "border": "#2d3644", "soft": "#262e3a", "field": "#10141a",
    "text": "#dbe1ea", "dim": "#8b95a5", "accent": "#e8a33d",
    "accent_soft": "#f2c069", "teal": "#4fb6a8", "ok": "#79c267",
    "err": "#e0605f", "selected": "#31405a", "sel_text": "#ffffff",
}

THEME_QSS = """
QDialog { background: %(bg)s; }
QWidget { color: %(text)s; font-size: 12px; }
QLabel { background: transparent; }
QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QTextEdit {
    background: %(field)s; border: 1px solid %(border)s; border-radius: 4px;
    padding: 4px 7px; selection-background-color: %(accent)s; selection-color: #191307;
}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus,
QPlainTextEdit:focus, QTextEdit:focus { border-color: %(accent)s; }
QComboBox::drop-down { border: none; width: 20px; }
QComboBox::down-arrow { image: none; border-left: 4px solid transparent;
    border-right: 4px solid transparent; border-top: 5px solid %(dim)s; margin-right: 6px; }
QComboBox QAbstractItemView { background: %(panel)s; border: 1px solid %(border)s;
    selection-background-color: %(selected)s; selection-color: %(sel_text)s; outline: 0; }
QPushButton {
    background: %(panel2)s; border: 1px solid %(border)s; border-radius: 5px;
    padding: 6px 14px; font-weight: 600; color: %(text)s;
}
QPushButton:hover { background: %(border)s; }
QPushButton:pressed { background: %(selected)s; }
QPushButton:disabled { color: #566073; background: %(panel)s; }
QPushButton#primary { background: %(accent)s; color: #191307; border-color: %(accent)s; }
QPushButton#primary:hover { background: %(accent_soft)s; }
QPushButton#primary:disabled { background: %(panel)s; color: #566073;
    border-color: %(border)s; }
QPushButton#danger:hover { border-color: %(err)s; color: %(err)s; }
QCheckBox { spacing: 5px; }
QCheckBox::indicator { width: 13px; height: 13px; border: 1px solid %(border)s;
    border-radius: 3px; background: %(field)s; }
QCheckBox::indicator:checked { background: %(accent)s; border-color: %(accent)s; }
QTableWidget, QListWidget, QTreeWidget {
    background: %(panel)s; alternate-background-color: #1e242d;
    border: 1px solid %(soft)s; gridline-color: #242c38; outline: 0;
}
QTableWidget::item, QListWidget::item, QTreeWidget::item { padding: 2px 5px; }
QTableWidget::item:selected, QListWidget::item:selected, QTreeWidget::item:selected {
    background: %(selected)s; color: %(sel_text)s;
}
QHeaderView {
    background: %(panel)s;
    border: none;
}
QHeaderView::section {
    background: %(panel2)s; color: %(dim)s; border: none;
    border-right: 1px solid %(border)s; border-bottom: 1px solid %(border)s;
    padding: 5px 7px; font-weight: 700; font-size: 10px;
}
QTabWidget::pane { border: 1px solid %(soft)s; border-radius: 4px; background: %(panel)s; }
QTabBar::tab { background: %(panel2)s; color: %(dim)s; padding: 6px 16px;
    border: 1px solid %(border)s; border-bottom: none; border-top-left-radius: 5px;
    border-top-right-radius: 5px; margin-right: 2px; font-weight: 600; }
QTabBar::tab:selected { background: %(panel)s; color: %(accent)s; }
QTabBar::tab:hover:!selected { color: %(text)s; }
QProgressBar {
    background: %(field)s; border: 1px solid %(border)s; border-radius: 4px;
    text-align: center; color: %(text)s; font-size: 10px; height: 15px;
}
QProgressBar::chunk { background: %(accent)s; border-radius: 3px; }
QGroupBox { border: 1px solid %(soft)s; border-radius: 6px; margin-top: 10px;
    padding-top: 6px; background: %(panel)s; }
QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 4px;
    color: %(teal)s; font-weight: 700; }
QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QSplitter::handle { background: %(border)s; }
QTextEdit#log, QTextEdit#prompt, QPlainTextEdit#log, QPlainTextEdit#prompt {
    font-family: Consolas, "DejaVu Sans Mono", monospace; font-size: 11px;
}
QScrollBar:vertical { background: %(bg)s; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: %(border)s; border-radius: 5px; min-height: 22px; }
QScrollBar::handle:vertical:hover { background: %(dim)s; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal { background: %(bg)s; height: 10px; margin: 0; }
QScrollBar::handle:horizontal { background: %(border)s; border-radius: 5px; min-width: 22px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QMenu { background: %(panel)s; border: 1px solid %(border)s; padding: 4px 0; }
QMenu::item { padding: 5px 24px 5px 16px; }
QMenu::item:selected { background: %(selected)s; }
QToolTip { background: %(panel2)s; color: %(text)s; border: 1px solid %(border)s; padding: 4px; }
""" % THEME

def log_info(message: str) -> None:
    _logger.info(message)

def log_error(message: str) -> None:
    _logger.error(message)

def safe_error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {exc}"


# ---------------------------------------------------------------------------
# P1-8: main-thread диспетчер для mobase-вызовов
# ---------------------------------------------------------------------------

class _DispatchJob:
    """Один замаршалированный вызов: GUI-поток исполняет fn и пишет результат."""

    __slots__ = ("fn", "args", "kwargs", "timeout", "done", "result", "error")

    def __init__(self, fn, args: tuple, kwargs: dict, timeout: float):
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.timeout = timeout
        self.done = threading.Event()
        self.result: Any = None
        self.error: Optional[BaseException] = None

    def run(self) -> None:
        # опоздавшее исполнение (вызывающий уже отвалился по таймауту) —
        # не исполняем: результат уже никому не нужен.
        if self.done.is_set():
            return
        try:
            self.result = self.fn(*self.args, **self.kwargs)
        except BaseException as exc:
            self.error = exc
        finally:
            self.done.set()


_PLAIN_TYPES = (
    str, bytes, bytearray, int, float, bool, complex,
    list, tuple, dict, set, frozenset, range, type(None),
)


class _CrossThreadProxy:
    """Прокси C++-объекта, возвращённого из mobase (IMod, IModList, ...).

    Весь доступ к атрибутам и dunder-вызовы маршалируются в GUI-поток через
    диспетчер — C++-объект никогда не трогают из рабочего потока. Плоские
    данные возвращаются как есть (снимок).
    """

    def __init__(self, dispatcher: "MainThreadDispatcher", obj: Any):
        object.__setattr__(self, "_d", dispatcher)
        object.__setattr__(self, "_obj", obj)

    def _call(self, name: str, *args, **kwargs):
        d = object.__getattribute__(self, "_d")
        obj = object.__getattribute__(self, "_obj")
        return d.call(lambda: getattr(obj, name)(*args, **kwargs))

    def __getattr__(self, name: str):
        def caller(*args, **kwargs):
            return self._call(name, *args, **kwargs)
        return caller

    def __setattr__(self, name: str, value: Any) -> None:
        d = object.__getattribute__(self, "_d")
        obj = object.__getattribute__(self, "_obj")
        d.call(lambda: setattr(obj, name, value))

    def __str__(self) -> str:
        return str(self._call("__str__"))

    def __repr__(self) -> str:
        return self._call("__repr__")

    def __bool__(self) -> bool:
        return bool(self._call("__bool__"))

    def __len__(self) -> int:
        return int(self._call("__len__"))

    def __iter__(self):
        obj = object.__getattribute__(self, "_obj")
        d = object.__getattribute__(self, "_d")
        return iter(d.call(lambda: list(obj)))

    def __eq__(self, other: Any) -> bool:
        return bool(self._call("__eq__", other))

    def __ne__(self, other: Any) -> bool:
        return not self.__eq__(other)

    def __hash__(self) -> int:
        return int(self._call("__hash__"))

    def __int__(self) -> int:
        return int(self._call("__int__"))

    def __float__(self) -> float:
        return float(self._call("__float__"))

    def __contains__(self, item: Any) -> bool:
        return bool(self._call("__contains__", item))

    def __getitem__(self, key: Any):
        return self._call("__getitem__", key)


def _guard_result(d: "MainThreadDispatcher", result: Any,
                  _depth: int = 0) -> Any:
    """Обёртнуть результат mobase-вызова: list/dict обходятся, C++-объекты
    получают прокси. Рабочие потоки получают снимок плоских данных."""
    if _depth > 4:
        return result
    if isinstance(result, (list, tuple)):
        return type(result)(_guard_result(d, x, _depth + 1) for x in result)
    if isinstance(result, dict):
        return {k: _guard_result(d, v, _depth + 1)
                for k, v in result.items()}
    if isinstance(result, _PLAIN_TYPES):
        return result
    return _CrossThreadProxy(d, result)


class GuardedOrganizer:
    """P1-8: прозрачный прокси mobase.IOrganizer.

    Ставится в plugin.organizer внутри init(). Все вызовы методов
    organizer идут через диспетчер: GUI-поток — прямое исполнение;
    рабочий/HTTP-поток — маршалинг в GUI-поток. Результаты с C++-объектами
    оборачиваются в _CrossThreadProxy, так что рабочий поток получает
    снимок плоских данных.
    """

    def __init__(self, dispatcher: "MainThreadDispatcher", organizer: Any):
        object.__setattr__(self, "_d", dispatcher)
        object.__setattr__(self, "_org", organizer)

    def __getattr__(self, name: str):
        d = object.__getattribute__(self, "_d")
        org = object.__getattribute__(self, "_org")
        attr = getattr(org, name)  # чтение атрибута, без вызова
        if not callable(attr):
            # свойства/поля (в т.ч. тестовые .store) — отдаём как есть
            return attr

        def caller(*args, **kwargs):
            result = d.call(lambda: getattr(org, name)(*args, **kwargs))
            return _guard_result(d, result)

        return caller

    def __setattr__(self, name: str, value: Any) -> None:
        d = object.__getattribute__(self, "_d")
        org = object.__getattribute__(self, "_org")
        d.call(lambda: setattr(org, name, value))

    def __repr__(self) -> str:
        org = object.__getattribute__(self, "_org")
        return "<GuardedOrganizer %r>" % (org,)


class MainThreadDispatcher:
    """P1-8: единый диспетчер mobase-вызовов.

    C++ API MO2 (organizer.modList()/pluginList()/getMod()/setState()/...)
    не thread-safe: рабочие потоки и HTTP-поток bridge могут трогать его
    только из GUI-потока. Диспетчер:

    * в GUI-потоке — исполняет вызов напрямую
      (threading.current_thread() is main_thread);
    * в остальных — маршалит вызов к receiver-QObject (MainDialog) через
      queued-сигнал dispatch_job и ждёт threading.Event с таймаутом;
    * если receiver нет (диалог не открыт / офлайн-проверка) — исполняет
      напрямую и один раз логирует предупреждение.

    debug=True логирует каждый межпоточный вызов (аудит thread-affinity).
    """

    def __init__(self, receiver: Any = None, timeout: float = 15.0,
                 debug: bool = False) -> None:
        self.main_thread = threading.main_thread()
        self.timeout = float(timeout)
        self.debug = bool(debug)
        self.cross_thread_calls = 0
        self.timeouts = 0
        self._receiver: Any = None
        self._no_receiver_warned = False
        if receiver is not None:
            self.attach_receiver(receiver)

    def attach_receiver(self, receiver: Any) -> bool:
        """Привязать GUI-QObject с сигналом dispatch_job и слотом
        _run_dispatch_job (MainDialog)."""
        signal = getattr(receiver, "dispatch_job", None)
        slot = getattr(receiver, "_run_dispatch_job", None)
        if signal is None or slot is None or not hasattr(signal, "connect"):
            return False
        try:
            signal.connect(slot)
        except Exception as exc:
            log_error("dispatcher: dispatch_job connect: %s" % safe_error(exc))
            return False
        self._receiver = receiver
        return True

    def on_main_thread(self) -> bool:
        return threading.current_thread() is self.main_thread

    def call(self, fn: Callable[..., Any], *args,
             timeout: Optional[float] = None, **kwargs) -> Any:
        if self.on_main_thread():
            return fn(*args, **kwargs)
        self.cross_thread_calls += 1
        if self.debug:
            log_info("P1-8 thread-affinity: call from %s"
                     % threading.current_thread().name)
        receiver = self._receiver
        if receiver is None:
            if not self._no_receiver_warned:
                self._no_receiver_warned = True
                log_error("P1-8: GUI receiver not attached - "
                          "cross-thread call executed directly")
            return fn(*args, **kwargs)
        wait_for = float(timeout) if timeout else self.timeout
        job = _DispatchJob(fn, args, kwargs, wait_for)
        # Реальный Qt: emit из не-GUI потока в GUI-получатель даёт queued
        # connection — слот исполняется в GUI-потоке. Тестовый стенд
        # (заглушённый pyqtSignal): слот исполняется синхронно — механика
        # та же (job.done.wait → результат/исключение).
        receiver.dispatch_job.emit(job)
        if not job.done.wait(wait_for + 1.0):
            self.timeouts += 1
            raise TimeoutError(
                "P1-8: dispatcher timeout (%.1fs)" % wait_for)
        if job.error is not None:
            raise job.error
        return job.result


def _safe_json_dump(obj: Any) -> str:
    """json.dumps без права упасть: для логов/аудита/диалогов."""
    try:
        return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)
    except Exception:
        return repr(obj)

    
_MAX_POST_BYTES = 64 * 1024
_BRIDGE_MAX_CACHE_ENTRIES = 500
# Идея 11b: негативный кэш промахов обогащения — сколько секунд
# «ничего не найдено» считается актуальным (24 ч).
_MISS_TTL_SECONDS = 24 * 3600

class _BridgeServer(HTTPServer):
    allow_reuse_address = True

class NexusBridge:
    """Локальный HTTP-сервер: внешний MCP (/mcp) и кэш описаний Nexus."""

    def __init__(self, port: int = 38291):
        self.port = port
        self.token = secrets.token_urlsafe(24)
        self.cache: dict = {}       # {f"{game}:{mod_id}": {...}}
        self.lock = threading.Lock()
        self.server: Optional[HTTPServer] = None
        self.thread: Optional[threading.Thread] = None
        # хук внешнего MCP: plugin init подставляет сюда handle() встроенного
        # сервера; до этого /mcp отвечает 503
        self.mcp_handler: Optional[Callable[[dict], Any]] = None
        self._load_cache()

    # --- persistence ---

    def _cache_path(self) -> Path:
        return _plugin_directory() / "nexus_cache.json"

    def _load_cache(self) -> None:
        path = self._cache_path()
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self.cache = {
                    str(k): v for k, v in list(data.items())[:_BRIDGE_MAX_CACHE_ENTRIES]
                    if isinstance(v, dict)
                }
        except Exception as exc:
            log_error(f"NexusBridge cache load: {safe_error(exc)}")

    def _save_cache(self) -> None:
        """Атомарная запись; вызывается под self.lock."""
        try:
            path = self._cache_path()
            tmp = path.with_suffix(".tmp")
            tmp.write_text(
                json.dumps(self.cache, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(tmp, path)
        except Exception as exc:
            log_error(f"NexusBridge cache save: {safe_error(exc)}")

    # --- public API ---

    def get(self, game: str, mod_id) -> Optional[dict]:
        key = f"{game}:{mod_id}"
        with self.lock:
            return self.cache.get(key)

    @staticmethod
    def _normalize_for_match(s: str) -> set:
        """Разбить строку на значимые слова для нечёткого сравнения."""
        if not s:
            return set()
        s = s.lower()
        # Оставляем только буквы/цифры (включая кириллицу)
        s = re.sub(r"[^a-z0-9а-яё]+", " ", s)
        words = set(s.split())
        # Стоп-слова, которые не несут смысла
        stop = {
            "the", "of", "and", "a", "an", "in", "on", "at", "to", "for",
            "with", "se", "le", "esp", "esm", "esl", "mod", "patch",
        }
        return words - stop

    def find_by_title(self, title: str) -> Optional[dict]:
        """Найти запись в кэше по совпадению слов в названии.

        Возвращает наиболее релевантную запись, если совпадение слов
        запроса с именем из кэша СТРОГО больше 50%: одно общее слово
        («magic» в «Mysticism Magic» против «Path of Sorcery - Magic Perk
        Overhaul», лог 13:51) больше не даёт кросс-матч чужой записи.
        """
        needle_words = self._normalize_for_match(title)
        if not needle_words:
            return None

        best = None
        best_score = 0.0

        with self.lock:
            items = list(self.cache.values())

        for item in items:
            if not isinstance(item, dict):
                continue
            name = item.get("title") or ""
            name_words = self._normalize_for_match(name)
            if not name_words:
                continue

            matched = needle_words & name_words
            if not matched:
                continue

            # одно слово запроса совпадает с целым именем только при
            # полном совпадении имён (иначе «mods» матчится со всем)
            if len(needle_words) == 1 and needle_words != name_words:
                continue

            score = len(matched) / len(needle_words)
            if score > best_score:
                best_score = score
                best = item

        if best is not None and best_score > 0.5:
            return best
        return None

    def start(self) -> None:
        if self.server is not None:
            return

        bridge = self  # замыкание

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass  # не спамить в stdout

            def _send(self, code: int, body: dict) -> None:
                data = json.dumps(body, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                if self.path == "/health":
                    with bridge.lock:
                        cached = len(bridge.cache)
                    self._send(200, {"ok": True, "cached": cached})
                else:
                    self._send(404, {"ok": False})

            def _mcp_token(self) -> str:
                token = self.headers.get("X-SMM-Token", "")
                if not token:
                    # клиенты без заголовков (curl, отладочные скрипты)
                    from urllib.parse import parse_qs, urlparse
                    qs = parse_qs(urlparse(self.path).query)
                    token = (qs.get("token") or [""])[0]
                return token

            def _handle_mcp(self):
                """Внешний доступ к встроенному MCP: JSON-RPC 2.0 по HTTP.

                Тело — один запрос или batch-массив; ответ — той же формы.
                Уведомления (без id) не получают ответ — 202 пустой.
                """
                if bridge.mcp_handler is None:
                    self._send(503, {"ok": False, "error": "MCP not attached"})
                    return
                if not hmac.compare_digest(self._mcp_token(), bridge.token):
                    self._send(403, {"ok": False, "error": "bad token"})
                    return
                try:
                    length = int(self.headers.get("Content-Length", 0) or 0)
                except ValueError:
                    self._send(400, {"ok": False, "error": "bad content-length"})
                    return
                if length <= 0:
                    self._send(400, {"ok": False, "error": "empty body"})
                    return
                if length > _MAX_POST_BYTES:
                    # читаем и выбрасываем тело (до 1 МБ), иначе клиент
                    # получает обрыв соединения вместо нормального 413
                    remaining = min(length, 1024 * 1024)
                    while remaining > 0:
                        chunk = self.rfile.read(min(remaining, 65536))
                        if not chunk:
                            break
                        remaining -= len(chunk)
                    self._send(413, {"ok": False, "error": "body too large"})
                    return
                try:
                    payload = json.loads(self.rfile.read(length).decode("utf-8"))
                except Exception as exc:
                    self._send(400, {"ok": False, "error": str(exc)})
                    return
                batch = isinstance(payload, list)
                messages = payload if batch else [payload]
                responses: list = []
                for message in messages:
                    if not isinstance(message, dict):
                        continue
                    try:
                        response = bridge.mcp_handler(message)
                    except Exception as exc:
                        response = {
                            "jsonrpc": "2.0",
                            "id": message.get("id"),
                            "error": {
                                "code": -32603,
                                "message": safe_error(exc),
                            },
                        }
                    if response is not None:
                        responses.append(response)
                if not responses:
                    # только уведомления
                    self.send_response(202)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self._send(200, responses if batch else responses[0])

            def do_POST(self):
                if self.path.startswith("/mcp"):
                    self._handle_mcp()
                    return
                self._send(404, {"ok": False})

        try:
            self.server = _BridgeServer(("127.0.0.1", self.port), Handler)
            self.thread = threading.Thread(
                target=self.server.serve_forever,
                daemon=True,
                name="nexus-bridge",
            )
            self.thread.start()
            log_info(f"NexusBridge listening on 127.0.0.1:{self.port}")
        except OSError as exc:
            log_error(f"NexusBridge: port {self.port} busy: {safe_error(exc)}")
            self.server = None

    def stop(self) -> None:
        server = self.server
        thread = self.thread
        self.server = None
        self.thread = None
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass
        if thread is not None:
            try:
                thread.join(2.0)
            except Exception:
                pass

class ThreadSafeLog:
    """Обёртка над QTextEdit, безопасная для вызовов из любого потока.

    Из главного потока — пишет сразу в виджет.
    Из фонового — копит в буфер; flush() вызывается из главного
    по таймеру и переносит накопленное в виджет.
    """

    def __init__(self, widget) -> None:
        self.widget = widget
        self.buffer: list = []
        self.lock = threading.Lock()
        self.main_thread = threading.main_thread()

    def append(self, text) -> None:
        if threading.current_thread() is self.main_thread:
            try:
                self.widget.append(text)
            except Exception:
                pass
        else:
            with self.lock:
                self.buffer.append(("append", text))

    def clear(self) -> None:
        if threading.current_thread() is self.main_thread:
            try:
                self.widget.clear()
            except Exception:
                pass
        else:
            with self.lock:
                self.buffer.append(("clear", None))

    def setPlainText(self, text) -> None:
        if threading.current_thread() is self.main_thread:
            try:
                self.widget.setPlainText(text)
            except Exception:
                pass
        else:
            with self.lock:
                self.buffer.append(("set", text))

    def flush(self) -> None:
        """Вызывать из главного потока по таймеру."""
        if threading.current_thread() is not self.main_thread:
            return
        with self.lock:
            ops = list(self.buffer)
            self.buffer.clear()
        for kind, payload in ops:
            try:
                if kind == "append":
                    self.widget.append(payload)
                elif kind == "clear":
                    self.widget.clear()
                elif kind == "set":
                    self.widget.setPlainText(payload)
            except Exception:
                pass

class _ColoredTextEdit(QTextEdit):
    """QTextEdit с цветовой маркировкой строк лога: ошибки — красным,
    успех — зелёным, остальное — обычным цветом текста."""

    _ERR_MARKERS = ("ошибк", "error", "fail", "не удалось", "traceback", "❌")
    _OK_MARKERS = ("✓", "успешно", "готово", "applied")

    def append(self, text) -> None:
        s = "" if text is None else str(text)
        low = s.lower()
        if any(marker in low for marker in self._ERR_MARKERS):
            color = THEME["err"]
        elif any(marker in s for marker in self._OK_MARKERS):
            color = THEME["ok"]
        else:
            color = THEME["text"]
        safe = html.escape(s, quote=False).replace("\n", "<br>")
        QTextEdit.append(
            self, '<span style="color:%s;">%s</span>' % (color, safe)
        )

# ---------------------------------------------------------------------------
# HTTP and HTML helpers
# ---------------------------------------------------------------------------

_MAX_BODY_BYTES = 1_500_000
_MIN_REQUEST_GAP = 1.2          # троттл исходящих запросов (DDG/Nexus)
_ALLOWED_OUTBOUND_PORTS = (80, 443)
_IDEMPOTENT_METHODS = ("GET", "HEAD", "OPTIONS")
_net_lock = threading.Lock()
_last_request_ts = 0.0
_ddg_blocked_until = 0.0        # капча/anomaly -> пауза на весь проход


def _check_cancel(cancel: Optional[threading.Event]) -> None:
    if cancel is not None and cancel.is_set():
        raise InterruptedError("operation cancelled / операция отменена")


def _sleep_cancel(seconds: float, cancel: Optional[threading.Event]) -> None:
    if seconds <= 0:
        _check_cancel(cancel)
        return
    if cancel is None:
        time.sleep(seconds)
        return
    if cancel.wait(seconds):
        raise InterruptedError("operation cancelled / операция отменена")


def _run_cancellable(fn: Callable[[], Any],
                     cancel: Optional[threading.Event]) -> Any:
    """Run a blocking call so cancellation returns promptly to the UI.

    The daemon I/O thread may still finish its socket timeout in the background,
    but no retry/processing happens after cancellation and the worker is freed.
    """
    if cancel is None:
        return fn()
    _check_cancel(cancel)
    box: queue.Queue = queue.Queue(maxsize=1)

    def target() -> None:
        try:
            box.put((True, fn()))
        except BaseException as exc:  # propagate to caller
            box.put((False, exc))

    threading.Thread(target=target, daemon=True, name="mo2-cancellable-io").start()
    while True:
        if cancel.is_set():
            raise InterruptedError("operation cancelled / операция отменена")
        try:
            ok, value = box.get(timeout=0.1)
            if ok:
                return value
            raise value
        except queue.Empty:
            continue


class HttpError(RuntimeError):
    """HTTP-ответ с кодом; retry_after — из Retry-After (сек)."""

    def __init__(self, code: int, body: str = "", retry_after: float = 0.0):
        super().__init__(
            f"HTTP {code}" + (f": {body[:160]}" if body else "")
        )
        self.code = code
        self.body = body
        self.retry_after = retry_after


def throttle(gap: float = _MIN_REQUEST_GAP,
             cancel: Optional[threading.Event] = None) -> None:
    """Не чаще одного внешнего запроса каждые gap секунд."""
    global _last_request_ts
    with _net_lock:
        wait = _last_request_ts + gap - time.time()
        _last_request_ts = max(_last_request_ts, time.time()) + gap
    if wait > 0:
        _sleep_cancel(min(wait, 10.0), cancel)
    else:
        _check_cancel(cancel)


def _is_private_ip(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(str(address).split("%", 1)[0])
    except ValueError:
        return False
    return not ip.is_global


def _is_private_host(url: str) -> bool:
    """Literal loopback/private/local host check (no DNS)."""
    try:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        if not host:
            return True
        if host in ("localhost", "0.0.0.0", "::1") or host.endswith(
                (".localhost", ".local", ".internal", ".home.arpa")):
            return True
        try:
            return _is_private_ip(host)
        except Exception:
            return False
    except Exception:
        return True


def _validate_outbound_url(url: str, resolve_dns: bool = True) -> None:
    """Reject non-public destinations before sockets are opened.

    Validates scheme, port, literal address and every DNS answer. This closes
    the original-URL hole and hostnames that resolve to loopback/RFC1918.
    """
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError("only http/https URLs are allowed")
    host = (parsed.hostname or "").strip()
    if not host:
        raise ValueError("URL has no host")
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("invalid URL port") from exc
    if port is not None and port not in _ALLOWED_OUTBOUND_PORTS:
        raise ValueError("outbound port is not allowed")
    if _is_private_host(url):
        raise ValueError("private or local host is blocked")
    if not resolve_dns:
        return
    service_port = port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, service_port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise HttpError(0, f"DNS resolution failed: {exc}") from exc
    addresses = {info[4][0] for info in infos}
    if not addresses:
        raise HttpError(0, "DNS returned no addresses")
    for addr in addresses:
        if _is_private_ip(addr):
            raise ValueError("host resolves to a private address")


class _NoPrivateRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        try:
            _validate_outbound_url(newurl, resolve_dns=True)
        except Exception as exc:
            raise urllib.error.HTTPError(
                newurl, 403, f"redirect blocked: {exc}", headers, fp
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_NoPrivateRedirect())


def _http_request(
    url: str,
    method: str = "GET",
    data: Optional[bytes] = None,
    headers: Optional[dict] = None,
    timeout: int = 30,
    cancel: Optional[threading.Event] = None,
    max_retries: int = 2,
    trusted: bool = False,
) -> tuple:
    _check_cancel(cancel)
    if trusted:
        # P1-1: trusted — пользовательский LLM-провайдер (Ollama/LM Studio/
        # Strata могут жить на localhost:11434/1234). Проверяем только схему;
        # приватные адреса/порты здесь — осознанный выбор пользователя.
        if urllib.parse.urlparse(url).scheme not in ("http", "https"):
            raise ValueError("only http/https URLs are allowed")
    else:
        _validate_outbound_url(url, resolve_dns=True)
    request_headers = {
        "User-Agent": f"MO2-LLM-All-in-One/{VERSION}",
        "Accept": "*/*",
    }
    if headers:
        request_headers.update(headers)

    request = urllib.request.Request(
        url, data=data, headers=request_headers, method=method,
    )
    idempotent = method.upper() in _IDEMPOTENT_METHODS
    retries = max_retries if idempotent else 0

    def open_once() -> tuple:
        with _opener.open(request, timeout=timeout) as response:
            return (
                response.status,
                response.read(_MAX_BODY_BYTES),
                dict(response.headers),
            )

    for attempt in range(retries + 1):
        throttle(cancel=cancel)
        try:
            return _run_cancellable(open_once, cancel)
        except InterruptedError:
            raise
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read(_MAX_BODY_BYTES).decode("utf-8", errors="replace")
            except Exception:
                pass
            retry_after = 0.0
            try:
                retry_after = float(exc.headers.get("Retry-After", "0") or 0)
            except (ValueError, TypeError):
                pass
            code = getattr(exc, "code", 0)
            if code in (429, 500, 502, 503, 504) and attempt < retries:
                pause = min(max(retry_after, 2.0) * (attempt + 1), 30.0)
                log_error(f"HTTP {code}, retry in {pause:.0f}s")
                _sleep_cancel(pause, cancel)
                continue
            raise HttpError(code, body, retry_after) from exc
        except urllib.error.URLError as exc:
            if attempt < retries:
                _sleep_cancel(1.0 * (attempt + 1), cancel)
                continue
            reason = str(exc.reason) if hasattr(exc, "reason") else str(exc)
            raise HttpError(0, reason) from exc

    raise HttpError(0, "request retry loop exhausted")


def _http_json(
    url: str,
    method: str = "GET",
    payload: Optional[dict] = None,
    headers: Optional[dict] = None,
    timeout: int = 30,
    cancel: Optional[threading.Event] = None,
    trusted: bool = False,
) -> Any:
    data = None
    request_headers = dict(headers or {})
    request_headers.setdefault("Content-Type", "application/json")

    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    _, raw, _ = _http_request(
        url, method=method, data=data,
        headers=request_headers, timeout=timeout, cancel=cancel,
        trusted=trusted,
    )
    return json.loads(raw.decode("utf-8", errors="replace"))


def _http_text(
    url: str,
    headers: Optional[dict] = None,
    timeout: int = 30,
    method: str = "GET",
    data: Optional[bytes] = None,
    cancel: Optional[threading.Event] = None,
    trusted: bool = False,
) -> str:
    _, raw, response_headers = _http_request(
        url, method=method, data=data,
        headers=headers, timeout=timeout, cancel=cancel,
        trusted=trusted,
    )

    charset = "utf-8"
    content_type = response_headers.get("Content-Type", "")
    match = re.search(r"charset=([\w-]+)", content_type, re.I)
    if match:
        charset = match.group(1)

    try:
        return raw.decode(charset, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")

def _strip_html(source: str) -> str:
    source = re.sub(
        r"(?is)<(script|style|noscript|svg|header|footer|nav).*?>.*?</\1>",
        " ", source,
    )
    source = re.sub(r"(?is)<br\s*/?>", "\n", source)
    source = re.sub(r"(?is)</p\s*>", "\n\n", source)
    source = re.sub(r"(?is)<[^>]+>", " ", source)
    source = html.unescape(source)
    source = re.sub(r"[ \t]+", " ", source)
    source = re.sub(r"\n[ \t]+", "\n", source)
    source = re.sub(r"\n{3,}", "\n\n", source)
    return source.strip()

def _parse_links(source: str, limit: int = 10) -> list:
    result = []
    seen = set()

    for match in re.finditer(
        r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
        source, re.I | re.S,
    ):
        url = html.unescape(match.group(1))
        title = _strip_html(match.group(2))

        if not url.startswith(("http://", "https://")):
            continue
        if url in seen or not title:
            continue

        seen.add(url)
        result.append((title, url))

        if len(result) >= limit:
            break

    return result
    
def unwrap_ddg_url(url: str) -> str:
    """Развернуть ссылку DuckDuckGo-редиректа в реальный URL.

    DDG отдаёт ссылки вида:
        https://duckduckgo.com/l/?uddg=https%3A%2F%2Fnexusmods.com%2F...
    Возвращаем реальный URL. Если это не DDG — отдаём как есть.
    """
    if not url:
        return url

    try:
        if "duckduckgo.com/l/" not in url:
            return url

        parsed = urllib.parse.urlparse(url)
        # parse_qs уже снимает percent-encoding; второй unquote портит URL
        qs = urllib.parse.parse_qs(parsed.query)
        real = qs.get("uddg", [""])[0]
        if real:
            return real
    except Exception:
        pass

    return url

def _bing_unwrap(href: str) -> str:
    """Развернуть ссылку Bing-редиректа в реальный URL.

    Bing отдаёт ссылки вида:
        https://www.bing.com/ck/a?!&&p=...&u=a1aHR0cHM6Ly9uZXh1c21vZHMu...
    где u=a1 + base64url от настоящего URL. Если это не Bing-редирект —
    отдаём как есть.
    """
    if not href or "bing.com/ck/a" not in href:
        return href
    try:
        parsed = urllib.parse.urlparse(href)
        qs = urllib.parse.parse_qs(parsed.query)
        u = (qs.get("u") or [""])[0]
        if not u.startswith("a1"):
            return href
        b64 = u[2:]
        b64 += "=" * (-len(b64) % 4)
        real = base64.urlsafe_b64decode(b64).decode("utf-8", "replace")
        return real or href
    except Exception:
        return href

# ---------------------------------------------------------------------------
# Web tools
# ---------------------------------------------------------------------------

class WebTools:
    @staticmethod
    def search(query: str, limit: int = 10) -> list:
        """Поиск с fallback-движком.

        DDG всё чаще отдаёт captcha/anomaly-challenge (HTTP 202, ноль
        ссылок — лог MO2 05:18: «Найдено ссылок: 0»). При слабом ответе
        DDG идём в Bing: тот же GET, парсится <li class="b_algo">,
        ссылки разворачиваются через _bing_unwrap.
        """
        links = WebTools._ddg_search(query, limit)
        if len(links) >= 3:
            return links
        bing = WebTools._bing_search(query, limit)
        if bing:
            log_info(f"Bing fallback '{query[:40]}': {len(bing)} hits")
            return bing
        return links

    @staticmethod
    def _ddg_search(query: str, limit: int = 10) -> list:
        """Поиск через DuckDuckGo HTML. Использует POST — DDG
        перестал отдавать результаты через GET.
        """
        # DDG требует POST для поиска
        post_data = urllib.parse.urlencode({
            "q": query,
            "kl": "us-en",
            "df": "",
        }).encode("utf-8")

        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.9",
            "Referer": "https://html.duckduckgo.com/",
        }

        global _ddg_blocked_until
        if time.time() < _ddg_blocked_until:
            log_error("DDG: pause after captcha/anomaly, request skipped")
            return []

        try:
            source = _http_text(
                "https://html.duckduckgo.com/html/",
                headers=headers,
                timeout=15,
                method="POST",
                data=post_data,
            )
        except Exception as exc:
            log_error(f"DDG search error: {safe_error(exc)}")
            return []

        if not source or len(source) < 800:
            log_error(f"DDG: short response ({len(source)} chars)")
            return []

        # Капча/anomaly -> пауза на весь проход, не долбить DDG
        low = source.lower()
        if "captcha" in low or "anomaly" in low:
            _ddg_blocked_until = time.time() + 300
            log_error("DDG: captcha / anomaly -> 300s pause")
            return []

        links = _parse_links(source, limit)

        # Фильтруем мусор (главная DDG)
        clean: list = []
        for title, url in links:
            ul = url.lower()
            # Пропускаем саму DDG
            if "duckduckgo.com" in ul and "/l/" not in ul:
                continue
            # Разворачиваем DDG-редирект
            real_url = unwrap_ddg_url(url)
            clean.append({"title": title, "url": real_url})
            if len(clean) >= limit:
                break

        log_info(f"DDG search '{query[:40]}': {len(clean)} hits")
        return clean

    @staticmethod
    def _bing_search(query: str, limit: int = 10) -> list:
        """Bing: fallback, когда DDG за капчей. GET, парсится b_algo."""
        url = "https://www.bing.com/search?" + urllib.parse.urlencode(
            {"q": query, "setlang": "en"}
        )
        headers = {
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.9",
        }
        try:
            source = _http_text(url, headers=headers, timeout=15)
        except Exception as exc:
            log_error(f"Bing search error: {safe_error(exc)}")
            return []
        if not source or len(source) < 500:
            return []
        links: list = []
        seen = set()
        for match in re.finditer(
            r'<li class="b_algo".*?<h2>\s*<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
            source, re.I | re.S,
        ):
            real = _bing_unwrap(html.unescape(match.group(1)))
            title = _strip_html(match.group(2))
            if not real or not title or real in seen:
                continue
            if "bing.com" in real.lower() or "microsoft.com" in real.lower():
                continue
            seen.add(real)
            links.append({"title": title, "url": real})
            if len(links) >= limit:
                break
        return links

    @staticmethod
    def read_page(url: str, max_len: int = 8000) -> str:
        """Загружает страницу и возвращает plain-text (HTML удалён).

        Для nexusmods.com используется браузерный User-Agent —
        иначе Cloudflare отдаёт 403.
        """
        if not url.startswith(("http://", "https://")):
            raise ValueError(
            "only http/https URLs are allowed / разрешены только HTTP и HTTPS URL"
        )

        if "nexusmods.com" in url.lower():
            headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
                "Accept": (
                    "text/html,application/xhtml+xml,"
                    "application/xml;q=0.9,image/avif,"
                    "image/webp,*/*;q=0.8"
                ),
                "Accept-Language": "en-US,en;q=0.9",
                "Accept-Encoding": "identity",
                "Connection": "keep-alive",
                "Upgrade-Insecure-Requests": "1",
                "Sec-Fetch-Dest": "document",
                "Sec-Fetch-Mode": "navigate",
                "Sec-Fetch-Site": "none",
                "Sec-Fetch-User": "?1",
                "Cache-Control": "max-age=0",
            }
        else:
            headers = {
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/120.0.0.0 Safari/537.36"
                ),
                "Accept": (
                    "text/html,application/xhtml+xml,"
                    "application/xml;q=0.9,*/*;q=0.8"
                ),
                "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
            }

        try:
            source = _http_text(url, headers=headers, timeout=15)
        except (HttpError, urllib.error.HTTPError) as exc:
            if getattr(exc, "code", 0) == 403:
                log_error(
                    f"web_read: 403 Forbidden for {url} — Cloudflare blocks it; "
                    "use a Nexus API key"
                )
                raise RuntimeError(
                    f"{url} returned 403 — Cloudflare blocks it / страница "
                    f"вернула 403, Cloudflare блокирует. Нужен Nexus API-ключ."
                )
            raise

        if not source:
            return ""

        text = _strip_html(source)

        if "nexusmods.com" in url.lower():
            # Nexus грузит контент через JS — берём og:description
            for attr in ('property="og:description"', 'name="description"'):
                m = re.search(
                    r'<meta\s+' + re.escape(attr) +
                    r'\s+content="([^"]+)"',
                    source,
                    re.IGNORECASE,
                )
                if m:
                    desc = html.unescape(m.group(1).strip())
                    if len(desc) > 50:
                        text = desc + "\n\n" + text

        return text[:max_len]

# ---------------------------------------------------------------------------
# LLM
# ---------------------------------------------------------------------------

def tool_call_arguments_payload(args, provider: str):
    """P1-9: формат `arguments` в tool_calls-сообщениях по провайдеру.

    OpenAI-совместимые API (lmstudio/openai/vLLM и прочие) ждут `arguments`
    строкой JSON; Ollama с её нативным /api/chat принимает объект.
    """
    if (provider or "").lower() == "ollama":
        if isinstance(args, dict):
            return args
        return {"_raw": str(args)}
    try:
        return json.dumps(args, ensure_ascii=False)
    except Exception:
        return "{}"


class LLMClient:
    def __init__(
        self,
        provider: str,
        base_url: str,
        model: str,
        api_key: str = "",
        timeout: int = 120,
        max_tokens: int = 4096,
        lang: str = "ru",
    ):
        self.lang = lang if lang in ("ru", "en") else "ru"
        self.provider = provider.lower().strip()
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout = timeout
        self.max_tokens = max_tokens

    def _headers(self) -> dict:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _build_payload(self, messages: list, tools=None) -> dict:
        """P1-12: сборка payload под конкретного провайдера.

        Официальная схема Ollama /api/chat принимает температуру и лимит
        генерации только внутри `options` (temperature, num_predict), а
        поля tool_choice в ChatRequest нет вовсе; верхнеуровневые
        temperature/max_tokens для него игнорируются или отвергаются.
        OpenAI-совместимый путь (lmstudio/openai) использует текущие поля:
        temperature, max_tokens, tools, tool_choice.
        """
        max_tokens = max(int(self.max_tokens or 4096), 512)
        if self.provider == "ollama":
            payload = {
                "model": self.model,
                "messages": messages,
                "stream": False,
                "options": {
                    "temperature": 0.2,
                    "num_predict": max_tokens,
                },
                # reasoning-модели (Qwen3, DeepSeek-R1) не жгут токены
                # на thinking; нестандартных полей здесь быть не должно
                "think": False,
            }
            if tools:
                payload["tools"] = tools
            return payload
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": 0.2,
            "stream": False,
            # берём настройку, а не жёсткие 16384
            "max_tokens": max_tokens,
        }
        # Для reasoning-моделей (Gemma 4, Qwen 3, DeepSeek-R1)
        # пытаемся отключить/минимизировать thinking
        if self.provider == "lmstudio":
            payload["reasoning_effort"] = "none"
            payload["chat_template_kwargs"] = {
                "enable_thinking": False,
            }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        return payload

    def chat(
        self,
        system_prompt: str,
        user_prompt: str,
        cancel: Optional[threading.Event] = None,
        tools: Optional[list] = None,
        history: Optional[list] = None,
    ) -> dict:
        """Отправляет запрос в LLM.

        Если tools передан — используем нативный tool-calling API.
        history — продолжение tool-обмена (assistant с tool_calls и
        сообщения role="tool"), иначе провайдер не видит результатов
        предыдущих шагов. Возвращает dict: {"content", "tool_calls"}.
        """
        if cancel and cancel.is_set():
            raise InterruptedError("operation cancelled / операция отменена")

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        if history:
            messages.extend(history)

        payload = self._build_payload(messages, tools)

        if self.provider == "ollama":
            url = f"{self.base_url}/api/chat"
            response = _http_json(
                url, method="POST", payload=payload,
                headers=self._headers(), timeout=self.timeout,
                cancel=cancel, trusted=True,
            )
            msg = response.get("message", {}) or {}
            content = msg.get("content", "") or ""
            tool_calls = msg.get("tool_calls", []) or []

            # === ДИАГНОСТИКА ===
            reasoning = msg.get("reasoning", "") or msg.get("thinking", "") or ""
            log_info(
                f"Ollama response: "
                f"content={len(content)}ch, "
                f"reasoning={len(reasoning)}ch, "
                f"tool_calls={len(tool_calls)}, "
                f"all_keys={list(msg.keys())}"
            )

            # Если content пустой, но есть reasoning — вытаскиваем
            if not content and reasoning:
                log_info(
                    f"content empty, reasoning={len(reasoning)}ch — model is in "
                    f"thinking mode. max_tokens={self.max_tokens}."
                )
                content = t("llm_thinking_warning", self.lang)

            return {
                "content": content,
                "tool_calls": self._normalize_tool_calls(tool_calls),
            }

        if self.provider in ("lmstudio", "openai"):
            # OpenAI-совместимый /v1/chat/completions: LM Studio, Strata,
            # DeepSeek, OpenRouter, vLLM и прочие. Если адрес уже оканчивается
            # на /v1 — не дублируем сегмент.
            if self.base_url.endswith("/v1"):
                url = self.base_url + "/chat/completions"
            else:
                url = self.base_url + "/v1/chat/completions"
            response = _http_json(
                url, method="POST", payload=payload,
                headers=self._headers(), timeout=self.timeout,
                cancel=cancel, trusted=True,
            )
            choices = response.get("choices", [])
            if not choices:
                log_info(f"{self.provider}: empty choices")
                return {"content": "", "tool_calls": []}

            msg = choices[0].get("message", {}) or {}
            content = msg.get("content", "") or ""
            tool_calls = msg.get("tool_calls", []) or []
            reasoning = (
                msg.get("reasoning_content", "")
                or msg.get("reasoning", "")
                or ""
            )
            finish_reason = choices[0].get("finish_reason", "?")

            log_info(
                f"{self.provider} response: "
                f"content={len(content)}ch, "
                f"reasoning={len(reasoning)}ch, "
                f"tool_calls={len(tool_calls)}, "
                f"finish={finish_reason}, "
                f"all_keys={list(msg.keys())}"
            )

            if not content and reasoning:
                log_info(
                    f"content empty, reasoning={len(reasoning)}ch — model is in "
                    f"thinking mode. max_tokens={self.max_tokens}."
                )
                content = t("llm_thinking_warning", self.lang)

            return {
                "content": content,
                "tool_calls": self._normalize_tool_calls(tool_calls),
            }

        raise ValueError(
            f"unknown LLM provider {self.provider!r} / неизвестный провайдер LLM"
        )

    @staticmethod
    def _normalize_tool_calls(raw_calls: list) -> list:
        """Приводит tool_calls из Ollama/LM Studio к единому виду."""
        result = []
        for call in raw_calls or []:
            try:
                # Ollama: {"function": {"name": "...", "arguments": {...}}}
                # LM Studio: {"id": "...", "function": {"name": ..., "arguments": "..."}}
                fn = call.get("function") or {}
                name = fn.get("name") or ""
                args = fn.get("arguments") or {}

                # Arguments могут быть строкой JSON — распарсим
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except Exception:
                        args = {}

                if name:
                    result.append({
                        "id": call.get("id", f"call_{int(time.time()*1000)}"),
                        "name": name,
                        "arguments": args,
                    })
            except Exception as exc:
                log_error(f"tool_call normalize: {safe_error(exc)}")
        return result

    def test(self) -> str:
        result = self.chat(
            "You are a connectivity test assistant.",
            "Reply with exactly: OK",
        )
        return result.get("content", "")

# ---------------------------------------------------------------------------
# Мастер первичной настройки (идея 16)
# ---------------------------------------------------------------------------

TOOLCALL_TEST_TOOL = {
    "type": "function",
    "function": {
        "name": "ping",
        "description": (
            "Проверка связи. Вызови этот инструмент с пустыми аргументами."
        ),
        "parameters": {"type": "object", "properties": {}},
    },
}


def fetch_model_list(
    provider: str,
    base_url: str,
    api_key: str = "",
    timeout: int = 15,
    cancel: Optional[threading.Event] = None,
) -> list:
    """Идея 16: список моделей, доступных на эндпоинте.

    ollama: GET /api/tags -> models[].name;
    openai/lmstudio и прочие OpenAI-совместимые: GET /v1/models -> data[].id,
    при 404/405 — fallback GET /models. Возвращает список имён (может быть
    пустым). Бросает HttpError/ValueError при недоступности эндпоинта.
    """
    base = (base_url or "").strip().rstrip("/")
    if not base:
        raise ValueError("empty base URL")
    if urllib.parse.urlparse(base).scheme not in ("http", "https"):
        raise ValueError("only http/https URLs are allowed")

    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    provider = (provider or "").lower().strip()

    def get_models(url: str) -> list:
        status, body, _ = _http_request(
            url, "GET", headers=headers, timeout=timeout,
            cancel=cancel, trusted=True,
        )
        payload = json.loads(body.decode("utf-8", errors="replace"))
        models: list = []
        if isinstance(payload, dict):
            for item in payload.get("models") or []:
                if isinstance(item, dict) and item.get("name"):
                    models.append(str(item["name"]))
                elif isinstance(item, str):
                    models.append(item)
            for item in payload.get("data") or []:
                if isinstance(item, dict) and item.get("id"):
                    models.append(str(item["id"]))
                elif isinstance(item, str):
                    models.append(item)
        return models

    if provider == "ollama":
        return get_models(base + "/api/tags")

    # OpenAI-совместимый путь: /v1/models, затем fallback /models
    last_exc: Optional[Exception] = None
    for path in ("/v1/models", "/models"):
        try:
            return get_models(base + path)
        except HttpError as exc:
            last_exc = exc
            if exc.code in (404, 405) and path != "/models":
                continue
            raise
    if last_exc is not None:
        raise last_exc
    return []


def test_tool_calling(client: LLMClient) -> dict:
    """Идея 16: поддерживает ли модель нативный tool-calling.

    Отправляет запрос с одним фиктивным инструментом `ping` и проверяет,
    вернулся ли tool_calls. Ошибки transport-а не бросает — caller получает
    их в detail. Возвращает {"ok": bool, "detail": str}.
    """
    try:
        result = client.chat(
            "You are a connectivity test assistant. Use tools when asked.",
            "Call the ping tool now with empty arguments.",
            tools=[TOOLCALL_TEST_TOOL],
        )
    except Exception as exc:
        return {"ok": False, "detail": safe_error(exc)}
    calls = result.get("tool_calls") or []
    if calls:
        return {"ok": True, "detail": f"tool_calls: {len(calls)}"}
    content = str(result.get("content") or "")[:120]
    return {"ok": False, "detail": f"no tool_calls; content: {content}"}


def wizard_apply_values(
    base: Optional[dict],
    provider: str,
    url: str,
    model: str,
    api_key: str,
    safe_mode: bool,
    write_tools: bool,
) -> dict:
    """Чистая часть мастера (идея 16): собирает новые настройки.

    Отделено от GUI, чтобы логика «Завершить» тестировалась без Qt.
    Пустые provider/url/model не затирают сохранённые значения;
    setup_done всегда становится True.
    """
    values = dict(base) if base else dict(DEFAULTS)
    provider = (provider or "").strip().lower()
    if provider:
        values["llm_provider"] = provider
    url = (url or "").strip().rstrip("/")
    if url:
        values["llm_url"] = url
    model = (model or "").strip()
    if model:
        values["llm_model"] = model
    if api_key:
        values["llm_api_key"] = api_key
    values["safe_mode"] = bool(safe_mode)
    values["allow_write_tools"] = bool(write_tools)
    values["setup_done"] = True
    return values

# ---------------------------------------------------------------------------
# Nexus Mods API
# ---------------------------------------------------------------------------

class NexusAPI:
    BASE = "https://api.nexusmods.com"

    GQL_BASIC = (
        "query SearchMods($filter: ModsFilter, $count: Int) {"
        " mods(filter: $filter, count: $count) {"
        "  nodes {"
        "    modId name author"
        "    modCategory { categoryId name }"
        "  }"
        " }"
        "}"
    )

    # Сортировка выдачи: downloads по убыванию. Порядок по умолчанию
    # (свежие сверху) закапывает оригинал мода под переводы и патчи:
    # живая проба 06.12 13:40 — stem mysticism без сортировки отдавал
    # MX24 Mystic Magic Armor, а с сортировкой первой идёт оригинал
    # «Mysticism - A Magic Overhaul» (7.6 млн загрузок).
    GQL_SORT = [{"downloads": {"direction": "DESC"}}]

    # текст отчёта пробы держим константой: литералы с кириллицей внутри
    # append-вызовов запрещены UI-аудитом
    PROBE_ALL_EMPTY = (
        "ни одна форма фильтра не вернула узлов — GraphQL отключён"
    )

    def __init__(self, api_key: str, app_name: str):
        self.api_key = api_key.strip() if api_key else ""
        self.app_name = (app_name or PLUGIN_NAME).strip()
        self._last_error = ""
        self._last_call = 0.0
        self._last_body = ""
        self._wild = ""
        # проба GraphQL: 0 — поиск жив, -1 — отключён; одна за сессию
        self._flt_kind: Optional[int] = None
        self._probed = False
        self._probe_report: list = []

    # Nexus лимитит API-запросы на ключ; троттлим все вызовы одного клиента,
    # чтобы каскад из search+mod_info не упирался в 429
    _MIN_INTERVAL = 1.0

    def _throttle(self) -> None:
        now = time.monotonic()
        wait = self._MIN_INTERVAL - (now - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()

    def search(self, domain: str, query: str, count: int = 10) -> list:
        """Поиск модов через Nexus GraphQL v2.

        Пробует запрос с метаданными (downloads, endorsements, createdAt).
        Если сервер отвечает ошибкой — откатывается на базовый запрос.
        """
        self._last_error = ""

        if not self.api_key or not query:
            return []

        query = query.strip()
        if not query:
            return []

        # Расширенный запрос с метаданными
        gql_with_meta = (
            "query SearchMods($filter: ModsFilter, $sort: [ModsSort!]!, "
            "$count: Int) {"
            " mods(filter: $filter, sort: $sort, count: $count) {"
            "  nodes {"
            "    modId name author"
            "    downloads endorsements createdAt"
            "    modCategory { categoryId name }"
            "  }"
            " }"
            "}"
        )

        # Базовый запрос — если расширенный не сработает
        gql_basic = (
            "query SearchMods($filter: ModsFilter, $sort: [ModsSort!]!, "
            "$count: Int) {"
            " mods(filter: $filter, sort: $sort, count: $count) {"
            "  nodes {"
            "    modId name author"
            "    modCategory { categoryId name }"
            "  }"
            " }"
            "}"
        )

        self.probe(domain)
        if self._flt_kind is not None and self._flt_kind < 0:
            self._last_error = (
                "GraphQL: контрольный фильтр вернул 0 узлов (см. probe в логе)"
            )
            return []

        # Каскад форм на каждый запрос: стем-поиск, затем точное имя.
        # Для каждой формы: расширенный запрос, при ошибке — базовый.
        nodes, err = [], ""
        using_meta = True
        for flt in self._search_shapes(domain, query):
            nodes, err = self._post_gql(
                gql_with_meta,
                {"filter": flt, "sort": self.GQL_SORT, "count": count}
            )
            using_meta = True
            if err:
                log_info(
                    f"Nexus: advanced query rejected ({err[:80]}), "
                    "falling back to basic"
                )
                nodes, err = self._post_gql(
                    gql_basic,
                    {"filter": flt, "sort": self.GQL_SORT, "count": count}
                )
                using_meta = False
            if nodes:
                break
        if err:
            self._last_error = err
            return []
        if not nodes:
            self._last_error = (
                f"'{query}' dom={domain}: 0 nodes; data={self._last_body}"
            )
            return []

        # Конвертируем в наш формат
        out = []
        for m in nodes:
            cat = m.get("modCategory") or {}
            item = {
                "mod_id": m.get("modId"),
                "name": m.get("name", ""),
                "author": m.get("author", ""),
                "category_id": cat.get("categoryId"),
                "category_name": cat.get("name", ""),
                "downloads": 0,
                "endorsements": 0,
                "created_at": "",
            }
            if using_meta:
                item["downloads"] = int(m.get("downloads") or 0)
                item["endorsements"] = int(m.get("endorsements") or 0)
                item["created_at"] = str(m.get("createdAt") or "")
            out.append(item)

        log_info(
            f"Nexus: '{query}' -> {len(out)} mods (meta={using_meta})"
        )
        return out

    def _gql_headers(self) -> dict:
        return {
            "apikey": self.api_key,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Application-Name": self.app_name,
            "Application-Version": VERSION,
            "User-Agent": f"{self.app_name}/{VERSION}",
            "Referer": "https://www.nexusmods.com/",
            "Origin": "https://www.nexusmods.com",
        }

    def _post_gql(self, gql: str, variables: dict) -> tuple:
        """Один GraphQL-запрос; возвращает (nodes, error_text).

        Тело успешного ответа запоминается в _last_body: по нему в логе
        видно, чем сервер ответил на «0 nodes» (пустые узлы против
        отвергнутого фильтра).

        Идея 12 аудита: запрос идёт через общий _http_request — SSRF-
        проверка адреса, лимит тела ответа (_MAX_BODY_BYTES), единая
        модель ошибок HttpError. Для 429/503 — одна повторная попытка с
        учётом Retry-After (потолок 30 с), после чего ошибка отдаётся
        вызывающему в прежнем контракте (nodes, error_text).
        """
        self._throttle()
        payload = json.dumps(
            {"query": gql, "variables": variables}
        ).encode("utf-8")
        headers = self._gql_headers()
        last_err = ""
        body = b""
        for attempt in range(2):
            try:
                _status, body, _resp_headers = _http_request(
                    "https://api.nexusmods.com/v2/graphql",
                    method="POST",
                    data=payload,
                    headers=headers,
                    timeout=15,
                )
                break
            except InterruptedError:
                raise
            except HttpError as exc:
                last_err = f"HTTP {exc.code} {exc.body[:150]}"
                if exc.code in (429, 503) and attempt == 0:
                    pause = min(max(exc.retry_after, 2.0), 30.0)
                    log_error(
                        f"Nexus GraphQL {exc.code}, retry in {pause:.0f}s"
                    )
                    _sleep_cancel(pause, None)
                    self._throttle()
                    continue
                self._last_error = last_err
                return [], last_err
            except Exception as exc:
                last_err = safe_error(exc)
                self._last_error = last_err
                return [], last_err
        try:
            data = json.loads(body.decode("utf-8", errors="replace"))
        except Exception as exc:
            self._last_body = body[:200].decode("utf-8", errors="replace")
            self._last_error = f"bad JSON: {safe_error(exc)[:80]}"
            return [], self._last_error
        if "errors" in data:
            self._last_body = json.dumps(data)[:200]
            return [], str(data["errors"])[:200]
        self._last_body = json.dumps(data.get("data"))[:200]
        nodes = (
            (data.get("data", {}) or {})
            .get("mods", {}) or {}
        ).get("nodes", []) or []
        return nodes, ""

    def _search_shapes(self, domain: str, query: str) -> list:
        """Формы фильтра GraphQL по приоритету — каскад на каждый запрос.

        Схема строгая (интроспекция 06.12 09:40): name — LIST
        BaseFilterValueEqualsWildcard с op ∈ {EQUALS, NOT_EQUALS, WILDCARD},
        CONTAINS/LIKE/like/contains сервер отвергает; WILDCARD принимает, но
        возвращает пустые узлы при любом синтаксисе (живая проба
        tools/probe_shapes*.py). Рабочие primitive-ы два: nameStemmed EQUALS
        (стем-поиск по longest-токену) и name EQUALS (точное имя); обе с
        ограничением по домену игры.
        """
        q = (query or "").strip()
        dom = {"gameDomainName": [{"op": "EQUALS", "value": domain}]}
        return [
            dict(dom, nameStemmed=[{"op": "EQUALS", "value": q}]),
            dict(dom, name=[{"op": "EQUALS", "value": q}]),
        ]

    def probe(self, domain: str) -> None:
        """Один раз за сессию проверить, жив ли GraphQL-поиск вообще.

        Лог 08:17 и живая проба tools/probe_shapes*.py (06.12): форма
        фильтра жёстко валидируется схемой, WILDCARD принимается, но
        возвращает пустые узлы при любом синтаксисе — перебор «рабочей
        формы» больше не имеет смысла. Проба проверяет два контрольных
        запроса: фильтр только по домену игры (живость авторизации, домена
        и самого запроса mods) и стем-поиск по частому токену. Если
        доменный контрол чистно пуст — GraphQL отключается с записью
        в отчёт; ошибки контролов не отключают, их разберёт каскад search.
        """
        if self._probed:
            return
        self._probed = True
        self._probe_report = []
        controls = [
            ("domain", {"gameDomainName": [
                {"op": "EQUALS", "value": domain}]}),
            ("stem", {"nameStemmed": [
                {"op": "EQUALS", "value": "magic"}]}),
        ]
        alive = True
        for label, flt in controls:
            nodes, err = self._post_gql(
                self.GQL_BASIC, {"filter": flt, "count": 3}
            )
            if err:
                status = f"контроль {label}: ошибка {err[:60]}"
                log_info(f"Nexus gql probe full error {label}: {err}")
            else:
                status = f"контроль {label}: {len(nodes)} узлов"
            self._probe_report.append(status)
            log_info(f"Nexus gql probe: {status}")
            if label == "domain" and not err and not nodes:
                alive = False
        if alive:
            self._flt_kind = 0
            return
        self._flt_kind = -1
        self._probe_report.append(self.PROBE_ALL_EMPTY)
        log_info("Nexus gql probe: domain control empty, GraphQL disabled")

    def _headers(self) -> dict:
        return {
            "apikey": self.api_key,
            "Application-Name": self.app_name,
            "Application-Version": VERSION,
            "Accept": "application/json",
        }

    def validate(self) -> dict:
        if not self.api_key:
            raise ValueError(
                "Nexus API key is empty / ключ Nexus API не задан"
            )
        self._throttle()
        return _http_json(
            f"{self.BASE}/v1/users/validate.json",
            headers=self._headers(), timeout=30,
        )

    def mod_info(self, domain: str, mod_id) -> dict:
        if not self.api_key:
            raise ValueError(
                "Nexus API key is empty / ключ Nexus API не задан"
            )
        domain = urllib.parse.quote(domain.strip())
        mod_id = urllib.parse.quote(str(mod_id).strip())
        self._throttle()
        return _http_json(
            f"{self.BASE}/v1/games/{domain}/mods/{mod_id}.json",
            headers=self._headers(), timeout=8,
        )

# ---------------------------------------------------------------------------
# MCP: external server process
# ---------------------------------------------------------------------------

@dataclass
class MCPServer:
    name: str
    command: str
    process: Optional[subprocess.Popen] = None
    lines: Optional[queue.Queue] = None
    reader: Optional[threading.Thread] = None
    stderr_reader: Optional[threading.Thread] = None
    stderr_buf: str = ""
    # у встроенного сервера нет процесса: «running» — флаг активности,
    # выставляется при attach (вместе с плагином) и снимается на shutdown
    active: bool = False
    # намерение пользователя: сервер должен работать. Отличает ручной stop
    # (desired=False, watchdog не трогает) от падения процесса (desired=True,
    # running=False → watchdog перезапускает)
    desired: bool = False

    @property
    def running(self) -> bool:
        return self.active or (
            self.process is not None and self.process.poll() is None
        )

EMBEDDED_SERVER_NAME = "__embedded__"

def _split_command(command: str) -> list:
    import shlex
    return shlex.split(command, posix=(os.name != "nt"))

# ---------------------------------------------------------------------------
# Embedded MCP server
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# MO2 state helpers — проверено зондами tools/probe3-5 на реальном mobase.pyd
# (MO2 2.5.1, py312). Установленные факты:
#   * IPluginList.STATE_ACTIVE в Python API НЕТ; реальные состояния —
#     enum PluginState (active=2 / inactive=1, в некоторых сборках экспорт
#     в верхнем регистре — хелпер пробует оба варианта).
#   * Проверка состояния плагина: state(name) == PluginState.active
#     (паттерн installer_wizard); enum-члены поддерживают == | & с int.
#   * IModList.setState НЕ существует; единственный способ — setActive(name,
#     bool) (паттерн FNISTool: (state & ModState.active) != 0).
#   * IPluginList.setEnabled НЕ существует — setState(name, QFlags[PluginState]).
#   * IPluginList.setLoadOrder принимает ОДИН аргумент — полный список.
#   * dispose()/shutdown() отсутствуют во всех базовых классах плагинов —
#     MO2 их не вызывает; единственный safety-net выгрузки — atexit.
# ---------------------------------------------------------------------------

def _plugin_state_member(enabled: bool):
    """Член PluginState active/inactive; без mobase — int (2/1)."""
    ps = getattr(mobase, "PluginState", None) if mobase is not None else None
    if ps is not None:
        attrs = ("ACTIVE", "active") if enabled else ("INACTIVE", "inactive")
        for attr in attrs:
            member = getattr(ps, attr, None)
            if member is not None:
                return member
    return 2 if enabled else 1


def _is_plugin_active(state) -> bool:
    """Сравнение с PluginState.active + int-фолбэк."""
    mask = _plugin_state_member(True)
    try:
        if state == mask:
            return True
    except Exception:
        pass
    try:
        return int(state) == int(mask)
    except Exception:
        return False


def _plugin_light_flag(plugins, name: str):
    """Light-статус плагина из заголовка, а не из расширения (P2-4).

    MO2 IPluginList.isLightFlagged(name) читает реальный флаг из заголовка
    плагина: .esp может быть light (ESPFE), а .esl (xwem) — light по формату.
    Расширение .esl само по себе не является источником истины. Если API нет
    (старый mobase или заглушка) — откат к расширению .esl.

    Возвращает (is_light: bool, source: str), source — 'header' либо
    'extension' (фолбэк).
    """
    try:
        return bool(plugins.isLightFlagged(name)), "header"
    except Exception:
        return name.lower().endswith(".esl"), "extension"


def _is_mod_active(state) -> bool:
    """(state & ModState.active) != 0 (паттерн FNISTool) + int-фолбэк."""
    ms = getattr(mobase, "ModState", None) if mobase is not None else None
    mask = None
    if ms is not None:
        for attr in ("ACTIVE", "active"):
            mask = getattr(ms, attr, None)
            if mask is not None:
                break
    if mask is None:
        mask = 2
    try:
        return bool((state & mask) != 0)
    except Exception:
        pass
    try:
        return bool(int(state) & int(mask))
    except Exception:
        return False


class EmbeddedMCPTools:
    """Registry of built-in tools exposed via MCP."""

    def __init__(self, plugin: Any = None):
        self.plugin = plugin
        self._tools: dict = {}
        self._register_all()

    def set_plugin(self, plugin: Any) -> None:
        self.plugin = plugin

    def _register(
        self,
        name: str,
        description: str,
        schema: dict,
        handler: Callable[[dict], Any],
        mutating: bool = False,
    ) -> None:
        self._tools[name] = {
            "name": name,
            "description": description,
            "inputSchema": schema,
            "handler": handler,
            # mutating=True — инструмент меняет профиль/плагины MO2.
            # Такие вызовы проходят через подтверждение пользователя (P0-1).
            "mutating": bool(mutating),
        }

    def _register_all(self) -> None:
        self._register(
            "web_search",
            "Search the web via DuckDuckGo. Returns list of {title, url}.",
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer", "default": 10},
                },
                "required": ["query"],
            },
            self._web_search,
        )
        self._register(
            "web_read",
            "Fetch a URL and return its text content (HTML stripped).",
            {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "max_len": {"type": "integer", "default": 8000},
                },
                "required": ["url"],
            },
            self._web_read,
        )
        self._register(
            "list_mods",
            "Return active mods in profile priority order.",
            {"type": "object", "properties": {}},
            self._list_mods,
        )
        self._register(
            "list_plugins",
            "Return plugins with enabled state (PluginState) and load order.",
            {"type": "object", "properties": {}},
            self._list_plugins,
        )
        self._register(
            "mod_details",
            "Return metadata for a mod (state, priority). Overwrite lists are "
            "absent in MO2 2.x; use mod_conflicts for the conflict graph.",
            {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
            self._mod_details,
        )
        self._register(
            "mod_conflicts",
            "Conflict graph: which active mods overwrite each other's files "
            "(rebuilt from per-mod file trees; IModList.overwrites is absent "
            "in MO2 2.x). Args: mod (keep pairs of one mod), top (max pairs, "
            "default 15), force (rebuild ignoring cache), debug (include raw "
            "fileTree walk sample for diagnostics).",
            {
                "type": "object",
                "properties": {
                    "mod": {"type": "string"},
                    "top": {"type": "integer", "default": 15},
                    "force": {"type": "boolean", "default": False},
                    "debug": {"type": "boolean", "default": False},
                },
            },
            self._mod_conflicts,
        )
        self._register(
            "mod_conflicts_report",
            "Per-mod conflict report on top of the conflict graph: for one "
            "mod (exact or substring) which mods it overwrites and which "
            "overwrite it, with example files; without 'mod' — overview of "
            "all mods with conflicts. Args: mod (optional filter), examples "
            "(max example files per pair, default 5), force (rebuild).",
            {
                "type": "object",
                "properties": {
                    "mod": {"type": "string"},
                    "examples": {"type": "integer", "default": 5},
                    "force": {"type": "boolean", "default": False},
                },
            },
            self._mod_conflicts_report,
        )
        self._register(
            "plugin_order",
            "Current plugin load order (LOOT-style view): active plugins in "
            "load order with size, extension and light flag (from the plugin "
            "header, not the extension), plus sanity warnings "
            "(unknown/duplicate orders). Args: include_inactive (list "
            "inactive plugins too, default false).",
            {
                "type": "object",
                "properties": {
                    "include_inactive": {"type": "boolean", "default": False},
                },
            },
            self._plugin_order,
        )
        self._register(
            "read_mod_meta",
            "Return contents of a mod's meta.ini as text.",
            {
                "type": "object",
                "properties": {"name": {"type": "string"}},
                "required": ["name"],
            },
            self._read_mod_meta,
        )
        self._register(
            "set_mod_enabled",
            "Enable or disable a mod by name.",
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "enabled": {"type": "boolean"},
                },
                "required": ["name", "enabled"],
            },
            self._set_mod_enabled,
            mutating=True,
        )
        self._register(
            "set_plugin_enabled",
            "Enable or disable a plugin by filename.",
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "enabled": {"type": "boolean"},
                },
                "required": ["name", "enabled"],
            },
            self._set_plugin_enabled,
            mutating=True,
        )
        self._register(
            "set_plugin_load_order",
            "Set load order index for a plugin.",
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "index": {"type": "integer"},
                },
                "required": ["name", "index"],
            },
            self._set_plugin_load_order,
            mutating=True,
        )
        self._register(
            "search_mods",
            "Case-insensitive substring search across active mod names.",
            {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
            self._search_mods,
        )
        self._register(
            "refresh_mod_list",
            "Ask MO2 to refresh the mod/plugin lists.",
            {"type": "object", "properties": {}},
            self._refresh_mod_list,
        )

    def list(self) -> list:
        out = []
        for t in self._tools.values():
            entry = {
                "name": t["name"],
                "description": t["description"],
                "inputSchema": t["inputSchema"],
            }
            if t.get("mutating"):
                # MCP annotations: клиент видит, что инструмент деструктивен
                entry["annotations"] = {
                    "destructiveHint": True,
                    "idempotentHint": False,
                    "openWorldHint": False,
                }
            out.append(entry)
        return out

    def call(self, name: str, arguments: dict) -> Any:
        if name not in self._tools:
            raise KeyError(f"Unknown tool: {name}")
        tool = self._tools[name]
        # P0-1: мутация профиля/плагинов только через явное подтверждение
        # пользователя. Fail-closed: нет диалога/плагина — отказ.
        if tool.get("mutating"):
            # Идея 5: безопасный режим — muтирующие вызовы отклоняются
            # сразу, без диалога подтверждения (fail-closed на уровне
            # настрой­ок плагина).
            if self._safe_mode_enabled():
                log_error(
                    f"tool '{name}' refused: safe mode forbids profile changes"
                )
                raise PermissionError(
                    f"Tool '{name}' is blocked: safe mode is enabled "
                    f"(profile changes from LLM are forbidden)"
                )
            if not self._confirm_mutating(name, arguments or {}):
                raise PermissionError(
                    f"Tool '{name}' was declined by the user "
                    f"(profile changes require explicit confirmation)"
                )
        return tool["handler"](arguments or {})

    def _safe_mode_enabled(self) -> bool:
        """Идея 5: безопасный режим из настроек диалога плагина."""
        plugin = self.plugin
        dialog = getattr(plugin, "dialog", None) if plugin is not None else None
        settings = getattr(dialog, "settings", None) if dialog is not None else None
        if not isinstance(settings, dict):
            return False
        return bool(settings.get("safe_mode", False))

    def _confirm_mutating(self, name: str, args: dict) -> bool:
        """Двухшаговое подтверждение мутирующего вызова (P0-1).

        Диалог показывается в GUI-потоке: если call() пришёл из фонового
        потока (агентный цикл, HTTP-мост), запрос маршалится сигналом
        confirm_requested и ждёт результата. Любая невозможность
        подтвердить (нет плагина/диалога, таймаут, ошибка) — отказ.
        """
        plugin = self.plugin
        dialog = getattr(plugin, "dialog", None) if plugin is not None else None
        confirm = getattr(dialog, "confirm_mutating_tool", None) if dialog is not None else None
        if confirm is None:
            log_error(
                f"mutating tool '{name}' refused: no GUI dialog attached "
                f"(fail-closed)"
            )
            return False
        try:
            return bool(confirm(name, args))
        except Exception as exc:
            log_error(f"confirm_mutating_tool('{name}'): {safe_error(exc)}")
            return False

    def _web_search(self, args: dict) -> Any:
        query = str(args.get("query", "")).strip()
        if not query:
            raise ValueError("query is required")
        return WebTools.search(query, limit=int(args.get("limit", 10)))

    def _web_read(self, args: dict) -> Any:
        url = str(args.get("url", "")).strip()
        if not url:
            raise ValueError("url is required")
        return {
            "url": url,
            "text": WebTools.read_page(url, max_len=int(args.get("max_len", 8000))),
        }

    def _organizer(self):
        org = getattr(self.plugin, "organizer", None)
        if org is None:
            raise RuntimeError("MO2 organizer is not available")
        return org

    def _list_mods(self, _args: dict) -> list:
        org = self._organizer()
        mod_list = org.modList()
        try:
            names = list(mod_list.allModsByProfilePriority())
        except Exception:
            names = []

        result = []
        for name in names:
            name = str(name)
            try:
                enabled = _is_mod_active(mod_list.state(name))
            except Exception:
                enabled = True
            try:
                priority = int(mod_list.priority(name))
            except Exception:
                priority = -1
            result.append({"name": name, "enabled": enabled, "priority": priority})
        return result

    def _list_plugins(self, _args: dict) -> list:
        org = self._organizer()
        plugins = org.pluginList()
        try:
            names = list(plugins.pluginNames())
        except Exception:
            names = list(plugins)

        result = []
        for name in names:
            name = str(name)
            try:
                enabled = _is_plugin_active(plugins.state(name))
            except Exception:
                enabled = False
            try:
                order = int(plugins.loadOrder(name))
            except Exception:
                order = -1
            # PluginState принимает одно значение (active/inactive), поэтому
            # active == enabled; isActive() в Python API MO2 2.x отсутствует.
            result.append({
                "name": name,
                "enabled": enabled,
                "active": enabled,
                "load_order": order,
            })
        return result

    def _mod_details(self, args: dict) -> dict:
        org = self._organizer()
        mod_list = org.modList()
        name = str(args.get("name", "")).strip()
        if not name:
            raise ValueError("name is required")

        details: dict = {"name": name}
        try:
            details["enabled"] = _is_mod_active(mod_list.state(name))
        except Exception:
            details["enabled"] = None
        try:
            details["priority"] = int(mod_list.priority(name))
        except Exception:
            details["priority"] = None

        # IModList.overwrites()/overwritten() УДАЛЕНЫ из Python API MO2 2.x
        # (probe4: методов нет). Честно сообщаем о недоступности вместо тихого
        # пустого списка, который LLM трактовала бы как "конфликтов нет".
        details["overwrites"] = None
        details["overwritten"] = None
        details["conflict_api"] = (
            "IModList.overwrites()/overwritten() absent in MO2 2.x; conflict "
            "graph is available via mod_conflicts (per-mod fileTree walk)"
        )
        return details

    # --- Граф конфликтов без IModList.overwrites() (в MO2 2.x их НЕТ:
    # --- probe_real_mo2 — <ABSENT>). Источник истины: IModInterface.fileTree()
    # --- каждого мода (папка + содержимое архивов) плюс порядок приоритетов.
    # --- Сигнатуры fileTree/walk проверены против реального mobase.cp312
    # --- (tools/probe_conflicts.py),Semantics walk: callback(path, entry)
    # --- -> WalkReturn.CONTINUE/STOP.
    _CONFLICTS_TTL = 300.0
    _CONFLICTS_BUDGET_SEC = 20.0
    _CONFLICTS_FILES_PER_MOD = 20000

    def _active_mod_order(self) -> list:
        """Активные моды сверху вниз (top = побеждает в паре)."""
        org = self._organizer()
        mod_list = org.modList()
        try:
            names = list(mod_list.allModsByProfilePriority())
        except Exception:
            names = []
        order = []
        for name in names:
            name = str(name)
            try:
                if not _is_mod_active(mod_list.state(name)):
                    continue
            except Exception:
                pass
            order.append(name)
        return order

    def _mod_file_paths(self, mod_name: str, force: bool = False):
        """Относительные пути файлов мода.

        P1-5: единый 3-элементный контракт — (paths, note, stats). При сбое
        paths — пустой список (не None), note — текст ошибки, stats — {}.
        Раньше ошибки возвращали (None, строка) из 2 элементов, и вызывающий
        код падал на распаковке.

        Идея 13: пер-мод кэш обходов (_mod_walk_cache, TTL _CONFLICTS_TTL) —
        при пересборке графа заново обходятся только устаревшие моды;
        force=True обходит кэш.
        """
        org = self._organizer()
        cache = getattr(self, "_mod_walk_cache", None)
        if cache is None:
            cache = self._mod_walk_cache = {}
        if not force:
            ent = cache.get(mod_name)
            if ent and time.time() - ent[0] < self._CONFLICTS_TTL:
                return list(ent[1]), ent[2], dict(ent[3])
        try:
            mod = org.getMod(mod_name)
        except Exception as exc:
            return [], f"getMod: {exc}", {}
        if mod is None:
            return [], "mod not found", {}
        try:
            tree = mod.fileTree()
        except Exception as exc:
            return [], f"fileTree: {exc}", {}
        # Реальный обход (live-отчёт 2026-12-06) показал две аномалии:
        # один и тот же относительный путь встречается в fileTree мода
        # НЕСКОЛЬКО раз (несколько архивов с одинаковыми файлами), и в
        # callback попадают записи-каталоги (путь с хвостовым разделителем).
        # Дедупликация по casefold-ключу + фильтр каталогов убирают и
        # самопары (mod_a == mod_b), и раздутые счётчики.
        paths: list = []
        seen = set()
        stop = [False]
        budget = self._CONFLICTS_FILES_PER_MOD
        # Live-отчёт 2026-12-06 №2: walked=3200, но files=1 и dirs=84 —
        # у остальных записей isFile() не срабатывает (False или исключение),
        # хотя isDir() работает. Режим debug возвращает сырую выборку таких
        # записей (path/is_file/is_dir/type/err), чтобы починить по факту.
        # Live-отчёт №4 (2026-12-06): type(entry)=="IFileTree", isDir()
        # возвращает False у 3114 каталогов ( unreliable), isFile() true
        # лишь у одной записи. В debug добавляем attrs первого entry и
        # список файловых путей — чтобы выбрать надёжный признак файла
        # по факту биндинга, а не по догадке.
        stats = {"walked": 0, "files": 0, "dirs": 0, "dupes": 0,
                 "other": 0, "sample": [], "file_paths": [], "attrs": None}

        def _cb(path, entry):
            stats["walked"] += 1
            if stats["attrs"] is None:
                try:
                    stats["attrs"] = sorted(dir(entry))[:80]
                except Exception:
                    stats["attrs"] = ["<dir failed>"]
            err1 = err2 = None
            try:
                is_file = bool(entry.isFile())
            except Exception as exc:
                is_file, err1 = False, str(exc)[:60]
            try:
                is_dir = bool(entry.isDir())
            except Exception as exc:
                is_dir, err2 = False, str(exc)[:60]
            p = str(path)
            sep = p.endswith("\\") or p.endswith("/")
            # Семпл с КАЖДОЙ записи (live-отчёт №3: other=0 и пустой sample
            # при walked=3200 — таинственные записи проходили мимо обеих
            # ветвей учёта: хвостовой разделитель при isDir()==False).
            if len(stats["sample"]) < 15:
                try:
                    en = str(entry.name())
                except Exception:
                    en = None
                stats["sample"].append(
                    {"path": p[:100], "is_file": is_file, "is_dir": is_dir,
                     "type": type(entry).__name__, "err": err1 or err2,
                     "en": en})
            # Порядок проверок важен: is_file первым. У FileTreeEntry
            # (live-отчёт №5, лог mo2_llm.log) аргумент path — РОДИТЕЛЬСКАЯ
            # директория с хвостовым разделителем, имя файла в entry.name();
            # реальный путь = path + name(). Проверка «sep => каталог»
            # раньше is_file отправляла такие записи в каталоги.
            if is_file:
                # Live-отчёт №9: у файла в КОРНЕ мода родительская
                # директория — пустая строка (без хвостового разделителя),
                # без реконструкции путь оставался "" и корневые файлы
                # двух модов «конфликтовали» по пустому ключу (примеры
                # графа с "" — это оно). Реконструируем для пустого p
                # так же, как для хвостового разделителя.
                if not p or p.endswith("\\") or p.endswith("/"):
                    fname = None
                    try:
                        fname = str(entry.name())
                    except Exception:
                        fname = None
                    if fname and not fname.startswith(("\\", "/")):
                        p = p + fname
                    else:
                        try:
                            q = str(entry.path("\\"))
                        except Exception:
                            q = ""
                        if q and not (q.endswith("\\") or q.endswith("/")):
                            p = q
                if not p:
                    stats["other"] += 1
                    return _walk_continue()
            elif is_dir or sep:
                stats["dirs"] += 1
                return _walk_continue()
            else:
                stats["other"] += 1
                return _walk_continue()
            key = p.casefold()
            if key in seen:
                stats["dupes"] += 1
                return _walk_continue()
            seen.add(key)
            stats["files"] += 1
            if len(stats["file_paths"]) < 8:
                stats["file_paths"].append(p[:100])
            paths.append(p)
            if len(paths) >= budget:
                stop[0] = True
                return _walk_stop()
            return _walk_continue()

        try:
            tree.walk(_cb)
        except Exception as exc:
            return [], f"walk: {exc}", stats
        # Диагностика обхода в техническом лог (mo2_llm.log): штатный проход
        # пишет только счётчики — полные списки attrs/sample уходят в
        # ответ debug-режима, а не в лог на каждый обход (идея 13).
        log_info(
            f"conflict walk '{mod_name[:40]}': walked={stats['walked']} "
            f"files={stats['files']} dirs={stats['dirs']} "
            f"dupes={stats['dupes']} other={stats['other']}"
        )
        note = "truncated" if stop[0] else ""
        # Идея 13: успешные обходы кэшируются (ошибки уходят ранним return
        # и не кэшируются — на следующем проходе повторятся).
        cache[mod_name] = (time.time(), paths, note, stats)
        return paths, note, stats

    def _conflict_graph(self, force: bool = False):
        """(graph, order, truncated). Кэш на _CONFLICTS_TTL секунд."""
        order = self._active_mod_order()
        key = tuple(order)
        now = time.time()
        cache = getattr(self, "_conflicts_cache", None)
        if (cache and not force and cache.get("key") == key
                and now - cache.get("built", 0.0) < self._CONFLICTS_TTL):
            g = cache["graph"]
            return g, list(key), g.get("truncated", False)
        t0 = time.time()
        owners: dict = {}
        scanned = 0
        truncated = False
        totals = {"walked": 0, "files": 0, "dirs": 0, "dupes": 0, "other": 0}
        samples = []
        for name in order:
            if time.time() - t0 > self._CONFLICTS_BUDGET_SEC:
                truncated = True
                break
            paths, note, stats = self._mod_file_paths(name, force=force)
            if not paths and note and note != "truncated":
                # P1-5: mod пропущен (getMod/fileTree/walk сбой) — раньше
                # распаковка (None, строка) роняла весь скан графа
                log_error(f"conflict scan: skipped {name!r}: {note}")
                continue
            if note == "truncated":
                truncated = True
            scanned += 1
            for k in totals:
                totals[k] += stats.get(k, 0)
            if stats.get("sample"):
                samples.append({"mod": name, "sample": stats["sample"],
                                "files": stats["file_paths"],
                                "attrs": stats["attrs"]})
            for p in paths:
                owners.setdefault(p.casefold(), []).append(name)
        pairs: dict = {}
        conflicting_files = 0
        for path, mods in owners.items():
            if len(mods) < 2:
                continue
            conflicting_files += 1
            # mods идут сверху вниз: более ранний побеждает в каждой паре
            for i in range(len(mods)):
                for j in range(i + 1, len(mods)):
                    e = pairs.setdefault(
                        (mods[i], mods[j]), {"count": 0, "examples": []})
                    e["count"] += 1
                    if len(e["examples"]) < 3:
                        e["examples"].append(path)
        graph = {
            "conflicting_files": conflicting_files,
            "scanned_mods": scanned,
            "scan_totals": totals,
            "samples": samples,
            "truncated": truncated,
            "pairs": [
                {"mod_a": a, "mod_b": b, "winner": a,
                 "files": e["count"], "examples": e["examples"]}
                for (a, b), e in sorted(
                    pairs.items(), key=lambda kv: -kv[1]["count"])
            ],
        }
        self._conflicts_cache = {"key": key, "built": now, "graph": graph}
        return graph, list(key), truncated

    def _mod_conflicts(self, _args: dict) -> dict:
        args = _args or {}
        mod_filter = str(args.get("mod") or "").strip()
        try:
            top = int(args.get("top") or 15)
        except Exception:
            top = 15
        top = max(1, min(top, 100))
        force = bool(args.get("force"))
        debug = bool(args.get("debug"))
        org = self._organizer()
        mod_list = org.modList()
        try:
            total = len(list(mod_list.allModsByProfilePriority()))
        except Exception:
            total = 0
        if mod_filter:
            try:
                known = {str(n) for n in mod_list.allModsByProfilePriority()}
            except Exception:
                known = set()
            if known and mod_filter not in known:
                return {"available": False,
                        "reason": f"mod not found: {mod_filter}",
                        "total_mods": total}
        graph, order, truncated = self._conflict_graph(force=force)
        conflicts = graph["pairs"]
        if mod_filter:
            conflicts = [c for c in conflicts
                         if mod_filter in (c["mod_a"], c["mod_b"])]
        result = {
            "available": True,
            "method": ("per-mod fileTree walk + priority order; "
                       "IModList.overwrites absent in MO2 2.x"),
            "total_mods": total,
            "active_mods": len(order),
            "scanned_mods": graph["scanned_mods"],
            "scan_totals": graph["scan_totals"],
            "conflicting_files": graph["conflicting_files"],
            "truncated": truncated,
            "pairs_total": len(conflicts),
            "conflicts": conflicts[:top],
            "cache_ttl_sec": self._CONFLICTS_TTL,
        }
        # Сводка графа в технический лог: результат виден без пейста.
        log_info(
            f"conflict graph: scanned={graph['scanned_mods']} "
            f"active={len(order)} conflicting_files="
            f"{graph['conflicting_files']} pairs={len(conflicts)} "
            f"truncated={truncated} top="
            + "; ".join(
                f"{c['mod_a'][:24]}>{c['mod_b'][:24]}:{c['files']}"
                for c in conflicts[:3])
        )
        if len(order) < 2:
            result["note"] = (
                f"Only {len(order)} active mod; file conflicts require at "
                "least two active mods"
            )
        if debug:
            result["walk_sample"] = graph.get("samples", [])[:1]
        return result

    def _mod_conflicts_report(self, args: dict) -> dict:
        """Отчёт по конфликтам одного мода (или обзор всех) поверх графа."""
        args = args or {}
        mod_filter = str(args.get("mod") or "").strip()
        try:
            examples = int(args.get("examples") or 5)
        except Exception:
            examples = 5
        examples = max(0, min(examples, 20))
        force = bool(args.get("force"))
        graph, order, truncated = self._conflict_graph(force=force)
        pairs = graph["pairs"]

        if mod_filter:
            low = mod_filter.casefold()
            exact = next((m for m in order if m == mod_filter), None)
            if exact is None:
                exact = next((m for m in order if low in m.casefold()), None)
            if exact is None:
                return {
                    "available": False,
                    "reason": f"mod not found among active mods: {mod_filter}",
                    "active_mods": len(order),
                }
            mine = [c for c in pairs if exact in (c["mod_a"], c["mod_b"])]
            wins = [{"over": c["mod_b"], "files": c["files"],
                     "examples": c["examples"][:examples]}
                    for c in mine if c["mod_a"] == exact]
            loses = [{"to": c["mod_a"], "files": c["files"],
                      "examples": c["examples"][:examples]}
                     for c in mine if c["mod_b"] == exact]
            log_info(
                f"conflict report '{exact}': wins={len(wins)} "
                f"loses={len(loses)} files_won="
                f"{sum(w['files'] for w in wins)} files_lost="
                f"{sum(l['files'] for l in loses)}"
            )
            return {
                "available": True,
                "mod": exact,
                "wins": wins,
                "loses": loses,
                "files_won": sum(w["files"] for w in wins),
                "files_lost": sum(l["files"] for l in loses),
                "pairs_total": len(mine),
                "truncated": truncated,
                "note": "wins = this mod's files beat the other mod's; "
                        "loses = the other mod's files beat this one",
            }

        # обзор: суммарно по каждому моду с конфликтами
        per: dict = {}

        def _entry(name: str) -> dict:
            return per.setdefault(name, {
                "mod": name, "wins": 0, "loses": 0,
                "files_won": 0, "files_lost": 0,
            })

        for c in pairs:
            w = _entry(c["mod_a"])
            l = _entry(c["mod_b"])
            w["wins"] += 1
            w["files_won"] += c["files"]
            l["loses"] += 1
            l["files_lost"] += c["files"]
        summary = sorted(
            per.values(), key=lambda e: -(e["files_won"] + e["files_lost"])
        )
        log_info(
            f"conflict report overview: mods_with_conflicts={len(summary)} "
            f"pairs={len(pairs)} conflicting_files="
            f"{graph['conflicting_files']}"
        )
        return {
            "available": True,
            "scope": "all active mods",
            "mods_with_conflicts": summary,
            "pairs_total": len(pairs),
            "conflicting_files": graph["conflicting_files"],
            "truncated": truncated,
            "note": "pass 'mod' for a per-mod wins/loses detail with examples",
        }

    def _plugin_order(self, args: dict) -> dict:
        """Текущий load order активных плагинов + предупреждения."""
        args = args or {}
        include_inactive = bool(args.get("include_inactive"))
        org = self._organizer()
        plugins = org.pluginList()
        try:
            names = [str(p) for p in plugins.pluginNames()]
        except Exception:
            names = list(plugins)

        active: list = []
        inactive: list = []
        for name in names:
            try:
                order = int(plugins.loadOrder(name))
            except Exception:
                order = -1
            try:
                size = int(plugins.size(name))
            except Exception:
                size = -1
            item = {
                "name": name,
                "load_order": order,
                "size": size,
                # P2-4: расширение и light-статус — разные поля. Light берётся
                # из заголовка плагина (isLightFlagged), .esp может быть light.
                "extension": os.path.splitext(name)[1].lower(),
            }
            is_light, light_src = _plugin_light_flag(plugins, name)
            item["is_light"] = is_light
            item["light_source"] = light_src
            try:
                enabled = _is_plugin_active(plugins.state(name))
            except Exception:
                enabled = False
            (active if enabled else inactive).append(item)

        active.sort(key=lambda item: item["load_order"])
        warnings: list = []
        orders = [i["load_order"] for i in active if i["load_order"] >= 0]
        unknown = [i["name"] for i in active if i["load_order"] < 0]
        if unknown:
            warnings.append(
                "active plugins with unknown load order: "
                + ", ".join(unknown[:10])
            )
        if len(set(orders)) != len(orders):
            warnings.append("duplicate load orders among active plugins")
        result = {
            "available": True,
            "active_count": len(active),
            "inactive_count": len(inactive),
            "light_count": sum(1 for i in active if i["is_light"]),
            "order": active,
            "warnings": warnings,
            "note": "load order includes inactive plugins interleaved; "
                    "MO2 does not expose plugin masters via the API",
        }
        if include_inactive:
            result["inactive"] = sorted(
                inactive, key=lambda item: item["load_order"]
            )
        log_info(
            f"plugin order: active={len(active)} inactive={len(inactive)} "
            f"light={result['light_count']} warnings={len(warnings)}"
        )
        return result

    def _read_mod_meta(self, args: dict) -> str:
        org = self._organizer()
        name = str(args.get("name", "")).strip()
        if not name:
            raise ValueError("name is required")
        try:
            mod = org.getMod(name)
            mod_path = Path(mod.absolutePath())
        except Exception as exc:
            raise RuntimeError(f"Mod '{name}' not found: {exc}") from exc

        meta = mod_path / "meta.ini"
        if not meta.exists():
            return ""
        return meta.read_text(encoding="utf-8", errors="replace")[:8000]

    def _set_mod_enabled(self, args: dict) -> dict:
        org = self._organizer()
        mod_list = org.modList()
        name = str(args["name"]).strip()
        enabled = bool(args["enabled"])
        # IModList.setState НЕ существует (probe4) — единственный способ:
        # setActive(name, bool) (паттерн FNISTool).
        set_active = getattr(mod_list, "setActive", None)
        if set_active is None:
            raise RuntimeError("IModList.setActive unavailable in this MO2 build")
        set_active(name, enabled)
        return {"name": name, "enabled": enabled}

    def _set_plugin_enabled(self, args: dict) -> dict:
        org = self._organizer()
        plugin_list = org.pluginList()
        name = str(args["name"]).strip()
        enabled = bool(args["enabled"])
        # IPluginList.setEnabled НЕ существует — setState(name, QFlags[PluginState])
        # (probe4). Передаём enum-член; если кастер его отверг — int-фолбэк.
        value = _plugin_state_member(enabled)
        try:
            plugin_list.setState(name, value)
        except TypeError:
            plugin_list.setState(name, int(value))
        return {"name": name, "enabled": enabled}

    def _set_plugin_load_order(self, args: dict) -> dict:
        org = self._organizer()
        plugin_list = org.pluginList()
        name = str(args["name"]).strip()
        index = int(args["index"])
        # setLoadOrder принимает ОДИН аргумент — полный список load order
        # (probe4); отдельного "move to index" нет. Восстанавливаем текущий
        # порядок через loadOrder(plugin) -> int, переставляем цель и пишем
        # список целиком.
        names = [str(p) for p in plugin_list.pluginNames()]
        indexed = []
        for pos, plugin_name in enumerate(names):
            try:
                order = int(plugin_list.loadOrder(plugin_name))
            except Exception:
                order = len(names) + pos
            indexed.append((order, plugin_name))
        indexed.sort(key=lambda item: item[0])
        order = [plugin_name for _, plugin_name in indexed]
        if name in order:
            order.remove(name)
        target = max(0, min(index, len(order)))
        order.insert(target, name)
        plugin_list.setLoadOrder(order)
        return {"name": name, "load_order": target}

    def _search_mods(self, args: dict) -> list:
        query = str(args.get("query", "")).strip().lower()
        if not query:
            return []
        org = self._organizer()
        mod_list = org.modList()
        try:
            names = [str(n) for n in mod_list.allModsByProfilePriority()]
        except Exception:
            names = []
        return [n for n in names if query in n.lower()]

    def _refresh_mod_list(self, _args: dict) -> dict:
        try:
            self._organizer().refreshModList()
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

class EmbeddedMCPServer:
    """MCP JSON-RPC handler over the built-in tool registry."""

    PROTOCOL_VERSION = "2024-11-05"
    SERVER_NAME = "mo2-llm-embedded"
    SERVER_VERSION = VERSION

    def __init__(self, tools: EmbeddedMCPTools):
        self.tools = tools

    def handle(self, message: dict) -> Optional[dict]:
        method = message.get("method")
        request_id = message.get("id")
        is_notification = request_id is None

        try:
            if method == "initialize":
                result: Any = {
                    "protocolVersion": self.PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": {
                        "name": self.SERVER_NAME,
                        "version": self.SERVER_VERSION,
                    },
                }
            elif method in ("notifications/initialized", "initialized"):
                return None
            elif method == "tools/list":
                result = {"tools": self.tools.list()}
            elif method == "tools/call":
                params = message.get("params") or {}
                tool_name = params.get("name")
                arguments = params.get("arguments") or {}
                try:
                    value = self.tools.call(tool_name, arguments)
                    result = {
                        "content": [{"type": "text", "text": _to_json_text(value)}],
                        "isError": False,
                    }
                except Exception as exc:
                    result = {
                        "content": [{
                            "type": "text",
                            "text": f"{type(exc).__name__}: {exc}",
                        }],
                        "isError": True,
                    }
            elif method == "ping":
                result = {}
            else:
                if is_notification:
                    return None
                return {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {
                        "code": -32601,
                        "message": f"Method not found: {method}",
                    },
                }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {
                    "code": -32603,
                    "message": f"{type(exc).__name__}: {exc}",
                },
            }

        if is_notification:
            return None
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

def _to_json_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, indent=2)

# ---------------------------------------------------------------------------
# LLM tool-call parsing (XML-like format)
# ---------------------------------------------------------------------------

TOOL_CALL_RE = re.compile(
    r"<tool_call>\s*(\{.*?\})\s*</tool_call>",
    re.S | re.I,
)

def strip_tool_calls(text: str) -> str:
    """Убрать из ответа блоки tool_call (для показа пользователю)."""
    return TOOL_CALL_RE.sub("", text or "").strip()
    
def build_probe_script(output_path: str) -> str:
    """Сгенерировать Pascal-скрипт, который собирает конфликты профиля."""
    safe_path = str(output_path).replace("\\", "/").replace("'", "''")

    L: list = []
    L.append("unit MO2LLMProbe;")
    L.append("")
    L.append("var")
    L.append("  LogList: TStringList;")
    L.append("  PairKeys: TStringList;")
    L.append("  OutputPath: string;")
    L.append("")
    L.append("function Initialize: integer;")
    L.append("begin")
    L.append("  Result := 0;")
    L.append("  LogList := TStringList.Create;")
    L.append("  PairKeys := TStringList.Create;")
    L.append("  PairKeys.Sorted := True;")
    L.append("  PairKeys.Duplicates := dupIgnore;")
    L.append(f"  OutputPath := '{safe_path}';")
    L.append("  AddMessage('Probe initialized');")
    L.append("end;")
    L.append("")
    L.append("function Process(e: IInterface): integer;")
    L.append("var")
    L.append("  sig: string;")
    L.append("  base: IInterface;")
    L.append("  cnt, i, j: integer;")
    L.append("  plugins: TStringList;")
    L.append("  pname, a, b: string;")
    L.append("begin")
    L.append("  Result := 0;")
    L.append("  sig := Signature(e);")
    L.append("  if sig = 'TES4' then Exit;")
    L.append("  if not SameText(GetFileName(e), GetFileName(MasterOrSelf(e))) then Exit;")
    L.append("  base := MasterOrSelf(e);")
    L.append("  cnt := OverrideCount(base);")
    L.append("  if cnt < 1 then Exit;")
    L.append("")
    L.append("  plugins := TStringList.Create;")
    L.append("  plugins.Sorted := True;")
    L.append("  plugins.Duplicates := dupIgnore;")
    L.append("  plugins.Add(GetFileName(base));")
    L.append("  for i := 0 to cnt - 1 do begin")
    L.append("    pname := GetFileName(OverrideByIndex(base, i));")
    L.append("    plugins.Add(pname);")
    L.append("  end;")
    L.append("")
    L.append("  if plugins.Count >= 2 then begin")
    L.append("    for i := 0 to plugins.Count - 2 do begin")
    L.append("      a := plugins[i];")
    L.append("      for j := i + 1 to plugins.Count - 1 do begin")
    L.append("        b := plugins[j];")
    L.append("        // one line per plugin pair — no duplicated records in the report")
    L.append("        if PairKeys.IndexOf(sig + '|' + a + '|' + b) = -1 then begin")
    L.append("          PairKeys.Add(sig + '|' + a + '|' + b);")
    L.append("          LogList.Add('C|' + sig + '|' + a + '|' + b);")
    L.append("        end;")
    L.append("      end;")
    L.append("    end;")
    L.append("  end;")
    L.append("")
    L.append("  plugins.Free;")
    L.append("end;")
    L.append("")
    L.append("function Finalize: integer;")
    L.append("begin")
    L.append("  Result := 0;")
    L.append("  try")
    L.append("    LogList.SaveToFile(OutputPath);")
    L.append("    AddMessage('Probe saved to ' + OutputPath + ' (' + IntToStr(LogList.Count) + ' pairs)');")
    L.append("  except")
    L.append("    AddMessage('Failed to save probe output');")
    L.append("  end;")
    L.append("  LogList.Free;")
    L.append("  PairKeys.Free;")
    L.append("end;")
    L.append("")
    L.append("end.")

    return "\n".join(L)

# ---------------------------------------------------------------------------
# MCP client (external + embedded)
# ---------------------------------------------------------------------------

class MCPClient:
    def __init__(self) -> None:
        self.servers: dict = {}
        self.lock = threading.Lock()
        self.embedded_server: Optional[EmbeddedMCPServer] = None
        self._req_seq = 0

    def _next_request_id(self) -> int:
        """Монотонный id (под self.lock) — time.time() может совпасть."""
        self._req_seq += 1
        return self._req_seq

    def attach_embedded(self, server: EmbeddedMCPServer) -> None:
        self.embedded_server = server
        if EMBEDDED_SERVER_NAME not in self.servers:
            self.servers[EMBEDDED_SERVER_NAME] = MCPServer(
                EMBEDDED_SERVER_NAME, "__embedded__"
            )
        # встроенный сервер стартует вместе с плагином (init) и гасится
        # через stop() в _shutdown — вручную жать «Запустить» не нужно
        self.servers[EMBEDDED_SERVER_NAME].active = True
        self.servers[EMBEDDED_SERVER_NAME].desired = True

    def is_embedded(self, name: str) -> bool:
        srv = self.servers.get(name)
        return srv is not None and srv.command == "__embedded__"

    def add(self, name: str, command: str) -> None:
        if not name.strip():
            raise ValueError(
                "MCP server name is empty / Имя MCP-сервера пустое"
            )
        if not command.strip():
            raise ValueError(
                "MCP server command is empty / Команда MCP-сервера пустая"
            )
        self.servers[name] = MCPServer(name, command)

    def remove(self, name: str) -> None:
        if name == EMBEDDED_SERVER_NAME:
            return
        self.stop(name)
        self.servers.pop(name, None)

    def start(self, name: str) -> None:
        if self.is_embedded(name):
            self.servers[name].active = True
            self.servers[name].desired = True
            return
        server = self.servers[name]
        if server.running:
            return

        args = _split_command(server.command)
        creation_flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        server.lines = queue.Queue()
        server.process = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creation_flags,
        )
        server.stderr_buf = ""
        server.reader = threading.Thread(
            target=self._read_stdout, args=(server,),
            daemon=True, name=f"mcp-out-{name}",
        )
        server.reader.start()
        server.stderr_reader = threading.Thread(
            target=self._drain_stderr, args=(server,),
            daemon=True, name=f"mcp-err-{name}",
        )
        server.stderr_reader.start()
        time.sleep(0.15)
        if server.process.poll() is not None:
            raise RuntimeError(
                "MCP server exited immediately after start / "
                "MCP-сервер завершился сразу после запуска: "
                f"{server.stderr_buf[:400]}"
            )

        # initialize/initialized — многие серверы требуют handshake
        try:
            self.request(name, "initialize", {
                "protocolVersion": EmbeddedMCPServer.PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": {"name": PLUGIN_NAME, "version": VERSION},
            }, timeout=10)
            self.notify(name, "notifications/initialized")
        except Exception as exc:
            log_error(f"MCP handshake '{name}': {safe_error(exc)}")
            if server.process.poll() is not None:
                raise RuntimeError(
                    f"MCP server '{name}' does not answer initialize / "
                    f"MCP-сервер '{name}' не отвечает на initialize: "
                    f"{server.stderr_buf[:400]}"
                )
        server.desired = True

    def _read_stdout(self, server: MCPServer) -> None:
        try:
            while True:
                line = server.process.stdout.readline()
                if not line:
                    server.lines.put(None)
                    return
                try:
                    server.lines.put(json.loads(line))
                except json.JSONDecodeError:
                    continue
        except Exception as exc:
            log_error(f"MCP stdout reader: {safe_error(exc)}")
            try:
                server.lines.put(None)
            except Exception:
                pass

    def _drain_stderr(self, server: MCPServer) -> None:
        """Полный сброс stderr: неполный stderr может deadlockить ребёнка."""
        try:
            while True:
                chunk = server.process.stderr.read(512)
                if not chunk:
                    return
                if len(server.stderr_buf) < 4000:
                    server.stderr_buf += chunk
        except Exception:
            pass

    def notify(self, name: str, method: str, params: Optional[dict] = None) -> None:
        server = self.servers.get(name)
        if not server or not server.running or server.process is None:
            return
        message = {
            "jsonrpc": "2.0",
            "method": method,
            "params": params or {},
        }
        with self.lock:
            try:
                server.process.stdin.write(json.dumps(message) + "\n")
                server.process.stdin.flush()
            except Exception as exc:
                log_error(f"MCP notify: {safe_error(exc)}")

    def stop(self, name: str) -> None:
        if self.is_embedded(name):
            self.servers[name].active = False
            self.servers[name].desired = False
            return
        server = self.servers.get(name)
        if not server:
            return
        server.desired = False
        if not server.process:
            return
        if server.process.poll() is None:
            server.process.terminate()
            try:
                server.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                server.process.kill()
        for t in (server.reader, server.stderr_reader):
            if t is not None:
                try:
                    t.join(2.0)
                except Exception:
                    pass
        server.process = None
        server.reader = None
        server.stderr_reader = None

    def request(
        self,
        name: str,
        method: str,
        params: Optional[dict] = None,
        timeout: int = 20,
        cancel: Optional[threading.Event] = None,
    ) -> Any:
        # P1-7: отмена до открытия запроса и на каждой итерации ожидания.
        _check_cancel(cancel)
        if self.is_embedded(name):
            if self.embedded_server is None:
                raise RuntimeError(
                "Embedded MCP server is not attached / "
                "Встроенный MCP-сервер не подключён"
            )
            with self.lock:
                request_id = self._next_request_id()
            # P1-8: не держим глобальный лок во время исполнения встроенного
            # инструмента — handle() может маршалиться в GUI-поток
            # (диспетчер) и занимать время; остальные запросы и уведомления
            # не должны вставать в очередь за ним.
            response = self.embedded_server.handle({
                "jsonrpc": "2.0",
                "id": request_id,
                "method": method,
                "params": params or {},
            })
            if response is None:
                return None
            if "error" in response:
                raise RuntimeError(str(response["error"]))
            return response.get("result")

        server = self.servers[name]
        if not server.running:
            raise RuntimeError(
                "MCP server is not running / MCP-сервер не запущен"
            )
        lines = server.lines
        if lines is None:
            raise RuntimeError(
                "MCP server is not running / MCP-сервер не запущен"
            )

        deadline = time.time() + timeout
        with self.lock:
            request_id = self._next_request_id()
            message = {
                "jsonrpc": "2.0",
                "id": request_id,
                "method": method,
                "params": params or {},
            }
            try:
                server.process.stdin.write(json.dumps(message) + "\n")
                server.process.stdin.flush()
            except Exception as exc:
                raise RuntimeError(
                    f"MCP server closed stdin / MCP-сервер закрыл stdin: "
                    f"{safe_error(exc)}"
                ) from exc
        # P1-8: ждём ответ БЕЗ глобального лока — конкурентные запросы к
        # другим серверам и уведомления не встают в очередь за этим вызовом.
        while True:
            _check_cancel(cancel)
            remaining = deadline - time.time()
            if remaining <= 0:
                raise TimeoutError(
                    f"MCP request timeout / таймаут MCP-запроса: {method}"
                )
            try:
                # P1-7: короткий интервал — отмена срабатывает < 1 с,
                # а не через 5 с ожидания ответа сервера
                response = lines.get(timeout=min(remaining, 0.5))
            except queue.Empty:
                continue
            if response is None:
                stderr = server.stderr_buf[:300]
                raise RuntimeError(
                    f"MCP server exited / MCP-сервер завершил работу"
                    f"{(': ' + stderr if stderr else '')}"
                )
            if response.get("id") != request_id:
                continue
            if "error" in response:
                raise RuntimeError(str(response["error"]))
            return response.get("result")

    def tools_list(self, name: str,
                   cancel: Optional[threading.Event] = None) -> Any:
        return self.request(name, "tools/list", cancel=cancel)

    def tools_call(
        self,
        name: str,
        tool_name: str,
        arguments: dict,
        cancel: Optional[threading.Event] = None,
    ) -> Any:
        return self.request(
            name,
            "tools/call",
            {"name": tool_name, "arguments": arguments},
            cancel=cancel,
        )

# ---------------------------------------------------------------------------
# xEdit patch generation
# ---------------------------------------------------------------------------

class PatchGenerator:
    @staticmethod
    def generate(
        patch_name: str,
        plugins: list,
        output_dir: Optional[str] = None,
        make_esl: bool = False,
    ) -> str:
        plugins = [p.strip() for p in plugins if p.strip()]
        if not plugins:
            raise ValueError("No plugins selected / Не выбран ни один плагин")

        output_dir = output_dir or tempfile.gettempdir()
        Path(output_dir).mkdir(parents=True, exist_ok=True)

        safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", patch_name)
        if not safe_name.lower().endswith(".pas"):
            safe_name += ".pas"

        path = Path(output_dir) / safe_name

        # TStringList.Text с запятыми между литералами — невалидный Pascal
        add_lines = "".join(
            f"  SelectedPlugins.Add('{p.replace(chr(39), chr(39) * 2)}');\n"
            for p in plugins
        )
        patch_file = safe_patch_file_name(patch_name, make_esl)

        # probeAB: AddNewFileName('...esl') does not set the light flag on its
        # own (auto flag=0), but SetIsESL(file, True) sets it (readback -1).
        esl_flag = (
            "  try\n"
            "    SetIsESL(PatchFile, True);\n"
            "    AddMessage('ESL flag set');\n"
            "  except\n"
            "    AddMessage('WARNING: could not set the ESL flag');\n"
            "  end;\n"
            if make_esl else ""
        )

        script = (
            "unit UserScript;\n\n"
            "var\n"
            "  PatchFile: IInterface;\n"
            "  SelectedPlugins: TStringList;\n"
            "  gCopied: integer;\n\n"
            "function Initialize: integer;\n"
            "begin\n"
            "  Result := 0;\n"
            "  gCopied := 0;\n"
            "  SelectedPlugins := TStringList.Create;\n"
            f"{add_lines}\n"
            f"  PatchFile := AddNewFileName('{patch_file}');\n"
            "  if not Assigned(PatchFile) then begin\n"
            "    AddMessage('Failed to create the patch file');\n"
            "    Result := 1;\n"
            "    Exit;\n"
            "  end;\n\n"
            f"{esl_flag}"
            f"  AddMessage('Patch created: {patch_file}');\n"
            "  AddMessage('Winner is resolved by WinningOverride');\n"
            "end;\n\n"
            "function IsSelectedFile(f: IInterface): boolean;\n"
            "var\n"
            "  i: integer;\n"
            "begin\n"
            "  Result := False;\n"
            "  for i := 0 to SelectedPlugins.Count - 1 do\n"
            "    if SameText(GetFileName(f), SelectedPlugins[i]) then begin\n"
            "      Result := True;\n"
            "      Exit;\n"
            "    end;\n"
            "end;\n\n"
            "function Process(e: IInterface): integer;\n"
            "var\n"
            "  winner: IInterface;\n"
            "  cp: IInterface;\n"
            "begin\n"
            "  Result := 0;\n\n"
            "  if Signature(e) = 'TES4' then\n"
            "    Exit;\n\n"
            "  winner := WinningOverride(e);\n\n"
            "  if not Assigned(winner) then\n"
            "    Exit;\n\n"
            "  if GetFileName(winner) = GetFileName(e) then\n"
            "    Exit;\n\n"
            "  if not IsSelectedFile(GetFile(e)) then\n"
            "    Exit;\n\n"
            "  AddRequiredElementMasters(winner, PatchFile, False);\n"
            "  try\n"
            "    cp := wbCopyElementToFile(winner, PatchFile, False, True);\n"
            "    if Assigned(cp) then begin\n"
            "      gCopied := gCopied + 1;\n"
            "      AddMessage(\n"
            "        'Copied record ' + IntToHex(FormID(e), 8) +\n"
            "        ' from ' + GetFileName(winner)\n"
            "      );\n"
            "    end\n"
            "    else\n"
            "      AddMessage('SKIP copy (collision): ' + IntToHex(FormID(winner), 8));\n"
            "  except\n"
            "    AddMessage('SKIP copy (error): ' + IntToHex(FormID(winner), 8));\n"
            "  end;\n"
            "end;\n\n"
            "function Finalize: integer;\n"
            "begin\n"
            "  Result := 0;\n"
            "  SelectedPlugins.Free;\n"
            "  if gCopied = 0 then begin\n"
            "    AddMessage('WARNING: no records copied - the patch is empty');\n"
            "    Result := 1;\n"
            "  end;\n"
            "  AddMessage('Patch generation finished: copied ' + IntToStr(gCopied));\n"
            "end;\n\n"
            "end.\n"
        )

        path.write_text(script, encoding="utf-8")
        return str(path)

# ---------------------------------------------------------------------------
# Workers
# ---------------------------------------------------------------------------

class Worker(QThread):
    finished = pyqtSignal(object)
    error = pyqtSignal(str)
    progress = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(self, function: Callable[[], Any]):
        super().__init__()
        self.function = function
        self.cancel_event = threading.Event()

    def cancel(self) -> None:
        self.cancel_event.set()

    def run(self) -> None:
        try:
            result = self.function()
        except InterruptedError:
            self.cancelled.emit()
        except Exception as exc:
            log_error(safe_error(exc))
            self.error.emit(safe_error(exc))
        else:
            # раньше при отмене сигнал не эмитился вовсе -> прогресс-бар висел
            if self.cancel_event.is_set():
                self.cancelled.emit()
            else:
                self.finished.emit(result)

# ---------------------------------------------------------------------------
# Translations
# ---------------------------------------------------------------------------

TEXT = {
    "ru": {
        "chat": "Чат",
        "prompt": "Системный промпт",
        "mcp": "MCP-серверы",
        "connection": "Подключение",
        "patch": "Создание патчей",
        "send": "Отправить",
        "scan": "Сканировать моды",
        "save": "Сохранить",
        "reset": "Сбросить",
        "test": "Проверить соединение",
        "nexus_test": "Проверить Nexus API",
        "close": "Закрыть",
        "cancel": "Отмена",
        "autoselect_confirm_title": "Применить ответ модели?",
        "autoselect_confirm_text": (
            "Модель предложила победителей — это рекомендация. "
            "Изменения будут применены только после подтверждения:"
        ),
        "autoselect_yes": "Применить изменения",
        "autoselect_no": "Оставить как есть",
        "log_changes_preview_title": (
            "Предлагаемые изменения (текущий → предлагаемый):"
        ),
        "log_autoselect_canceled": (
            "Автовыбор отменён пользователем — дерево не изменено."
        ),
        "language": "Язык",
        "provider": "Провайдер",
        "url": "Base URL",
        "model": "Модель",
        "api_key": "API Key",
        "timeout": "Таймаут",
        "nexus": "Nexus Mods API",
        "app_name": "Название приложения",
        "add": "Добавить сервер",
        "start": "Запустить",
        "stop": "Остановить",
        "tools": "Список инструментов",
        "server_name": "Имя",
        "command": "Команда",
        "xedit": "Путь к xEdit",
        "browse": "Обзор",
        "patch_name": "Имя патча",
        "esl": "Создать как ESL",
        "plugins": "Плагины",
        "load_selected": "Загрузить выделенные",
        "generate": "Сгенерировать патч",
        "run_xedit": "Запустить в xEdit",
    },
    "en": {
        "chat": "Chat",
        "prompt": "System Prompt",
        "mcp": "MCP Servers",
        "connection": "Connection",
        "patch": "Patch Builder",
        "send": "Send",
        "scan": "Scan mods",
        "save": "Save",
        "reset": "Reset",
        "test": "Test connection",
        "nexus_test": "Test Nexus API",
        "close": "Close",
        "cancel": "Cancel",
        "autoselect_confirm_title": "Apply model answer?",
        "autoselect_confirm_text": (
            "The model suggested winners — this is a recommendation. "
            "Changes are applied only after your confirmation:"
        ),
        "autoselect_yes": "Apply changes",
        "autoselect_no": "Keep as is",
        "log_changes_preview_title": (
            "Proposed changes (current → proposed):"
        ),
        "log_autoselect_canceled": (
            "Auto-selection canceled by user — tree unchanged."
        ),
        "language": "Language",
        "provider": "Provider",
        "url": "Base URL",
        "model": "Model",
        "api_key": "API Key",
        "timeout": "Timeout",
        "nexus": "Nexus Mods API",
        "app_name": "Application name",
        "add": "Add server",
        "start": "Start",
        "stop": "Stop",
        "tools": "List tools",
        "server_name": "Name",
        "command": "Command",
        "xedit": "xEdit path",
        "browse": "Browse",
        "patch_name": "Patch name",
        "esl": "Create as ESL",
        "plugins": "Plugins",
        "load_selected": "Load selected",
        "generate": "Generate patch",
        "run_xedit": "Run in xEdit",
    },
}

# --- дополнено: статусы, ошибки, tooltips, заголовки, промпты ---
TEXT_EXTRA = {
    "ru": {
        "advanced": "Дополнительно",
        "patches_tab": "Патчи",
        "step1": "Шаг 1. Выберите плагины, между которыми конфликт (2–5)",
        "open_report": "📂 Открыть отчёт",
        "tip_open_report": "Открыть probe-отчёт в текстовном редакторе",
        "reset_winners": "Сбросить всех",
        "cat_all_rows": "вся категория",
        "policies_active_col": "Активно",
        "rules_count_col": "Правил",
        "policies_rules_label": "Правила выбранной политики:",
        "adv_header": "<b>Продвинутый режим (JSON-политики)</b><br><small>Прямое редактирование политик в папке policies. Используйте, если wizard не покрывает нужный сценарий.</small>",
        "open_policies_folder": "📂 Открыть папку",
        "log_enrich_off": "=== Обогащение отключено ===",
        "log_enrich_on": "=== Обогащаем описания (Nexus + Web) ===",
        "log_bg_note": "Запросы идут в фоне, UI должен остаться отзывчивым...",
        "log_llm_auto_header": "=== LLM-автовыбор ===",
        "log_fetching_desc": "Получаем описания модов...",
        "log_send_llm": "=== Отправляем в LLM ===",
        "log_wait_llm": "=== Ожидаем ответ ===",
        "log_llm_answer": "=== Ответ LLM ===",
        "log_enrich_result": "=== Результат обогащения ===",
        "log_parsed_groups": "Распознано категорий в ответе: {n}",
        "log_no_lines": "⚠ Не удалось распознать ни одной строки ответа.",
        "log_known_desc": "  Встроенное описание (официальный мастер): {n}",
        "log_desc_search_skipped": "  Поиск описаний (Nexus/Web) не выполнялся: описания уже закрыты кэшем/встроенными.",
        "log_autoselect_no_desc": "Описаний выбранных плагинов нет — автовыбор невозможен: GraphQL-поиск не дал кандидатов, DDG за капчей, кэш описаний пуст. Проверьте ключ Nexus API.",
        "log_autoselect_names_only": "Описаний нет — LLM выбирает по именам плагинов; надёжность ниже, чем при наличии описаний.",
        "log_no_lines_hint": "Подсказка: если описания не получены, LLM обязан отказаться (правило 3 промпта); проверьте каскад описаний выше.",
        "log_gate_failopen": "  Gate категорий отфильтровал все группы при наличии конфликтов ({n}) — отправляем все (согласованность с деревом).",
        "log_desc_summary": "  Источники описаний: кэш {cache}, встроенные {known}, Nexus {nexus}, Web {web}, без описания {missing}.",
        "log_desc_missing_list": "  Без описания: {names} — LLM обязан отказаться по правилу 3.",
        "llm_group_not_conflict": "  пропущено: категория '{group}' отсутствует среди конфликтов выбранных плагинов",
        "log_unanswered_cats": "  Категории конфликтов без ответа LLM: {names} — остаются «— не трогать —».",
        "log_applied_none_detail": "  Победители в ответе: {winners}; категории в дереве: {tree}. Ответ не соответствует конфликтам.",
        "log_applied_sig": "✓ LLM-автовыбор: {n} сигнатур",
        "log_check_tree": "Проверьте дерево. При необходимости — настройте победителя для отдельной сигнатуры.",
        "log_applied_none": "⚠ Ответ распознан, но ни одна сигнатура не применена. Проверьте, что категории из ответа есть в дереве.",
        "log_no_desc_llm": "Описания не получены. LLM ответит на основе своих знаний.",
        "log_rules_in_patch": "Правил в патче: {n}",
        "log_rule_line": "  {sig}: pick_from {src}",
        "err_no_winners_manual": "Ни один победитель не выбран. Нажмите «🎯 Автовыбор по данным» или выберите вручную в dropdown-ах.",
        "err_select_policy": "Выберите политику в таблице",
        "err_xedit_path": "Путь к SSEEdit не задан или файл не найден",
        "err_xedit_step3": "Укажите путь к SSEEdit в шаге 3",
        "err_generate_first": "Сначала нажмите «⚙️ Сгенерировать патч»",
        "err_no_policy": "Не выбрана ни одна политика",
        "err_deps_missing": "Не все зависимости найдены",
        "err_deps_cycle": "Циклы зависимостей — генерация остановлена",
        "err_worker_busy": "Операция уже выполняется",
        "err_bad_json": "Некорректный JSON аргументов: {err}",
        "prompt_saved": "Системный промпт сохранён",
        "worker_cancelled_status": "Отмена...",
        "log_wait_tick": "  ... {n} сек, ждём",
        "log_probe_header": "=== Анализ профиля ===",
        "log_probe_script": "Скрипт: {path}",
        "log_probe_report": "Отчёт: {path}",
        "log_probe_launch": "Запуск SSEdit (может занять 2-3 минуты)...",
        "log_probe_window_note": "ВАЖНО: если появится окно SSEdit с выбором плагинов — выберите свои и нажмите OK.",
        "log_launch_error": "ОШИБКА запуска: {err}",
        "log_process_none": "ОШИБКА: MO2 вернул None. Возможно, SSEdit уже запущен.",
        "log_waiting_report": "SSEEdit запущен, ждём файл отчёта...",
        "log_report_ready": "Отчёт готов: {size} байт за {n} сек",
        "log_report_size": "Размер отчёта: {size} байт",
        "log_report_pairs": "Уникальных конфликтных пар: {n}",
        "log_report_read_error": "ОШИБКА чтения отчёта: {err}",
        "probe_no_conflicts": "Конфликтов не найдено.",
        "probe_no_conflicts_note": "Это значит: ваши плагины не правят одни и те же FormID.",
        "probe_file_conflict_note": "Возможно, конфликт на уровне файлов (meshes/textures) — решается приоритетом в MO2, не через xEdit.",
        "probe_table_header": "Sig / Записей / Плагин A / Плагин B",
        "probe_top_plugins": "Плагины с наибольшим числом категорий конфликтов:",
        "probe_plugin_line": "  {plugin}: {n} категорий ({sigs})",
        "probe_analyzed": "✓ Профиль проанализирован: {ts}\nУникальных конфликтных пар: {pairs}",
        "probe_stale": "⚠ Кэш анализа устарел: список плагинов изменился — обновите анализ (⟳).",
        "err_probe_stale": "Анализ конфликтов отсутствует или устарел. Сначала выполните анализ (⟳), затем повторите выбор.",
        "report_missing": "Отчёт ещё не создан. Нажмите «🔍 Обновить анализ».",
        "log_patch_header": "=== Запуск xEdit ===",
        "log_patch_script": "Скрипт: {path}",
        "log_wait_target": "Ждём файл: {path}",
        "log_launching": "Запуск SSEdit...",
        "log_waiting_esp": "SSEEdit запущен, ждём появления файла в Overwrite...",
        "log_esp_appeared": "  Файл появился: {name} ({size} байт)",
        "log_patch_ready": "✓ SSEdit завершён, файл создан: {size} байт",
        "log_apply_hint": "Теперь нажмите «📦 Применить в MO2»",
        "log_overwrite": "Overwrite: {path}",
        "log_overwrite_missing": "Папка Overwrite не найдена: {path}",
        "log_overwrite_read_error": "Не удалось прочитать Overwrite: {err}",
        "log_overwrite_files": "Файлов в Overwrite: {n}",
        "log_found_file": "Найден файл: {name}",
        "log_no_extension": "Найден файл без расширения, добавляем .esp: {name}",
        "log_mod_created": "✓ Мод создан: {path}",
        "log_removed_from_overwrite": "✓ Удалён из Overwrite: {name}",
        "log_mod_activated": "✓ Мод активирован: {name}",
        "log_plugin_enabled": "✓ Плагин включён: {name}",
        "log_done_check_panel": "Готово. Проверьте правую панель MO2.",
        "log_mo2_paths_error": "Не удалось определить пути MO2: {err}",
        "log_mod_dir_error": "Не удалось создать папку мода: {err}",
        "log_preview_header": "=== Сгенерированный Pascal-скрипт (превью) ===",
        "log_preview_target": "Итоговый файл: {name} ({esl})",
        "log_deps_issues": "Проблемы зависимостей:",
        "log_load_errors": "Ошибки загрузки:",
        "no_desc": "(без описания)",
        "llm_explain_note": "ℹ LLM не меняет автовыбор. Проверьте комментарии и при необходимости поправьте dropdown-ы вручную.",
        "log_policy_generated": "Скрипт создан: {path}",
        "log_policies_active": "Активных политик: {n} (с учётом зависимостей: {m})",
                "log_rules_total": "Правил всего: {n}",
        "file_too_small": "Файл {name} слишком мал ({size} байт).\n\nПохоже, SSEdit ещё не завершился или патч пуст. Дождитесь закрытия SSEdit и попробуйте снова.",
        "log_delete_failed": "⚠ Не удалось удалить {name} из Overwrite",
        "log_activate_failed": "⚠ Не удалось активировать мод: {err}",
        "log_copy_failed": "Не удалось скопировать {name}: {err}",
        "plugin_manual_hint": "⚠ Плагин {name} не удалось включить автоматически. Включите вручную в правой панели MO2.",
        "log_plugin_wait": "  MO2 ещё не видит плагин, ждём обновления списка...",
        "patch_timeout_note": "Проверьте, закрылся ли SSEdit и завершился ли скрипт.",
                "err_report_not_created": "Отчёт не создан.",
        "lang_name_ru": "русский",
        "lang_name_en": "English",
        "chat_you": "Вы:",
        "chat_llm": "LLM:",
        "agent_tools_sent": "ℹ Передано {n} инструментов в LLM",
        "agent_tools_off": "ℹ Нативные инструменты выключены — однократный chat",
        "agent_tool_call": "→ вызов {name}({args})",
        "agent_tool_skipped": "[{name}] уже вызывался — пропуск",
        "agent_tool_result": "[{name}] результат:\n{text}",
        "agent_tool_error": "[{name}] ОШИБКА: {err}",
        "agent_auto_read": "→ авто-чтение: {url}",
        "agent_nexus_api": "→ Nexus API #{id}: {name}",
        "agent_nexus_api_fail": "(Nexus API недоступен: {err}). Проверьте ключ Nexus API.",
        "agent_nexus_no_key": "(Nexus вернул 403, API key не задан). Проверьте ключ Nexus API.",
        "agent_step_limit": "Достигнут лимит шагов — ответ может быть неполным.",
        "agent_empty": "(пусто)",
        "agent_llm_error": "Ошибка LLM: {err}",
        "agent_results_header": "РЕЗУЛЬТАТЫ ИНСТРУМЕНТОВ:",
        "log_cache_unavailable": "  [Nexus] Кэш описаний недоступен",
        "log_cache_search": "  [Nexus] Ищу в кэше: '{query}'",
        "log_cache_hit": "     ✓ В кэше: {title} (id={id})",
        "log_cache_dup": "     ✓ В кэше: мод #{id} уже занят другим плагином — кэш пропущен",
        "log_pick_dup": "  [Nexus] мод #{id} уже занят другим плагином — дубль описания не отправляю",
        "log_mod_info_ok": "     ✓ mod_info: {n} символов",
        "log_mod_info_empty": "     mod_info не дал summary",
        "log_mod_info_err": "     mod_info ошибка: {err}",
        "log_result_chars": "     ✓ итог: {n} символов",
        "log_not_in_cache": "     Нет в кэше — иду в Nexus API (GraphQL → веб).",
        "log_nexus_search_miss": "     В поиске не найден — запрос к API пропущен.",
        "log_miss_cached": "     Поиск уже отмечен как пустой — пропускаю (кэш промахов, 24 ч).",
        "log_miss_recorded": "     Промах записан в кэш (повторный поиск отложится на 24 ч).",
        "log_nexus_gql": "  [Nexus] GraphQL-поиск «{q}»: {n} результатов",
        "log_nexus_gql_hit": "  [Nexus] Кандидат #{id}: {name}",
        "log_nexus_gql_miss": "  [Nexus] В GraphQL не найдено — запасной путь: веб-поиск",
        "log_web_name_mismatch": "  [Nexus] mod_info «{name}» ≠ «{base}» — это чужой мод, описание отклонено",
        "log_cache_entry_mismatch": "  [Nexus] кэш-запись «{name}» ≠ «{base}» — чужая, запись выброшена из кэша",
        "log_nexus_gql_err": "  [Nexus] GraphQL ответил ошибкой: {err}",
        "log_cache_summary_hit": "     summary уже в кэше ({n} символов)",
        "log_line_error": "     ОШИБКА: {err}",
        "log_nexus_section": "--- Nexus API ---",
        "log_web_section": "--- Web (DuckDuckGo) ---",
        "log_nexus_err": "Nexus ошибка: {err}",
        "log_nexus_no_key": "Nexus API-ключ не заполнен — поиск описаний через API пропущен",
        "err_max_plugins": "Можно выбрать не более 5 плагинов.",
        "usage_nexus_mod": "Использование: /nexus-mod <game_domain> <mod_id>",
        "llm_thinking_warning": "⚠ Модель ушла в thinking-цикл и вернула пустой ответ. Отключите thinking mode в LM Studio / Ollama.",
        "web_results_header": "Результаты DuckDuckGo:",
        "log_web_err": "Web ошибка: {err}",
        "log_web_query": "  🔍 Поиск: {query}",
        "log_web_hits": "     Найдено ссылок: {n}",
        "log_web_empty": "     (пусто)",
        "log_web_pick": "     Выбран: {url}",
        "log_web_read_error": "     Ошибка чтения: {err}",
        "log_web_read_ok": "     ✓ Читаемо: {n} символов",
        "log_web_fallback": "     ✓ Fallback заголовок: {title}",
        "log_cache_size": "  [Nexus] Кэш описаний: {n} записей",
        "log_cache_list": "     В кэше:",
        "log_cache_entry": "  [{index}] {title}",
        "log_domain_filter": "     После фильтра доменов: {n}",
        "log_source_line": "Источник: {title} ({url})",
        "status_llm_checking": "⏳ Проверяем подключение...",
        "status_llm_ok": "✓ LLM отвечает: {answer}",
        "status_llm_fail": "✗ Ошибка LLM: {err}",
        "status_nexus_no_key": "⚠ Ключ не введён",
        "status_nexus_checking": "⏳ Проверяем подключение к Nexus...",
        "status_nexus_ok": "✓ Ключ работает: {name} ({tier})",
        "status_nexus_bad_key": "✗ Неверный ключ: {err}",
        "status_nexus_limit": "✗ Превышен лимит запросов: {err}",
        "status_nexus_offline": "✗ Нет связи с api.nexusmods.com: {err}",
        "tier_premium": "premium",
        "tier_free": "free",
        "agent_continue_hint": "Продолжи ответ, используя эти данные. Если инструменты больше не нужны — дай финальный ответ.",
        "fetch_budget_note": "Лимит авто-чтения: {n} ссылок",
        "data_title": "Name", "data_author": "Author", "data_version": "Version",
        "data_category": "Category", "data_tags": "Tags",
        "plugins_available": "Доступные плагины:",
        "search_placeholder": "Поиск...",
        "probe_update": "🔍 Обновить анализ (xEdit probe)",
        "tip_probe_update": "Запускает xEdit со скриптом-пробой и собирает конфликты профиля.",
        "probe_never": "Анализ не выполнялся",
        "add_plugins": "Добавить →",
        "plugins_selected": "Выбрано (2–5):",
        "remove_plugins": "← Убрать",
        "clear_plugins": "Очистить всё",
        "step2": "Шаг 2. Кто победит в каждой категории?",
        "llm_auto": "LLM-автовыбор",
        "tip_llm_auto": "Спрашивает LLM, какой мод должен побеждать в каждой категории.",
        "llm_explain": "💡 Объяснить выбор",
        "data_auto": "Автовыбор по данным",
        "tip_data_auto": "Выбирает победителя по probe-отчёту: файл с наибольшим числом записей.",
        "cb_enrich": "🌐 Искать описания модов",
        "tip_enrich": "Nexus API и DuckDuckGo: получает описания модов для LLM. Без сети выключите.",
        "expand": "Развернуть",
        "tip_expand": "Показать все сигнатуры.",
        "collapse": "Свернуть",
        "tip_collapse": "Показать только категории.",
        "tree_col_sig": "Категория / сигнатура",
        "tree_col_what": "Что это",
        "tree_col_conflicts": "Конфликтов",
        "tree_col_winner": "Победитель",
        "combo_no_change": "🔒 оставить",
        "combo_apply_all": "— применить ко всем сигнатурам —",
        "step3": "Шаг 3. Создание патча",
        "cb_esl_label": "Создать как ESL",
        "gen_patch": "Сгенерировать патч",
        "tip_gen_patch": "Пишет .pas скрипт и создаёт патч через xEdit.",
        "run_xedit_btn": "Запустить в xEdit",
        "tip_run_xedit": "Запускает xEdit с созданным скриптом.",
        "apply_mo2": "Применить в MO2",
        "tip_apply_mo2": "Создаёт мод с патчем в папке mods и активует его.",
        "log_label": "Лог:",
        "btn_probe": "Анализ",
        "btn_report": "Отчёт",
        "btn_reset_plugins": "Сброс",
        "pane_plugins": "Плагины",
        "pane_selected": "Выбрано",
        "tip_plugin_list": "Двойной клик по моду отмечает его или снимает отметку; пустой квадрат виден у каждой строки. Отмеченные попадают в правый список.",
        "filter_all": "Все",
        "filter_selected": "Только выбранные",
        "tip_log_toggle": "Свернуть/развернуть лог",
        "tip_conflicts_total": "Конфликтов: {n}",
        "tip_llm_explain": "После автовыбора LLM дополнительно объяснит победителей в логе",
        "ask_refresh_probe": "Анализ конфликтов не выполнялся или устарел. Обновить его перед созданием патча?",
        "log_explain_after_auto": "→ объясняю выбранных победителей",
        "policies_header": "Политики конфликтов (JSON)",
        "policies_hint": "Правила в папке policies. Формат: id, rules[{signature, operation, match, priority}].",
        "reload_policies": "🔄 Перечитать политики",
        "preview_policy": "👁 Предпросмотр скрипта",
        "generate_policy": "⚙️ Сгенерировать патч из политик",
        "policies_count": "Политик: {n}",
        "policy_col_name": "Название",
        "policy_col_version": "Версия",
        "policy_col_author": "Автор",
        "policy_col_file": "Файл",
        "policy_name": "Название:",
        "policy_desc": "Описание:",
        "policy_file": "Файл:",
        "rules_of_policy": "Правила выбранной политики:",
        "auto_tools": "Авто-инструменты",
        "tip_auto_tools": "LLM сама вызывает MCP-инструменты (моды, плагины, веб).",
        "allow_write_tools": "Разрешить изменения профиля",
        "tip_allow_write_tools": "Открывает LLM инструменты изменения профиля и плагинов (включить/выключить, порядок загрузки). Каждое такое изменение по-прежнему требует вашего явного подтверждения.",
        # --- мастер первичной настройки (идея 16) ---
        "wizard_title": "Первый запуск",
        "wizard_open": "Мастер настройки",
        "tip_wizard_open": "Открыть мастер первичной настройки: проверка соединения, тест tool-calling, режим работы и объяснение приватности.",
        "wizard_provider_hint": "Шаг 1 из 4. Провайдер и адрес эндпоинта. По умолчанию — локальный Ollama; LM Studio и OpenAI-совместимые API поддерживаются тоже.",
        "wizard_check_hint": "Шаг 2 из 4. Проверьте, что модель доступна и понимает вызовы инструментов.",
        "wizard_check_conn": "Проверить соединение",
        "wizard_toolcall_test": "Тест tool-calling",
        "wizard_checking": "Проверяю…",
        "wizard_not_checked": "Не проверялось",
        "wizard_no_url": "Адрес не указан",
        "wizard_conn_ok": "Соединение есть, моделей найдено: {count}. Выберите модель из списка или оставьте текущую.",
        "wizard_conn_ok_empty": "Соединение есть, но список моделей пуст — укажите модель вручную.",
        "wizard_conn_fail": "Соединение не удалось: {err}",
        "wizard_toolcall_ok": "Tool-calling поддерживается: модель вызвала тестовый инструмент.",
        "wizard_toolcall_fail": "Tool-calling не сработал: {detail}. Плагин будет просить модель отвечать текстом.",
        "wizard_mode_hint": "Шаг 3 из 4. Режим работы с профилем.",
        "wizard_safe_label": "Безопасный режим (только чтение)",
        "wizard_write_label": "Разрешить изменения профиля и плагинов",
        "wizard_privacy_hint": "Шаг 4 из 4. Приватность и завершение.",
        "wizard_privacy_text": "Ключи API хранятся в настройках плагина MO2 в открытом виде и отправляются только на указанный вами адрес (заголовок Authorization). Промпты и метаданные модов/плагинов передаются выбранному LLM-провайдеру (Ollama, LM Studio, OpenAI-совместимый API). При заданном Nexus API-ключе запросы поиска модов уходят в Nexus Mods API. Встроенный MCP-сервер слушает только localhost.",
        "wizard_finish": "Сохранить и закрыть",
        "wizard_back": "Назад",
        "wizard_next": "Далее",
        "wizard_saved": "Настройки сохранены.",
        "safe_mode": "Безопасный режим",
        "tip_safe_mode": "LLM не сможет изменять профиль и плагины: все muтирующие инструменты отклоняются ещё до диалога подтверждения. Подходит для анализа и объяснений.",
        "confirm_write_title": "Подтверждение изменения",
        "confirm_write_body": "Инструмент «{tool}» хочет изменить профиль:\n{args}\n\nРазрешить выполнение?",
        "agent_write_tools_hidden": "ℹ {n} инструментов изменения профиля скрыты (галочка выключена; каждое изменение требует подтверждения)",
        "agent_budget_trimmed": "ℹ Контекст обрезан: удалено устаревших tool-сообщений: {n} (~{est} токенов после обрезки)",
        "audit_write": "АУДИТ записи: {tool}({args}) — {result}",
        "quick_probe": "🔍 Конфликты",
        "tip_quick_probe": "Собрать conflicts и промпт для LLM.",
        "quick_nexus": "🔎 Nexus-описания",
        "tip_quick_nexus": "Получить описания модов с Nexus по имени плагина.",
        "quick_web": "🌐 веб-описания",
        "tip_quick_web": "Найти описания модов через DuckDuckGo.",
        "quick_patch": "🛠 Патч-скрипт",
        "tip_quick_patch": "Сгенерировать xEdit-скрипт для выбранных плагинов.",
        "chat_placeholder": "/web запрос\n/read https://example.com\n/tools\n/call list_mods {}\n/nexus-validate\n/conflicts\nили обычный вопрос к LLM",
        "mcp_col_name": "Имя",
        "mcp_col_status": "Статус",
        "mcp_running": "ЗАПУЩЕН",
        "mcp_stopped": "ОСТАНОВЛЕН",
        "mcp_hint": "Каждая строка — команда запуска MCP-сервера (stdio).",
        "mcp_external_url": "Внешний MCP: POST http://127.0.0.1:{port}/mcp",
        "copy_mcp_config": "📎 Копировать MCP-конфиг",
        "tip_copy_mcp_config": "URL + токен для внешних MCP-клиентов в буфер обмена.",
        "mcp_tools_empty": "Выберите сервер и нажмите «Инструменты».",
        "mcp_tools_none": "Сервер не вернул инструментов.",
        "mcp_cfg_copied": "MCP-конфиг скопирован в буфер обмена.",
        "nexus_ok": "Nexus API работает ({n} результатов)",
        "nexus_fail": "Nexus API: {err}",
        "nexus_unchecked": "Проверка не выполнялась",
        "llm_ok": "LLM отвечает: {answer}",
        "llm_fail": "LLM ошибка: {err}",
        "scan_summary": "Модов активно: {n}\nПлагинов: {m}",
        "worker_running": "Выполняется...",
        "err_prefix": "Ошибка",
        "worker_done": "Готово",
        "worker_cancelled": "Отменено",
        "operation_failed": "Ошибка: {err}",
        "err_plugin_limit": "Можно выбрать не более {n} плагинов.",
        "err_need_plugins": "Сначала выберите 2–5 плагинов в шаге 1.",
        "err_no_plugins": "Не выбрано ни одного плагина.",
        "err_min_two": "Выберите минимум 2 плагина.",
        "err_no_winners": "Не выбран ни один победитель. Укажите победителя хотя бы в одной категории.",
        "winners_reset": "Все победители сброшены.",
        "auto_select_applied": "Автовыбор применён: {n} сигнатур",
        "auto_select_partial": "Применимо к {n} сигнатурам, {m} пропущено.",
        "rules_generated": "Политик создано: {n}",
        "script_created": "Скрипт создан: {path}",
        "script_failed": "Не удалось записать скрипт: {err}",
        "gen_from_selection": "Сгенерировано из выбора {n} плагинов",
        "log_generation": "=== Генерация ===",
        "log_language_switch": "=== язык интерфейса: {lang} ===",
        "enrich_started": "Обогащаем описания модов...",
        "enrich_done": "Описания получены: {n}",
        "enrich_filtered": "Отобрано описаний: {n}, отфильтровано: {m}",
        "no_conflicts": "Между выбранными плагинами нет конфликтов по категориям.",
        "desc_not_fetched": "(описание не получено)",
        "no_data": "(нет данных)",
        "llm_answer_empty": "LLM не вернула разбор.",
        "llm_choice_empty": "LLM не вернула ни одного победителя.",
        "llm_applied": "✓ LLM-автовыбор: {n} сигнатур",
        "llm_group_unknown": "неизвестная категория: {g}",
        "llm_plugin_unknown": "неизвестный плагин: {p}",
        "llm_fuzzy_match": "≈ не точное совпадение: {src} → {dst}",
        "probe_started": "xEdit запущен, ожидаю отчёт...",
        "probe_saved": "Отчёт probe: {size} байт",
        "probe_empty": "Отчёт пуст — конфликтов не найдено.",
        "probe_timeout": "Ожидание отчёта probe превышено ({n} c).",
        "probe_process_exit": "xEdit завершился без отчёта.",
        "probe_conflicts": "Уникальных пар: {n}",
        "patch_started": "xEdit запущен для патча: {name}",
        "patch_done": "Патч создан: {name}",
        "patch_timeout": "Ожидание патча превышено ({n} c).",
        "patch_process_exit": "xEdit завершился, патч не создан.",
        "patch_applied": "Патч применён в MO2: {name}",
        "apply_not_found": "Файл патча не найден в Overwrite: {name}",
        "apply_ambiguous": "Нашедено несколько кандидатов: {names}. Выберите файл вручную.",
        "apply_failed": "Не удалось применить патч: {err}",
        "plugins_not_loaded": "Плагины не получены (профиль пуст или MO2 не ответил).",
        "browse_xedit_title": "Выберите SSEEdit/xEdit",
        "max_tokens": "Max tokens",
        "log_lines_truncated": "…(лог обрезан, {n} строк)",
        "context_truncated": "(часть инструментов обрезана)",
        "context_more_items": "…ещё {n} (обрезано ради бюджета контекста)",
        "log_preview_count": "Будет скомпилировано политик: {n}",
        "policy_folder_error": "Папка политик недоступна: {err}",
        "policy_load_failed": "{name}: {err}",
        "policy_yaml_skipped": "{name}: YAML не поддерживается — только .json",
        "policy_duplicate_id": "{name}: дубликат id '{id}' — файл пропущен",
        "policy_rule_skipped": "{name}: правило #{idx}: {reason}",
        "policy_rules_partial": "{name}: {n} правил пропущено из {total}",
        "fetch_budget": "Авто-чтение: {n} страниц загружено",
        "fetch_skipped": "Авто-чтение остановлено (лимит запросов)",
        "cancelled_hint": "Операция отменена",
        "prompt_reset_hint": "Сброс к стандартному промпту (ответ на языке вопроса).",
        "answer_language_directive": "Отвечай на языке интерфейса ({lang_name}). Если пользователь пишет на другом языке — отвечай на его языке.",
        "plugin_display_name": "MO2 LLM All-in-One",
        "plugin_tooltip": "LLM-ассистент, конфликты, патчи xEdit, Nexus и веб-поиск",
        "plugin_description": "Инструмент MO2: чат с LLM, анализ конфликтов, генерация патчей.",
        "not_in_mo2": "Плагин запущен вне Mod Organizer 2.",
        "script_patch_created": "Патч создан: ",
        "script_copy_winner": "Победитель определяется WinningOverride",
        "script_records_copied": "Скопировано записей: ",
        "script_empty_warning": "WARNING: ни одной записи не скопировано — патч пуст",
        "script_done": "Генерация патча завершена",
        "script_esl_hint": "ESL: установите ESL-флаг через xEdit.",
        "sig_WEAP": "Оружие", "sig_AMMO": "Боеприпасы", "sig_ARMO": "Броня",
        "sig_ARMA": "Модели брони", "sig_ALCH": "Зелья", "sig_INGR": "Ингредиенты",
        "sig_FOOD": "Еда", "sig_SCRL": "Свитки", "sig_SLGM": "Камни душ",
        "sig_BOOK": "Книги", "sig_MGEF": "Магические эффекты", "sig_SPEL": "Заклинания",
        "sig_ENCH": "Зачарования", "sig_SHOU": "Крики", "sig_WOOP": "Слова силы",
        "sig_PERK": "Перки", "sig_LVSP": "Списки заклинаний", "sig_LVLI": "Списки предметов",
        "sig_NPC_": "NPC", "sig_RACE": "Расы", "sig_FACT": "Фракции", "sig_CLAS": "Классы",
        "sig_OTFT": "Шаблоны NPC", "sig_QUST": "Квесты", "sig_DIAL": "Диалоги",
        "sig_SCEN": "Сцены", "sig_INFO": "Реплики", "sig_REFR": "Объекты в мире",
        "sig_CELL": "Ячейки", "sig_WRLD": "Миры", "sig_LCTN": "Локации",
        "sig_CONT": "Контейнеры", "sig_FLOR": "Растения", "sig_FURN": "Мебель",
        "sig_ACTI": "Активаторы", "sig_TREE": "Деревья", "sig_STAT": "Статика",
        "sig_KEYM": "Ключи", "sig_KYWD": "Ключевые слова", "sig_GMST": "Game settings",
        "cat_weapons": "Оружие", "cat_armor": "Броня", "cat_consumables": "Расходники",
        "cat_magic": "Магия", "cat_npcs": "NPC", "cat_quests": "Квесты",
        "cat_world": "Мир", "cat_misc": "Разное", "cat_perks": "Перки",
    },
    "en": {
        "advanced": "Advanced",
        "patches_tab": "Patches",
        "step1": "Step 1. Choose the plugins that conflict (2–5)",
        "open_report": "📂 Open report",
        "tip_open_report": "Open the probe report in a text editor",
        "reset_winners": "Reset all winners",
        "cat_all_rows": "whole category",
        "policies_active_col": "Active",
        "rules_count_col": "Rules",
        "policies_rules_label": "Rules of the selected policy:",
        "adv_header": "<b>Advanced mode (JSON policies)</b><br><small>Edit policies directly in the policies folder. Use this when the wizard does not cover your case.</small>",
        "open_policies_folder": "📂 Open folder",
        "log_enrich_off": "=== Enrichment disabled ===",
        "log_enrich_on": "=== Fetching mod descriptions (Nexus + Web) ===",
        "log_bg_note": "Requests run in the background, the UI stays responsive...",
        "log_llm_auto_header": "=== LLM auto-select ===",
        "log_fetching_desc": "Fetching mod descriptions...",
        "log_send_llm": "=== Sending to LLM ===",
        "log_wait_llm": "=== Waiting for the answer ===",
        "log_llm_answer": "=== LLM answer ===",
        "log_enrich_result": "=== Enrichment result ===",
        "log_parsed_groups": "Categories recognized in the answer: {n}",
        "log_no_lines": "⚠ No line of the answer could be recognized.",
        "log_known_desc": "  Built-in description (official master): {n}",
        "log_desc_search_skipped": "  Description search (Nexus/Web) not performed: descriptions already covered by cache/built-in.",
        "log_autoselect_no_desc": "No description of the selected plugins — auto-selection impossible: GraphQL search returned no candidates, DDG is behind a captcha, description cache empty. Check the Nexus API key.",
        "log_autoselect_names_only": "No descriptions — the LLM selects by plugin names; lower reliability than with descriptions.",
        "log_no_lines_hint": "Hint: if descriptions were not obtained, the LLM must refuse (prompt rule 3); check the description cascade above.",
        "log_gate_failopen": "  Category gate filtered all groups despite conflicts ({n}) — sending all (consistency with the tree).",
        "log_desc_summary": "  Description sources: cache {cache}, builtin {known}, Nexus {nexus}, Web {web}, missing {missing}.",
        "log_desc_missing_list": "  No description: {names} — the LLM must refuse per rule 3.",
        "llm_group_not_conflict": "  skipped: category '{group}' is not among the selected plugins' conflicts",
        "log_unanswered_cats": "  Conflict categories without an LLM answer: {names} — they stay «— do not touch —».",
        "log_applied_none_detail": "  Winners in answer: {winners}; categories in tree: {tree}. The answer does not match the conflicts.",
        "log_applied_sig": "✓ LLM auto-select: {n} signatures",
        "log_check_tree": "Check the tree; set a winner for a specific signature if needed.",
        "log_applied_none": "⚠ Answer recognized, but no signature was applied. Check that the categories from the answer exist in the tree.",
        "log_no_desc_llm": "No descriptions fetched. The LLM answers from its own knowledge.",
        "log_rules_in_patch": "Rules in the patch: {n}",
        "log_rule_line": "  {sig}: pick_from {src}",
        "err_no_winners_manual": "No winner selected. Press «🎯 Auto-select from data» or choose manually in the dropdowns.",
        "err_select_policy": "Select a policy in the table",
        "err_xedit_path": "SSEEdit path is not set or the file was not found",
        "err_xedit_step3": "Set the SSEEdit path in step 3",
        "err_generate_first": "Press «⚙️ Generate patch» first",
        "err_no_policy": "No policy selected",
        "err_deps_missing": "Some dependencies were not found",
        "err_deps_cycle": "Dependency cycles — generation stopped",
        "err_worker_busy": "An operation is already running",
        "err_bad_json": "Invalid JSON arguments: {err}",
        "prompt_saved": "System prompt saved",
        "worker_cancelled_status": "Cancelling...",
        "log_wait_tick": "  ... {n} s, waiting",
        "log_probe_header": "=== Profile analysis ===",
        "log_probe_script": "Script: {path}",
        "log_probe_report": "Report: {path}",
        "log_probe_launch": "Starting SSEEdit (may take 2-3 minutes)...",
        "log_probe_window_note": "IMPORTANT: if an SSEEdit window asks to pick plugins — pick yours and press OK.",
        "log_launch_error": "Launch error: {err}",
        "log_process_none": "Error: MO2 returned None. SSEEdit may already be running.",
        "log_waiting_report": "SSEEdit started, waiting for the report file...",
        "log_report_ready": "Report ready: {size} bytes in {n} s",
        "log_report_size": "Report size: {size} bytes",
        "log_report_pairs": "Unique conflict pairs: {n}",
        "log_report_read_error": "Report read error: {err}",
        "probe_no_conflicts": "No conflicts found.",
        "probe_no_conflicts_note": "That means your plugins do not touch the same FormIDs.",
        "probe_file_conflict_note": "The conflict may be at file level (meshes/textures) — resolved by MO2 priority, not xEdit.",
        "probe_table_header": "Sig / Records / Plugin A / Plugin B",
        "probe_top_plugins": "Plugins with the most conflicting categories:",
        "probe_plugin_line": "  {plugin}: {n} categories ({sigs})",
        "probe_analyzed": "✓ Profile analyzed: {ts}\nUnique conflict pairs: {pairs}",
        "probe_stale": "⚠ Analysis cache is stale: the plugin list changed — refresh analysis (⟳).",
        "err_probe_stale": "Conflict analysis is missing or stale. Run analysis (⟳) first, then retry the selection.",
        "report_missing": "The report is not created yet. Press «🔍 Refresh analysis».",
        "log_patch_header": "=== Running xEdit ===",
        "log_patch_script": "Script: {path}",
        "log_wait_target": "Waiting for file: {path}",
        "log_launching": "Starting SSEEdit...",
        "log_waiting_esp": "SSEEdit started, waiting for the file to appear in Overwrite...",
        "log_esp_appeared": "  File appeared: {name} ({size} bytes)",
        "log_patch_ready": "✓ SSEEdit finished, file created: {size} bytes",
        "log_apply_hint": "Now press «📦 Apply in MO2»",
        "log_overwrite": "Overwrite: {path}",
        "log_overwrite_missing": "Overwrite folder not found: {path}",
        "log_overwrite_read_error": "Failed to read Overwrite: {err}",
        "log_overwrite_files": "Files in Overwrite: {n}",
        "log_found_file": "Found file: {name}",
        "log_no_extension": "File without extension found, adding .esp: {name}",
        "log_mod_created": "✓ Mod created: {path}",
        "log_removed_from_overwrite": "✓ Removed from Overwrite: {name}",
        "log_mod_activated": "✓ Mod activated: {name}",
        "log_plugin_enabled": "✓ Plugin enabled: {name}",
        "log_done_check_panel": "Done. Check the MO2 right panel.",
        "log_mo2_paths_error": "Failed to resolve MO2 paths: {err}",
        "log_mod_dir_error": "Failed to create the mod folder: {err}",
        "log_preview_header": "=== Generated Pascal script (preview) ===",
        "log_preview_target": "Final file: {name} ({esl})",
        "log_deps_issues": "Dependency problems:",
        "log_load_errors": "Load errors:",
        "no_desc": "(no description)",
        "llm_explain_note": "ℹ The LLM does not change the auto-selection. Review the comments and fix the dropdowns manually if needed.",
        "log_policy_generated": "Script created: {path}",
        "log_policies_active": "Active policies: {n} (with dependencies: {m})",
                "log_rules_total": "Total rules: {n}",
        "file_too_small": "File {name} is too small ({size} bytes).\n\nSSEEdit probably has not finished or the patch is empty. Wait for SSEEdit to close and try again.",
        "log_delete_failed": "⚠ Failed to remove {name} from Overwrite",
        "log_activate_failed": "⚠ Failed to activate the mod: {err}",
        "log_copy_failed": "Failed to copy {name}: {err}",
        "plugin_manual_hint": "⚠ Plugin {name} could not be enabled automatically. Enable it manually in the MO2 right panel.",
        "log_plugin_wait": "  MO2 does not see the plugin yet, waiting for the list to refresh...",
        "patch_timeout_note": "Check whether SSEEdit closed and the script finished.",
                "err_report_not_created": "The report was not created.",
        "lang_name_ru": "русский",
        "lang_name_en": "English",
        "chat_you": "You:",
        "chat_llm": "LLM:",
        "agent_tools_sent": "ℹ {n} tools passed to the LLM",
        "agent_tools_off": "ℹ Native tools disabled — single chat call",
        "agent_tool_call": "→ call {name}({args})",
        "agent_tool_skipped": "[{name}] already called — skipped",
        "agent_tool_result": "[{name}] result:\n{text}",
        "agent_tool_error": "[{name}] ERROR: {err}",
        "agent_auto_read": "→ auto-read: {url}",
        "agent_nexus_api": "→ Nexus API #{id}: {name}",
        "agent_nexus_api_fail": "(Nexus API unavailable: {err}). Check the Nexus API key.",
        "agent_nexus_no_key": "(Nexus returned 403, no API key). Check the Nexus API key.",
        "agent_step_limit": "Step limit reached — the answer may be incomplete.",
        "agent_empty": "(empty)",
        "agent_llm_error": "LLM error: {err}",
        "agent_results_header": "TOOL RESULTS:",
        "log_cache_unavailable": "  [Nexus] Description cache unavailable",
        "log_cache_search": "  [Nexus] Searching cache: '{query}'",
        "log_cache_hit": "     ✓ In cache: {title} (id={id})",
        "log_cache_dup": "     ✓ In cache: mod #{id} already used by another plugin — cache skipped",
        "log_pick_dup": "  [Nexus] mod #{id} already used by another plugin — duplicate description not sent",
        "log_mod_info_ok": "     ✓ mod_info: {n} characters",
        "log_mod_info_empty": "     mod_info returned no summary",
        "log_mod_info_err": "     mod_info error: {err}",
        "log_result_chars": "     ✓ result: {n} characters",
        "log_not_in_cache": "     Not in cache — querying Nexus API (GraphQL, then web).",
        "log_nexus_search_miss": "     Not found in web search — API lookup skipped.",
        "log_miss_cached": "     Lookup already recorded as empty — skipped (miss cache, 24 h).",
        "log_miss_recorded": "     Miss recorded in cache (retry deferred by 24 h).",
        "log_nexus_gql": "  [Nexus] GraphQL search \"{q}\": {n} hits",
        "log_nexus_gql_hit": "  [Nexus] Candidate #{id}: {name}",
        "log_nexus_gql_miss": "  [Nexus] No GraphQL hits — fallback: web search",
        "log_web_name_mismatch": "  [Nexus] mod_info '{name}' ≠ '{base}' — foreign mod, description rejected",
        "log_cache_entry_mismatch": "  [Nexus] cache entry '{name}' ≠ '{base}' — foreign, entry dropped from cache",
        "log_nexus_gql_err": "  [Nexus] GraphQL error: {err}",
        "log_cache_summary_hit": "     summary already in cache ({n} chars)",
        "log_line_error": "     Error: {err}",
        "log_nexus_section": "--- Nexus API ---",
        "log_web_section": "--- Web (DuckDuckGo) ---",
        "log_nexus_err": "Nexus error: {err}",
        "log_nexus_no_key": "Nexus API key is empty — API description lookup skipped",
        "err_max_plugins": "You can select at most 5 plugins.",
        "usage_nexus_mod": "Usage: /nexus-mod <game_domain> <mod_id>",
        "llm_thinking_warning": "⚠ The model entered its thinking cycle and returned an empty answer. Disable thinking mode in LM Studio / Ollama.",
        "web_results_header": "DuckDuckGo results:",
        "log_web_err": "Web error: {err}",
        "log_web_query": "  🔍 Search: {query}",
        "log_web_hits": "     Links found: {n}",
        "log_web_empty": "     (empty)",
        "log_web_pick": "     Selected: {url}",
        "log_web_read_error": "     Read error: {err}",
        "log_web_read_ok": "     ✓ Readable: {n} characters",
        "log_web_fallback": "     ✓ Fallback title: {title}",
        "log_cache_size": "  [Nexus] Description cache: {n} entries",
        "log_cache_list": "     In cache:",
        "log_cache_entry": "  [{index}] {title}",
        "log_domain_filter": "     After domain filter: {n}",
        "log_source_line": "Source: {title} ({url})",
        "status_llm_checking": "⏳ Checking the connection...",
        "status_llm_ok": "✓ LLM replies: {answer}",
        "status_llm_fail": "✗ LLM error: {err}",
        "status_nexus_no_key": "⚠ No key entered",
        "status_nexus_checking": "⏳ Checking the Nexus connection...",
        "status_nexus_ok": "✓ Key works: {name} ({tier})",
        "status_nexus_bad_key": "✗ Invalid key: {err}",
        "status_nexus_limit": "✗ Request limit exceeded: {err}",
        "status_nexus_offline": "✗ No connection to api.nexusmods.com: {err}",
        "tier_premium": "premium",
        "tier_free": "free",
        "agent_continue_hint": "Continue the answer using this data. If no more tools are needed, give the final answer.",
        "fetch_budget_note": "Auto-read budget: {n} links",
        "data_title": "Name", "data_author": "Author", "data_version": "Version",
        "data_category": "Category", "data_tags": "Tags",
        "plugins_available": "Available plugins:",
        "search_placeholder": "Search...",
        "probe_update": "🔍 Refresh analysis (xEdit probe)",
        "tip_probe_update": "Runs xEdit with a probe script and collects profile conflicts.",
        "probe_never": "Analysis not run",
        "add_plugins": "Add →",
        "plugins_selected": "Selected (2–5):",
        "remove_plugins": "← Remove",
        "clear_plugins": "Clear all",
        "step2": "Step 2. Who wins in each category?",
        "llm_auto": "LLM auto-select",
        "tip_llm_auto": "Asks the LLM which mod should win in each category.",
        "llm_explain": "💡 Explain choice",
        "data_auto": "Auto-select from data",
        "tip_data_auto": "Picks the winner from the probe report: file with most records.",
        "cb_enrich": "🌐 Search mod descriptions",
        "tip_enrich": "Nexus API and DuckDuckGo fetch mod descriptions for the LLM. Turn off offline.",
        "expand": "Expand",
        "tip_expand": "Show all signatures.",
        "collapse": "Collapse",
        "tip_collapse": "Show categories only.",
        "tree_col_sig": "Category / signature",
        "tree_col_what": "What it is",
        "tree_col_conflicts": "Conflicts",
        "tree_col_winner": "Winner",
        "combo_no_change": "🔒 keep",
        "combo_apply_all": "— apply to all signatures —",
        "step3": "Step 3. Create the patch",
        "cb_esl_label": "Create as ESL",
        "gen_patch": "Generate patch",
        "tip_gen_patch": "Writes the .pas script and creates the patch via xEdit.",
        "run_xedit_btn": "Run in xEdit",
        "tip_run_xedit": "Runs xEdit with the generated script.",
        "apply_mo2": "Apply in MO2",
        "tip_apply_mo2": "Creates a mod with the patch in the mods folder and activates it.",
        "log_label": "Log:",
        "btn_probe": "Probe",
        "btn_report": "Report",
        "btn_reset_plugins": "Clear",
        "pane_plugins": "Plugins",
        "pane_selected": "Selected",
        "tip_plugin_list": "Double-click a mod to mark or unmark it; an empty square is drawn on every row. Marked plugins appear in the right list.",
        "filter_all": "All",
        "filter_selected": "Selected only",
        "tip_log_toggle": "Collapse/expand log",
        "tip_conflicts_total": "Conflicts: {n}",
        "tip_llm_explain": "After LLM auto-select it will also explain the winners in the log",
        "ask_refresh_probe": "Conflict analysis was not run or is stale. Refresh it before generating the patch?",
        "log_explain_after_auto": "→ explaining the chosen winners",
        "policies_header": "Conflict policies (JSON)",
        "policies_hint": "Rules live in the policies folder. Format: id, rules[{signature, operation, match, priority}].",
        "reload_policies": "🔄 Reload policies",
        "preview_policy": "👁 Preview script",
        "generate_policy": "⚙️ Generate patch from policies",
        "policies_count": "Policies: {n}",
        "policy_col_name": "Name",
        "policy_col_version": "Version",
        "policy_col_author": "Author",
        "policy_col_file": "File",
        "policy_name": "Name:",
        "policy_desc": "Description:",
        "policy_file": "File:",
        "rules_of_policy": "Rules of the selected policy:",
        "auto_tools": "Auto tools",
        "tip_auto_tools": "The LLM calls MCP tools itself (mods, plugins, web).",
        "allow_write_tools": "Allow profile changes",
        "tip_allow_write_tools": "Exposes profile/plugin mutation tools to the LLM (enable/disable, load order). Every such change still requires your explicit confirmation.",
        # --- first-run setup wizard (idea 16) ---
        "wizard_title": "First Run",
        "wizard_open": "Setup Wizard",
        "tip_wizard_open": "Open the first-run setup wizard: connection check, tool-calling test, work mode, and privacy explanation.",
        "wizard_provider_hint": "Step 1 of 4. Provider and endpoint URL. Local Ollama by default; LM Studio and OpenAI-compatible APIs are supported too.",
        "wizard_check_hint": "Step 2 of 4. Verify the model is reachable and understands tool calls.",
        "wizard_check_conn": "Check connection",
        "wizard_toolcall_test": "Test tool-calling",
        "wizard_checking": "Checking…",
        "wizard_not_checked": "Not checked",
        "wizard_no_url": "No URL specified",
        "wizard_conn_ok": "Connection OK, models found: {count}. Pick a model from the list or keep the current one.",
        "wizard_conn_ok_empty": "Connection OK, but the model list is empty — enter the model name manually.",
        "wizard_conn_fail": "Connection failed: {err}",
        "wizard_toolcall_ok": "Tool-calling is supported: the model called the test tool.",
        "wizard_toolcall_fail": "Tool-calling did not work: {detail}. The plugin will ask the model to answer in text.",
        "wizard_mode_hint": "Step 3 of 4. Profile work mode.",
        "wizard_safe_label": "Safe mode (read-only)",
        "wizard_write_label": "Allow profile and plugin changes",
        "wizard_privacy_hint": "Step 4 of 4. Privacy and finish.",
        "wizard_privacy_text": "API keys are stored in plain text in the MO2 plugin settings and are sent only to the URL you specify (Authorization header). Prompts and mod/plugin metadata are sent to the selected LLM provider (Ollama, LM Studio, OpenAI-compatible API). If a Nexus API key is set, mod search queries go to the Nexus Mods API. The embedded MCP server listens on localhost only.",
        "wizard_finish": "Save and close",
        "wizard_back": "Back",
        "wizard_next": "Next",
        "wizard_saved": "Settings saved.",
        "safe_mode": "Safe mode",
        "tip_safe_mode": "The LLM cannot change the profile or plugins: all mutating tools are refused before any confirmation dialog. Suitable for analysis and explanations.",
        "confirm_write_title": "Confirm change",
        "confirm_write_body": "Tool \"{tool}\" wants to change the profile:\n{args}\n\nAllow it to run?",
        "agent_write_tools_hidden": "ℹ {n} profile-change tools hidden (checkbox off; every change requires confirmation)",
        "agent_budget_trimmed": "ℹ Context trimmed: {n} stale tool messages dropped (~{est} tokens after trim)",
        "audit_write": "WRITE AUDIT: {tool}({args}) — {result}",
        "quick_probe": "🔍 Conflicts",
        "tip_quick_probe": "Collect conflicts and build a prompt for the LLM.",
        "quick_nexus": "🔎 Nexus descriptions",
        "tip_quick_nexus": "Fetch mod descriptions from Nexus by plugin name.",
        "quick_web": "🌐 Web descriptions",
        "tip_quick_web": "Find mod descriptions via DuckDuckGo.",
        "quick_patch": "🛠 Patch script",
        "tip_quick_patch": "Generate an xEdit script for the selected plugins.",
        "chat_placeholder": "/web query\n/read https://example.com\n/tools\n/call list_mods {}\n/nexus-validate\n/conflicts\nor a plain question for the LLM",
        "mcp_col_name": "Name",
        "mcp_col_status": "Status",
        "mcp_running": "RUNNING",
        "mcp_stopped": "STOPPED",
        "mcp_hint": "Each row is a command that starts an MCP server (stdio).",
        "mcp_external_url": "External MCP: POST http://127.0.0.1:{port}/mcp",
        "copy_mcp_config": "📎 Copy MCP config",
        "tip_copy_mcp_config": "URL + token for external MCP clients to clipboard.",
        "mcp_tools_empty": "Select a server and press Tools.",
        "mcp_tools_none": "Server returned no tools.",
        "mcp_cfg_copied": "MCP config copied to clipboard.",
        "nexus_ok": "Nexus API works ({n} results)",
        "nexus_fail": "Nexus API: {err}",
        "nexus_unchecked": "Check not run",
        "llm_ok": "LLM replies: {answer}",
        "llm_fail": "LLM error: {err}",
        "scan_summary": "Active mods: {n}\nPlugins: {m}",
        "worker_running": "Running...",
        "err_prefix": "Error",
        "worker_done": "Done",
        "worker_cancelled": "Cancelled",
        "operation_failed": "Error: {err}",
        "err_plugin_limit": "Select at most {n} plugins.",
        "err_need_plugins": "Select 2–5 plugins in step 1 first.",
        "err_no_plugins": "No plugins selected.",
        "err_min_two": "Select at least 2 plugins.",
        "err_no_winners": "No winner selected. Set a winner in at least one category.",
        "winners_reset": "All winners reset.",
        "auto_select_applied": "Auto-select applied: {n} signatures",
        "auto_select_partial": "Applied to {n} signatures, {m} skipped.",
        "rules_generated": "Policies created: {n}",
        "script_created": "Script created: {path}",
        "script_failed": "Failed to write the script: {err}",
        "gen_from_selection": "Generated from {n} selected plugins",
        "log_generation": "=== Generation ===",
        "log_language_switch": "=== interface language: {lang} ===",
        "enrich_started": "Fetching mod descriptions...",
        "enrich_done": "Descriptions fetched: {n}",
        "enrich_filtered": "Descriptions kept: {n}, filtered out: {m}",
        "no_conflicts": "No category conflicts between the selected plugins.",
        "desc_not_fetched": "(description not fetched)",
        "no_data": "(no data)",
        "llm_answer_empty": "The LLM returned no analysis.",
        "llm_choice_empty": "The LLM returned no winners.",
        "llm_applied": "✓ LLM auto-select: {n} signatures",
        "llm_group_unknown": "unknown category: {g}",
        "llm_plugin_unknown": "unknown plugin: {p}",
        "llm_fuzzy_match": "≈ not an exact match: {src} → {dst}",
        "probe_started": "xEdit started, waiting for the report...",
        "probe_saved": "Probe report: {size} bytes",
        "probe_empty": "Report is empty — no conflicts found.",
        "probe_timeout": "Probe report wait exceeded ({n} s).",
        "probe_process_exit": "xEdit exited without a report.",
        "probe_conflicts": "Unique pairs: {n}",
        "patch_started": "xEdit started for the patch: {name}",
        "patch_done": "Patch created: {name}",
        "patch_timeout": "Patch wait exceeded ({n} s).",
        "patch_process_exit": "xEdit exited, patch not created.",
        "patch_applied": "Patch applied in MO2: {name}",
        "apply_not_found": "Patch file not found in Overwrite: {name}",
        "apply_ambiguous": "Several candidates found: {names}. Pick the file manually.",
        "apply_failed": "Failed to apply the patch: {err}",
        "plugins_not_loaded": "Plugins not fetched (profile empty or MO2 did not answer).",
        "browse_xedit_title": "Choose SSEEdit/xEdit",
        "max_tokens": "Max tokens",
        "log_lines_truncated": "…(log truncated, {n} lines)",
        "context_truncated": "(some tool results truncated)",
        "context_more_items": "…{n} more (truncated for context budget)",
        "log_preview_count": "Policies to compile: {n}",
        "policy_folder_error": "Policies folder is unavailable: {err}",
        "policy_load_failed": "{name}: {err}",
        "policy_yaml_skipped": "{name}: YAML is not supported — .json only",
        "policy_duplicate_id": "{name}: duplicate id '{id}' — file skipped",
        "policy_rule_skipped": "{name}: rule #{idx}: {reason}",
        "policy_rules_partial": "{name}: {n} of {total} rules skipped",
        "fetch_budget": "Auto-read: {n} pages fetched",
        "fetch_skipped": "Auto-read stopped (request budget)",
        "cancelled_hint": "Operation cancelled",
        "prompt_reset_hint": "Reset to the default prompt (answers in the question language).",
        "answer_language_directive": "Answer in the interface language ({lang_name}). If the user writes in another language, answer in that language.",
        "plugin_display_name": "MO2 LLM All-in-One",
        "plugin_tooltip": "LLM assistant, conflicts, xEdit patches, Nexus and web search",
        "plugin_description": "MO2 tool: LLM chat, conflict analysis, xEdit patch generation.",
        "not_in_mo2": "Plugin started outside Mod Organizer 2.",
        "script_patch_created": "Patch created: ",
        "script_copy_winner": "Winner resolved by WinningOverride",
        "script_records_copied": "Records copied: ",
        "script_empty_warning": "WARNING: no records copied — the patch is empty",
        "script_done": "Patch generation finished",
        "script_esl_hint": "ESL: set the ESL flag in xEdit.",
        "sig_WEAP": "Weapons", "sig_AMMO": "Ammunition", "sig_ARMO": "Armor",
        "sig_ARMA": "Armor models", "sig_ALCH": "Potions", "sig_INGR": "Ingredients",
        "sig_FOOD": "Food", "sig_SCRL": "Scrolls", "sig_SLGM": "Soul gems",
        "sig_BOOK": "Books", "sig_MGEF": "Magic effects", "sig_SPEL": "Spells",
        "sig_ENCH": "Enchantments", "sig_SHOU": "Shouts", "sig_WOOP": "Word power",
        "sig_PERK": "Perks", "sig_LVSP": "Spell lists", "sig_LVLI": "Item lists",
        "sig_NPC_": "NPC", "sig_RACE": "Races", "sig_FACT": "Factions", "sig_CLAS": "Classes",
        "sig_OTFT": "NPC templates", "sig_QUST": "Quests", "sig_DIAL": "Dialogs",
        "sig_SCEN": "Scenes", "sig_INFO": "Dialog replies", "sig_REFR": "Reference forms",
        "sig_CELL": "Cells", "sig_WRLD": "Worlds", "sig_LCTN": "Locations",
        "sig_CONT": "Containers", "sig_FLOR": "Flora", "sig_FURN": "Furniture",
        "sig_ACTI": "Activators", "sig_TREE": "Trees", "sig_STAT": "Statics",
        "sig_KEYM": "Keys", "sig_KYWD": "Keywords", "sig_GMST": "Game settings",
        "cat_weapons": "Weapons", "cat_armor": "Armor", "cat_consumables": "Consumables",
        "cat_magic": "Magic", "cat_npcs": "NPCs", "cat_quests": "Quests",
        "cat_world": "World", "cat_misc": "Misc", "cat_perks": "Perks",
    },
}
TEXT["ru"].update(TEXT_EXTRA["ru"])
TEXT["en"].update(TEXT_EXTRA["en"])

def t(key: str, lang: str = "ru", **fmt) -> str:
    """Перевод по ключу; без ключа — возвращает сам ключ (видно в UI)."""
    table = TEXT.get(lang) or TEXT["ru"]
    text = table.get(key) or TEXT["ru"].get(key, key)
    if fmt:
        try:
            text = text.format(**fmt)
        except Exception:
            pass
    return text

def resolve_language(value: Any) -> str:
    """Язык интерфейса: явная настройка > системная локаль."""
    if value in ("ru", "en"):
        return str(value)
    try:
        from PyQt6.QtCore import QLocale
        return "ru" if QLocale.system().language() == QLocale.Language.Russian else "en"
    except Exception:
        try:
            from PyQt5.QtCore import QLocale
            return "ru" if QLocale.system().language() == QLocale.Russian else "en"
        except Exception:
            return "ru"

LLM_PROMPTS = {
    "ru": {
        "autoselect": (
            "Ты — эксперт по совместимости модов Skyrim AE. Твоя задача — "
            "для каждой конфликтующей категории выбрать ОДИН плагин-победитель.\n\n"
            "ПЛАГИНЫ И ИХ ОПИСАНИЯ:\n{desc_block}\n\n"
            "КОНФЛИКТЫ ПО КАТЕГОРИЯМ:\n{category_data}\n\n"
            "ПРАВИЛА:\n"
            "1. Победителя выбирай ТОЛЬКО из списка плагинов выше.\n"
            "2. Основывайся на описаниях — какой мод отвечает за категорию.\n"
            "3. Если у плагина описание не получено или пусто — оценивай его "
            "по имени плагина и мода (слова в имени: magic, sorcery, weapons, "
            "armor, perks...). Строку пиши, только если имя ЯВНО указывает на "
            "категорию. Если ни описание, ни имя не относятся к категории — "
            "НЕ пиши строку для неё вообще. "
            "НЕ распределяй победителей ради разнообразия: "
            "мод, не упоминающий категорию ни в описании, ни в имени, "
            "не должен её побеждать.\n"
            "4. Категорию world пропускай.\n"
            "5. Не выдумывай названия — используй точное имя плагина из списка.\n"
            "6. Обоснование пиши ПО ФАКТУ из описания. "
            "Запрещены фразы «может косвенно влиять», «вероятно», "
            "«единственный оставшийся».\n\n"
            "ИСПОЛЬЗУЙ ТОЛЬКО ЭТИ ИМЕНА КАТЕГОРИЙ (нижний регистр):\n"
            "  weapons, armor, consumables, magic, npcs, quests, perks, misc\n\n"
            "Это справочник, а не область ответа: отвечай ТОЛЬКО на "
            "категории из блока «КОНФЛИКТЫ ПО КАТЕГОРИЯМ» выше. "
            "Категории, которых нет в этом блоке, ЗАПРЕЩЕНЫ — не пиши о "
            "них строк, даже если описание мода их упоминает.\n\n"
            "ФОРМАТ ОТВЕТА — СТРОГО (одна строка на категорию, "
            "разделитель — символ вертикальной черты):\n"
            "категория | имя_плагина.esp | обоснование\n\n"
            "ПРИМЕР ПРАВИЛЬНОГО ОТВЕТА:\n"
            "magic | Odin - Skyrim Magic Overhaul.esp | Добавляет новые заклинания\n"
            "consumables | Odin - Skyrim Magic Overhaul.esp | Свитки и посохи\n\n"
            "НЕ используй Markdown (**жирный**, # заголовки, списки). "
            "Только строки в указанном формате."
        ),
        "explain": (
            "Пользователь собирает патч совместимости для Skyrim AE.\n\n"
            "Выбранные плагины и их описания:\n{desc_block}\n\n"
            "Уже выбранные победители по категориям:\n{winners}\n\n"
            "Оцени выбор: для каждого победителя скажи, логичен ли он "
            "с учётом описаний модов. Если выбор спорный — отметь явно. "
            "Не выдумывай функции модов, которых нет в описании.\n\n"
            "Формат ответа:\n"
            "категория | ✓ или ⚠ | краткий комментарий (не более 1 строки)"
        ),
        "explain_no_desc": (
            "Пользователь собирает патч совместимости для Skyrim AE.\n\n"
            "Выбранные плагины: {plugins}\n\n"
            "Уже выбранные победители по категориям:\n{winners}\n\n"
            "Оцени выбор: для каждого победителя скажи, логичен ли он "
            "с учётом назначения модов (если знаешь их). "
            "Не выдумывай функции модов, которых не знаешь.\n\n"
            "Формат ответа:\n"
            "категория | ✓ или ⚠ | краткий комментарий"
        ),
        "rules": [
            "1. ИМЕНА ФАЙЛОВ: используй ТОЧНЫЕ имена из ACTIVE PLUGINS, "
            "никогда не меняй .esp → .esl и .esm → .esp. "
            "USSEP — это 'unofficial skyrim special edition patch.esp'.",
            "2. НЕ ВЫДУМЫВАЙ МОДЫ: если плагина нет в ACTIVE PLUGINS — "
            "не упоминай его; если назначение неясно — пиши «назначение не проверено».",
            "3. СОХРАНЯЙ ЧИСЛА: при цитировании CONFIRMED CONFLICTS всегда "
            "пиши точное число, например «30185 записей REFR». "
            "Слова «много», «много записей» запрещены.",
            "4. СОХРАНЯЙ ИМЕНА СИГНАТУР: REFR, INFO, CELL, LAND, DIAL, NPC_, "
            "ACHR, BOOK, WEAP, QUST — точные, не своди к «много».",
            "5. РИСКИ: не пиши «рисков нет»; пиши «низкие, но требуется проверка».",
            "6. НЕТ ДАННЫХ — НЕТ УТВЕРЖДЕНИЙ: если пары нет в CONFIRMED CONFLICTS — "
            "не утверждай, что она конфликтует; пиши «не проверено».",
            "7. ФОРМАТ ОТВЕТА:\n"
            "   - Шаг 1: компактная таблица для ВСЕХ конфликтов, строка на пару. "
            "Колонки: Sig | Пара | Записей | Победитель | Риск.\n"
            "   - Шаг 2: для TOP-3 конфликтов по числу записей — короткий "
            "абзац после таблицы: почему победитель, точный риск, действие.\n"
            "   - Все числа и сигнатуры в таблице сохраняй полностью.\n"
            "   - Объём: 1500-2500 токенов, не больше.",
        ],
        "ctx_no_conflicts": "(нет данных — probe-анализ не запускался)",
        "winner_line": "{group} ({sig}): победитель = {winner}",
        "conflict_line": "  {group}: {n} конфликтов",
        "desc_missing": "  {plugin}: (описание не получено)",
    },
    "en": {
        "autoselect": (
            "You are a Skyrim AE mod-compatibility expert. For each conflicting "
            "category pick exactly ONE winning plugin.\n\n"
            "PLUGINS AND THEIR DESCRIPTIONS:\n{desc_block}\n\n"
            "CONFLICTS BY CATEGORY:\n{category_data}\n\n"
            "RULES:\n"
            "1. Pick the winner ONLY from the plugin list above.\n"
            "2. Base the choice on the descriptions — which mod owns the category.\n"
            "3. If a plugin's description is missing or empty — judge it by the "
            "plugin name and mod name (words in the name: magic, sorcery, "
            "weapons, armor, perks...). Write a line only if the name clearly "
            "points to the category. If neither description nor name relates to "
            "the category — do NOT write a line for it at all. Do not spread "
            "winners for variety: a mod that mentions the category neither in "
            "its description nor in its name must not win it.\n"
            "4. Skip the world category.\n"
            "5. Do not invent names — use the exact plugin name from the list.\n"
            "6. Justify with a fact from the description. Phrases like "
            "\u201cmay indirectly affect\u201d, \u201cprobably\u201d, "
            "\u201cthe only remaining one\u201d are forbidden.\n\n"
            "USE ONLY THESE CATEGORY NAMES (lowercase):\n"
            "  weapons, armor, consumables, magic, npcs, quests, perks, misc\n\n"
            "That list is a reference, not the answer scope: answer ONLY "
            "for the categories present in CONFLICTS BY CATEGORY above. "
            "Categories missing from that block are FORBIDDEN — do not "
            "write lines for them even if a description mentions them.\n\n"
            "STRICT ANSWER FORMAT (one line per category, pipe separator):\n"
            "category | plugin_name.esp | justification\n\n"
            "CORRECT EXAMPLE:\n"
            "magic | Odin - Skyrim Magic Overhaul.esp | Adds new spells\n"
            "consumables | Odin - Skyrim Magic Overhaul.esp | Scrolls and staves\n\n"
            "Do NOT use Markdown (**bold**, # headings, lists). "
            "Only lines in the given format."
        ),
        "explain": (
            "The user is building a Skyrim AE compatibility patch.\n\n"
            "Selected plugins and their descriptions:\n{desc_block}\n\n"
            "Winners already chosen by category:\n{winners}\n\n"
            "Judge the choice: for each winner say whether it is sensible given "
            "the mod descriptions. Flag doubtful choices explicitly. "
            "Do not invent mod features that are not in the description.\n\n"
            "Answer format:\n"
            "category | ✓ or ⚠ | short comment (max 1 line)"
        ),
        "explain_no_desc": (
            "The user is building a Skyrim AE compatibility patch.\n\n"
            "Selected plugins: {plugins}\n\n"
            "Winners already chosen by category:\n{winners}\n\n"
            "Judge the choice: for each winner say whether it is sensible given "
            "what the mods do (if you know them). "
            "Do not invent mod features you do not know.\n\n"
            "Answer format:\n"
            "category | ✓ or ⚠ | short comment"
        ),
        "rules": [
            "1. FILE NAMES: use EXACT plugin names from ACTIVE PLUGINS; never "
            "change .esp → .esl or .esm → .esp. "
            "USSEP is 'unofficial skyrim special edition patch.esp'.",
            "2. NO INVENTED MODS: if a plugin is not in ACTIVE PLUGINS do not "
            "mention it; if its purpose is unclear write \"purpose not verified\".",
            "3. KEEP ALL NUMBERS: when citing CONFIRMED CONFLICTS always write "
            "the exact number, e.g. \"30185 REFR records\". "
            "Words like \"many\" are forbidden.",
            "4. KEEP SIGNATURE NAMES: REFR, INFO, CELL, LAND, DIAL, NPC_, ACHR, "
            "BOOK, WEAP, QUST — exact, never compressed to \"many\".",
            "5. RISKS: never write \"no risks\"; write \"low, but needs verification\".",
            "6. NO DATA — NO CLAIM: if a pair is not in CONFIRMED CONFLICTS, "
            "do not claim it conflicts; write \"not verified\".",
            "7. ANSWER FORMAT:\n"
            "   - Step 1: compact table for ALL conflicts, one row per pair. "
            "Columns: Sig | Pair | Records | Winner | Risk.\n"
            "   - Step 2: for the TOP-3 conflicts by record count write a short "
            "paragraph after the table: why the winner, exact risk, action.\n"
            "   - Keep every number and signature in the table.\n"
            "   - Target length: 1500-2500 tokens, not more.",
        ],
        "ctx_no_conflicts": "(no data — the probe analysis was not run)",
        "winner_line": "{group} ({sig}): winner = {winner}",
        "conflict_line": "  {group}: {n} conflicts",
        "desc_missing": "  {plugin}: (description not fetched)",
    },
}

def llm_prompt(key: str, lang: str, **fmt) -> str:
    table = LLM_PROMPTS.get(lang) or LLM_PROMPTS["ru"]
    template = table.get(key) or LLM_PROMPTS["ru"].get(key, key)
    try:
        return template.format(**fmt)
    except Exception:
        return template

def sig_hint(sig: str, lang: str = "ru") -> str:
    table = TEXT.get(lang) or TEXT["ru"]
    return table.get(f"sig_{sig}") or TEXT["ru"].get(f"sig_{sig}") or sig

def group_name(group: str, lang: str = "ru") -> str:
    return t(f"cat_{group}", lang)

# ---------------------------------------------------------------------------
# Policy engine
# ---------------------------------------------------------------------------

POLICY_SCHEMA_VERSION = "mo2-llm-policy/1.0"

def safe_patch_file_name(patch_name: str, make_esl: bool = False) -> str:
    """Имя файла патча после санитизации — то же, что пишет скрипт.

    P1-13: суффикс выводится только из make_esl, а не из расширения ввода:
    «Test.esp» + make_esl=True нормализуется в «Test.esl». Обратный случай
    («Test.esl» при выключенной галочке) тоже нормализуем: флаг «Создать как
    ESL» — единственный источник истины для SetIsESL, иначе имя файла и
    light-флаг патча противоречили бы друг другу.
    """
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(patch_name)).strip("._")
    if name.lower().endswith((".esp", ".esm", ".esl")):
        name = name[:-4]
    if not name:
        name = "LLM_AutoPatch"
    return name + (".esl" if make_esl else ".esp")


def safe_mod_folder_name(raw: str) -> str:
    """P1-10: безопасное имя папки мода из произвольного текста.

    Сырой ввод поля «имя патча» больше не склеивается с путём: допустимы
    только [A-Za-z0-9 _.()-], пробелы сворачиваются, ведущие/хвостовые
    точки и пробелы срезаются (иначе «..» уводит путь за пределы mods).
    """
    name = re.sub(r"[^A-Za-z0-9 _.()\-]", "_", str(raw or "").strip())
    name = re.sub(r"\s+", " ", name).strip(" .")
    if not name:
        name = "LLM_Patch"
    return name[:80]


def file_sha256(path) -> str:
    """SHA-256 файла для манифеста; '' если файл не читается."""
    import hashlib
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    except Exception:
        return ""
    return h.hexdigest()


class PatchManifest:
    """P1-10: манифест файлов патчей, созданных плагином.

    Плагином могут удаляться/перемещаться только файлы из манифеста.
    Запись: JSON рядом с плагином (тот же паттерн, что probe_cache.json);
    ключ — нормализованный путь, значение — размер/mtime/SHA-256/время.
    """

    def __init__(self, path):
        self.path = Path(path)
        self.entries: dict = {}
        self.load()

    @staticmethod
    def _key(p) -> str:
        try:
            return str(Path(p).resolve()).lower()
        except Exception:
            return str(p).lower()

    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            self.entries = {}
            return
        if isinstance(data, dict) and isinstance(data.get("files"), dict):
            self.entries = data["files"]

    def save(self) -> None:
        try:
            self.path.write_text(
                json.dumps({"version": 1, "files": self.entries},
                           ensure_ascii=False, indent=1),
                encoding="utf-8")
        except Exception as exc:
            log_error(f"patch manifest save failed: {safe_error(exc)}")

    def record(self, p, sha256: str = "") -> None:
        key = self._key(p)
        st = None
        try:
            st = Path(p).stat()
        except Exception:
            pass
        self.entries[key] = {
            "name": Path(p).name,
            "size": st.st_size if st else -1,
            "mtime": st.st_mtime if st else 0.0,
            "sha256": sha256 or file_sha256(p),
            "recorded_at": time.time(),
        }
        self.save()

    def is_ours(self, p) -> bool:
        return self._key(p) in self.entries

    def remove(self, p) -> None:
        if self.entries.pop(self._key(p), None) is not None:
            self.save()

SKYRIM_AE_SIGNATURES = [
    "WEAP", "AMMO", "ARMO", "BOOK", "INGR", "ALCH", "SCRL", "SLGM",
    "FOOD", "CONT", "FLOR", "FURN", "ACTI", "TREE", "STAT", "MSTT",
    "NPC_", "RACE", "FACT", "QUST", "DIAL", "SCEN", "MGEF", "SPEL",
    "ENCH", "SHOU", "WOOP", "REFR", "CELL", "WRLD", "LCTN", "KYWD",
    "LSCR", "LVLI", "LVLN", "LVSP", "COBJ", "GMST", "GLOB", "PERK",
    # подписи из SIGNATURE_GROUPS, которые раньше отвергал валидатор
    "ARMA", "CLAS", "OTFT", "INFO", "KEYM", "KYWD",
]

# Каждая сигнатура только в одной группе: иначе дерево показывает её дважды,
# a _wizard_collect_winners() по sig терял один из выборов.
SIGNATURE_GROUPS = {
    "weapons":     ["WEAP", "AMMO"],
    "armor":       ["ARMO", "ARMA"],
    "consumables": ["ALCH", "INGR", "FOOD", "SCRL", "SLGM", "BOOK"],
    "magic":       ["MGEF", "SPEL", "ENCH", "SHOU", "WOOP", "LVSP", "LVLI"],
    "npcs":        ["NPC_", "RACE", "FACT", "CLAS", "OTFT"],
    "quests":      ["QUST", "DIAL", "SCEN", "INFO"],
    "world":       ["REFR", "CELL", "WRLD", "LCTN", "KEYM", "KYWD"],
    "misc":        ["CONT", "FLOR", "FURN", "ACTI", "TREE", "STAT", "GMST"],
    "perks":       ["PERK"],
}

# SIG_TO_GROUP строится после SIGNATURE_GROUPS — раньше был объявлен раньше
# и падал с NameError при импорте модуля.
SIG_TO_GROUP = {
    sig.upper(): group
    for group, signatures in SIGNATURE_GROUPS.items()
    for sig in signatures
}

# Ключевые слова в имени мода, указывающие на категорию
# Ключевые слова двуязычные: описания приходят и на ru (Nexus-русские
# summary, встроенные описания официальных мастеров), и на en. Английский
# список в одиночку отфильтровывал все категории при ru-описаниях, и
# автовыбор отвечал «нет конфликтов», хотя дерево показывало их.
CATEGORY_KEYWORDS = {
    "weapons": [
        "weapon", "wep", "sword", "blade", "bow", "arrow", "axe", "mace",
        "dagger", "combat", "armory", "arsenal",
        "оружие", "клинок", "меч", "топор", "лук", "стрела", "кинжал",
        "боевое",
    ],
    "armor": [
        "armor", "armour", "clothing", "apparel", "equip", "outfit",
        "shield", "helmet",
        "броня", "доспех", "одежда", "шлем", "щит", "пластина",
    ],
    "consumables": [
        "alchemy", "potion", "ingredient", "food", "drink", "cook",
        "recipe", "consum",
        "зелье", "алхимия", "ингредиент", "еда", "рецепт", "готовка",
        "питие",
    ],
    "magic": [
        "magic", "spell", "mage", "wizard", "enchant", "enchanting",
        "conjuration", "destruction", "restoration", "illusion",
        "alteration", "mysticism", "odin", "apocalypse", "triumvirate",
        "arcanum", "overhaul",
        "магия", "заклинание", "маг", "чародей", "чары", "колдовство",
        "чародейство", "перевоплощение", "разрушение", "восстановление",
        "иллюзия", "преображение",
    ],
    "npcs": [
        "npc", "follower", "companion", "ai overhaul", "face", "body",
        "race", "character", "citizen",
        "нпс", "последователь", "спутник", "раса", "персонаж",
        "лицо", "тело", "житель",
    ],
    "quests": [
        "quest", "dialog", "story", "chapter", "adventure", "expansion",
        "cutting room",
        "квест", "задание", "диалог", "сюжет", "глава", "приключение",
        "дополнение",
    ],
    "misc": [
        "book", "note", "sign", "clutter", "furniture",
        "flora", "tree", "grass", "road", "clutter",
        "книга", "записка", "вывеска", "хлам", "мебель", "растение",
        "трава", "дерево", "дорога", "статуя",
    ],
    "fix": [
        "fix", "patch", "bugfix", "unofficial", "ussep", "usmp", "usleep",
        "waccf",
        "исправление", "патч", "багфикс", "официальный", "неофициальный",
        "фикс",
    ],
}

# Встроенные фактические описания официальных мастеров/DLC — автовыбор не
# должен зависеть от сети: DDG за captcha-challenge, кэш описаний может быть
# пуст (лог MO2 05:18). Ключ — базовое имя плагина в нижнем регистре,
# без расширения. Значение: (русское, английское) описание.
KNOWN_PLUGIN_DESCRIPTIONS = {
    "skyrim": (
        "Официальный мастер The Elder Scrolls V: Skyrim — базовые записи "
        "игры: мир, расы, фракции, предметы, квесты, голосовые строки.",
        "Official master of The Elder Scrolls V: Skyrim — base game records: "
        "world, races, factions, items, quests, voice lines.",
    ),
    "update": (
        "Официальный мастер патчей Skyrim — исправления ошибок и правки "
        "баланса от Bethesda, грузится после Skyrim.esm.",
        "Official Skyrim patch master — Bethesda bug fixes and balance "
        "tweaks, loaded after Skyrim.esm.",
    ),
    "dawnguard": (
        "Официальный DLC-мастер The Elder Scrolls V: Skyrim — Dawnguard: "
        "сюжет о владетеле вампиров, новые локации, души, оружие и заклинания.",
        "Official DLC master of The Elder Scrolls V: Skyrim — Dawnguard: "
        "vampire lord storyline, new locations, souls, weapons and spells.",
    ),
    "hearthfires": (
        "Официальный DLC-мастер The Elder Scrolls V: Skyrim — Hearth Fires: "
        "поместья, усыновление детей, готовка, рыбалка, посохи.",
        "Official DLC master of The Elder Scrolls V: Skyrim — Hearth Fires: "
        "homesteads, adopted children, cooking, fishing, staves.",
    ),
    "dragonborn": (
        "Официальный DLC-мастер The Elder Scrolls V: Skyrim — Dragonborn: "
        "остров Солстхейм, крики Драконжрецов, новые квесты и предметы.",
        "Official DLC master of The Elder Scrolls V: Skyrim — Dragonborn: "
        "island of Solstheim, Dragon Priest shouts, new quests and items.",
    ),
    "fallout4": (
        "Официальный мастер Fallout 4 — базовые записи игры: Пустошь, "
        "поселения, перки, квесты, предметы.",
        "Official master of Fallout 4 — base game records: Commonwealth, "
        "settlements, perks, quests, items.",
    ),
    "automatron": (
        "Официальный DLC-мастер Fallout 4 — Automatron: верстак роботов, "
        "спутники-роботы, сюжет Механиста.",
        "Official DLC master of Fallout 4 — Automatron: robot workbench, "
        "robot companions, Mechanist storyline.",
    ),
}

@dataclass
class PolicyRule:
    signature: str
    operation: str
    priority: int = 50
    match: dict = None
    id: str = ""

    def __post_init__(self):
        if self.match is None:
            self.match = {}

@dataclass
class Policy:
    id: str
    name: str
    version: str
    author: str
    description: str
    rules: list
    source_path: str = ""
    game: list = None
    requires: list = None
    conflicts_with: list = None

    def __post_init__(self):
        if self.game is None:
            self.game = ["skyrimse", "skyrimae"]
        if self.requires is None:
            self.requires = []
        if self.conflicts_with is None:
            self.conflicts_with = []

class PolicyValidationError(Exception):
    pass

class PolicyLoader:
    """Loads, validates and stores policies from a folder."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.policies: dict = {}
        self.errors: list = []

    def ensure_folder(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)

    def load_all(self) -> None:
        """Ошибки храним как (ключ, fmt) — UI перерисует их на языке
        пользователя. Одно битое правило не выкидывает всю политику."""
        self.policies.clear()
        self.errors.clear()
        self.ensure_folder()

        try:
            entries = sorted(self.folder.iterdir())
        except Exception as exc:
            self.errors.append(("policy_folder_error", {"err": safe_error(exc)}))
            return

        for path in entries:
            if not path.is_file():
                continue
            if path.suffix in (".yaml", ".yml"):
                self.errors.append(
                    ("policy_yaml_skipped", {"name": path.name})
                )
                continue
            if path.suffix != ".json":
                continue
            try:
                policy = self._load_one(path)
            except Exception as exc:
                self.errors.append(
                    ("policy_load_failed",
                     {"name": path.name, "err": safe_error(exc)})
                )
                continue
            if policy.id in self.policies:
                self.errors.append(
                    ("policy_duplicate_id", {"name": path.name, "id": policy.id})
                )
                continue
            self.policies[policy.id] = policy

    def _load_one(self, path: Path) -> Policy:
        raw = path.read_text(encoding="utf-8", errors="replace")
        data = json.loads(raw)

        schema = data.get("schema", "")
        if schema != POLICY_SCHEMA_VERSION:
            raise PolicyValidationError(
                f"unknown schema {schema!r} (expected {POLICY_SCHEMA_VERSION!r}) / "
                f"неизвестная схема"
            )

        policy_id = str(data.get("id", "")).strip()
        if not policy_id:
            raise PolicyValidationError(
                "missing 'id' field / отсутствует поле 'id'"
            )

        raw_rules = data.get("rules") or []
        if not isinstance(raw_rules, list) or not raw_rules:
            raise PolicyValidationError(
                "'rules' is empty / поле 'rules' пустое"
            )

        rules: list = []
        skipped = 0
        for idx, item in enumerate(raw_rules):
            if not isinstance(item, dict):
                skipped += 1
                self.errors.append(("policy_rule_skipped", {
                    "name": path.name, "idx": idx,
                    "reason": "rule is not an object",
                }))
                continue
            sig = str(item.get("signature", "")).strip().upper()
            if sig not in SKYRIM_AE_SIGNATURES:
                skipped += 1
                self.errors.append(("policy_rule_skipped", {
                    "name": path.name, "idx": idx,
                    "reason": f"unknown signature {sig!r}",
                }))
                continue
            op = str(item.get("operation", "forward")).strip().lower()
            # P0-2: delete отклоняется на валидации. SetIsDeleted(winner)
            # выполнялся вне gPatch и менял исходные плагины (включая
            # мастеры под -AllowMasterFilesEdit), а пустой патч выглядел
            # для вызывающей стороны успехом. Безопасной семантики пока нет.
            if op == "delete":
                skipped += 1
                self.errors.append(("policy_rule_skipped", {
                    "name": path.name, "idx": idx,
                    "reason": ("operation 'delete' is not supported: it would "
                               "modify source plugins outside the patch"),
                }))
                continue
            # P1-3: forward_fields — пофайловое копирование не реализовано;
            # молчаливое копирование всей записи запрещено (audit P1-3).
            if op == "forward_fields":
                skipped += 1
                self.errors.append(("policy_rule_skipped", {
                    "name": path.name, "idx": idx,
                    "reason": ("operation 'forward_fields' is not supported "
                               "yet: per-field copy is not implemented, and "
                               "whole-record copy would change more data "
                               "than expected"),
                }))
                continue
            # один набор операций совпадает с тем, что компилирует compile()
            if op not in ("pick_from", "forward", "winner"):
                skipped += 1
                self.errors.append(("policy_rule_skipped", {
                    "name": path.name, "idx": idx,
                    "reason": f"unknown operation {op!r}",
                }))
                continue
            raw_priority = item.get("priority", 50)
            try:
                priority = int(raw_priority)
            except (TypeError, ValueError):
                skipped += 1
                self.errors.append(("policy_rule_skipped", {
                    "name": path.name, "idx": idx,
                    "reason": f"priority {raw_priority!r} is not a number",
                }))
                continue
            rules.append(PolicyRule(
                id=str(item.get("id", f"rule_{idx}")),
                signature=sig,
                operation=op,
                priority=priority,
                match=dict(item.get("match", {}) or {}),
            ))

        if skipped:
            self.errors.append(("policy_rules_partial", {
                "name": path.name, "n": skipped, "total": len(raw_rules),
            }))

        if not rules:
            raise PolicyValidationError(
                "no valid rules left / ни одно правило не прошло проверку"
            )

        return Policy(
            id=policy_id,
            name=str(data.get("name", policy_id)),
            version=str(data.get("version", "0.0")),
            author=str(data.get("author", "unknown")),
            description=str(data.get("description", "")),
            rules=rules,
            source_path=str(path),
            game=list(data.get("game", ["skyrimse", "skyrimae"])),
            requires=list(data.get("requires", []) or []),
            conflicts_with=list(data.get("conflicts_with", []) or []),
        )

    def resolve_dependencies(self, selected_ids: list) -> tuple:
        """Возвращает (ordered_ids, missing, cycles)."""
        resolved: list = []
        visiting: set = set()
        cycles: list = []
        missing: list = []

        def visit(pid, chain):
            if pid in resolved:
                return
            if pid in visiting:
                cycles.append(" -> ".join(chain + [pid]))
                return
            policy = self.policies.get(pid)
            if policy is None:
                missing.append(pid)
                return
            visiting.add(pid)
            for dep in policy.requires:
                dep_id = dep.split("@", 1)[0]
                if dep_id not in self.policies:
                    missing.append(dep_id)
                    continue
                visit(dep_id, chain + [pid])
            visiting.discard(pid)
            resolved.append(pid)

        for sid in selected_ids:
            visit(sid, [])

        return resolved, missing, cycles

class PolicyCompiler:
    """Compiles a list of Policy objects into a Pascal xEdit script."""

    @staticmethod
    def compile(policies: list, patch_name: str = "LLM_PolicyPatch",
                make_esl: bool = False) -> str:
        if not policies:
            raise ValueError("No policies to compile / Нет политик для компиляции")

        # P0-2: защитный уровень — даже если правило прошло мимо валидатора
        # (например, загружено напрямую), delete не компилируется:
        # SetIsDeleted менял бы исходные плагины вне gPatch.
        # P1-3: forward_fields — пофайловое копирование не реализовано,
        # молчаливое копирование всей записи запрещено (audit P1-3).
        for policy in policies:
            for rule in policy.rules:
                if rule.operation == "delete":
                    raise ValueError(
                        "operation 'delete' is not supported: it would modify "
                        "source plugins outside the patch (audit P0-2)"
                    )
                if rule.operation == "forward_fields":
                    raise ValueError(
                        "operation 'forward_fields' is not supported yet: "
                        "per-field copy is not implemented, and whole-record "
                        "copy would change more data than expected "
                        "(audit P1-3)"
                    )

        safe_patch = safe_patch_file_name(patch_name, make_esl=make_esl)

        # Собираем все правила
        all_rules: list = []
        for policy in policies:
            for rule in policy.rules:
                all_rules.append((policy, rule))
        # P1-3: детерминированный tie-break при равном приоритете
        all_rules.sort(key=lambda x: (-x[1].priority,
                                      str(x[0].id), str(x[1].id)))

        # Какие плагины могут быть источниками
        source_plugins: set = set()
        for _, rule in all_rules:
            sp = rule.match.get("source_plugin") or []
            for p in sp:
                source_plugins.add(p)

        lines: list = []
        lines.append("unit PolicyPatch;")
        lines.append("")
        lines.append("var")
        lines.append("  gPatch: IInterface;")
        lines.append("")

        # Хелпер: найти запись в конкретном плагине
        lines.append("function GetOverrideInFile(e: IInterface; fname: string): IInterface;")
        lines.append("var")
        lines.append("  base: IInterface;")
        lines.append("  ovr: IInterface;")
        lines.append("  i: integer;")
        lines.append("begin")
        lines.append("  Result := nil;")
        lines.append("  base := MasterOrSelf(e);")
        lines.append("  if not Assigned(base) then Exit;")
        lines.append("  if SameText(GetFileName(base), fname) then begin")
        lines.append("    Result := base;")
        lines.append("    Exit;")
        lines.append("  end;")
        lines.append("  for i := 0 to OverrideCount(base) - 1 do begin")
        lines.append("    ovr := OverrideByIndex(base, i);")
        lines.append("    if SameText(GetFileName(ovr), fname) then begin")
        lines.append("      Result := ovr;")
        lines.append("      Exit;")
        lines.append("    end;")
        lines.append("  end;")
        lines.append("end;")
        lines.append("")

        lines.append("var")
        lines.append("  gCopied: integer;")
        lines.append("")
        lines.append("function Initialize: integer;")
        lines.append("begin")
        lines.append("  Result := 0;")
        lines.append("  gCopied := 0;")
        lines.append(f"  gPatch := AddNewFileName('{safe_patch}');")
        lines.append("  if not Assigned(gPatch) then begin")
        lines.append("    AddMessage('Failed to create patch file');")
        lines.append("    Result := 1;")
        lines.append("    Exit;")
        lines.append("  end;")
        # P1-13: флаг ESL выводится из make_esl, а не из суффикса safe_patch —
        # иначе имя файла и light-флаг могли противоречить друг другу
        if make_esl:
            # probeAB: a file created with the .esl name does not get the light
            # flag on its own (auto flag=0); SetIsESL(file, True) sets it (-1).
            lines.append("  try")
            lines.append("    SetIsESL(gPatch, True);")
            lines.append("    AddMessage('ESL flag set');")
            lines.append("  except")
            lines.append("    AddMessage('WARNING: could not set the ESL flag');")
            lines.append("  end;")
        lines.append("  AddMasterIfMissing(gPatch, 'Skyrim.esm', True);")
        lines.append("  AddMasterIfMissing(gPatch, 'Update.esm', True);")
        lines.append("  AddMasterIfMissing(gPatch, 'Dawnguard.esm', True);")
        lines.append("  AddMasterIfMissing(gPatch, 'HearthFires.esm', True);")
        lines.append("  AddMasterIfMissing(gPatch, 'Dragonborn.esm', True);")
        lines.append("  AddMessage('Policy patch initialized');")
        lines.append("end;")
        lines.append("")

        # Собираем уникальные подписи, которые используются в правилах
        used_signatures = sorted(set(
            rule.signature for _, rule in all_rules
        ))

        def emit_guarded_copy(src_expr: str, indent: str,
                              label: str = "Copied") -> None:
            #Collision guard (same pattern as the chat generator): a nil result
            #or an exception produces a SKIP message; the script never aborts.
            lines.append(f"{indent}try")
            lines.append(f"{indent}  cp := wbCopyElementToFile({src_expr}, gPatch, False, True);")
            lines.append(f"{indent}  if Assigned(cp) then begin")
            lines.append(f"{indent}    gCopied := gCopied + 1;")
            lines.append(f"{indent}    AddMessage('{label} ' + sig + ' ' + "
                         f"IntToHex(FormID(e), 8) + ' from ' + GetFileName({src_expr}));")
            lines.append(f"{indent}  end")
            lines.append(f"{indent}  else")
            lines.append(f"{indent}    AddMessage('SKIP copy (collision): ' + sig + ' ' + "
                         f"IntToHex(FormID(e), 8));")
            lines.append(f"{indent}except")
            lines.append(f"{indent}  AddMessage('SKIP copy (error): ' + sig + ' ' + "
                         f"IntToHex(FormID(e), 8));")
            lines.append(f"{indent}end;")

        lines.append("function Process(e: IInterface): integer;")
        lines.append("var")
        lines.append("  winner: IInterface;")
        lines.append("  sig: string;")
        lines.append("  src: IInterface;")
        lines.append("  fname: string;")
        lines.append("  cp: IInterface;")
        lines.append("begin")
        lines.append("  Result := 0;")
        lines.append("  sig := Signature(e);")
        lines.append("  if sig = 'TES4' then Exit;")
        if used_signatures:
            cond_parts = [f"(sig <> '{s}')" for s in used_signatures]
            lines.append("  if " + " and ".join(cond_parts) + " then Exit;")
        # IsMaster не требуется: базовая запись обычного .esp тоже конфликтует
        lines.append("  if not SameText(GetFileName(e), GetFileName(MasterOrSelf(e))) then Exit;")
        lines.append("  winner := WinningOverride(e);")
        lines.append("  if not Assigned(winner) then Exit;")
        lines.append("  if SameText(GetFileName(winner), GetFileName(e)) then Exit;")
        lines.append("")

        # P1-3: ровно одно правило на запись. Правила с одинаковой сигнатурой
        # образуют if/else if цепочку в порядке приоритета (tie-break —
        # детерминированный, см. сортировку выше). Побеждает первое
        # применимое правило — то, которое может подействовать; промах
        # всей цепочки логируется. forward_fields отсекается валидатором
        # и guard'ом compile(), до генератора не доходит.
        def q(s) -> str:
            return str(s).replace("'", "''")

        sig_groups: dict = {}
        for policy, rule in all_rules:
            sig_groups.setdefault(rule.signature, []).append((policy, rule))

        for sig_name in sorted(sig_groups):
            group = sig_groups[sig_name]
            lines.append(f"  // === {sig_name}: {len(group)} rule(s), "
                         f"first applicable wins ===")
            lines.append(f"  if sig = '{sig_name}' then begin")
            for pos, (policy, rule) in enumerate(group):
                kw = "if" if pos == 0 else "else if"
                lines.append(f"    // [{policy.id}] {rule.id} "
                             f"(priority {rule.priority})")
                bi = "      "
                if rule.operation == "pick_from":
                    sp_list = [str(s).strip()
                               for s in (rule.match.get("source_plugin") or [])
                               if str(s).strip()]
                    if not sp_list:
                        # валидатор такое не пропустит; защита на уровне кода
                        lines.append(f"    {kw} False then begin")
                        lines.append(f"{bi}AddMessage('SKIP (no source_plugin)');")
                        lines.append("    end")
                        continue
                    conds = " or ".join(
                        f"Assigned(GetOverrideInFile(e, '{q(s)}'))"
                        for s in sp_list)
                    lines.append(f"    {kw} {conds} then begin")
                    lines.append(f"{bi}fname := '{q(sp_list[0])}';")
                    lines.append(f"{bi}src := GetOverrideInFile(e, fname);")
                    # P1-3: перебор всех source_plugin как fallback
                    for s in sp_list[1:]:
                        lines.append(f"{bi}if not Assigned(src) then begin")
                        lines.append(f"{bi}  src := "
                                     f"GetOverrideInFile(e, '{q(s)}');")
                        lines.append(f"{bi}  if Assigned(src) then "
                                     f"fname := '{q(s)}';")
                        lines.append(f"{bi}end;")
                    lines.append(f"{bi}if Assigned(src) then begin")
                    lines.append(f"{bi}  AddRequiredElementMasters(src, gPatch, False);")
                    emit_guarded_copy("src", bi + "  ")
                    lines.append(f"{bi}end;")
                    lines.append("    end")
                elif rule.operation == "forward":
                    sp_list = [str(p).strip()
                               for p in (rule.match.get("winner_plugin") or [])
                               if str(p).strip()]
                    if sp_list:
                        parts = [
                            f"SameText(GetFileName(winner), '{q(p)}')"
                            for p in sp_list
                        ]
                        cond = "(" + " or ".join(parts) + ")"
                    else:
                        cond = "True"
                    lines.append(f"    {kw} {cond} then begin")
                    lines.append(f"{bi}AddRequiredElementMasters(winner, gPatch, False);")
                    emit_guarded_copy("winner", bi)
                    lines.append("    end")
                elif rule.operation == "winner":
                    lines.append(f"    {kw} True then begin")
                    lines.append(f"{bi}AddRequiredElementMasters(winner, gPatch, False);")
                    emit_guarded_copy("winner", bi)
                    lines.append("    end")
                else:
                    # недостижимо: валидатор и guard'ы отклоняют неизвестные
                    lines.append(f"    {kw} False then begin")
                    lines.append(f"{bi}AddMessage('SKIP (unknown operation)');")
                    lines.append("    end")
            lines.append("    else")
            lines.append("      AddMessage('SKIP (no applicable rule): ' + sig "
                         "+ ' ' + IntToHex(FormID(e), 8));")
            lines.append("  end;")
            lines.append("")

        lines.append("end;")
        lines.append("")
        lines.append("function Finalize: integer;")
        lines.append("begin")
        lines.append("  Result := 0;")
        lines.append("  if Assigned(gPatch) then begin")
        lines.append("    CleanMasters(gPatch);")
        lines.append("    AddMessage('Masters cleaned, file marked as dirty');")
        lines.append("  end;")
        lines.append("  if gCopied = 0 then begin")
        lines.append(
            "    AddMessage('WARNING: no records copied - the patch is empty');"
        )
        lines.append("    Result := 1;")
        lines.append("  end;")
        lines.append("  AddMessage('Policy patch complete: copied ' + IntToStr(gCopied));")
        lines.append("end;")
        lines.append("")
        lines.append("end.")

        return "\n".join(lines)

# ---------------------------------------------------------------------------
# Main dialog
# ---------------------------------------------------------------------------

class PluginCheckDelegate(QStyledItemDelegate):
    """Рисует видимый квадрат чекбокса у каждого элемента списка плагинов.

    Нативный индикатор QListWidget ведёт себя по-разному: у неотмеченных
    строк он не рисуется, а текст базового делегата при этом стартует с
    левого края (наезжая на индикатор), у отмеченных — после него. Поэтому
    строка рисуется целиком этим делегатом: фон строки, квадрат чекбокса
    и текст — без вызова базового paint().
    """

    BOX = 14
    TEXT_X = 29  # базовый делегат ставит текст для отмеченных строк сюда же

    @staticmethod
    def _int(value) -> int:
        """int из enum Qt (PyQt5/6 возвращают разные типы)."""
        return int(getattr(value, "value", value) or 0)

    def paint(self, painter, option, index) -> None:
        role = Qt.ItemDataRole.CheckStateRole if QT6 else Qt.CheckStateRole
        checked_const = Qt.CheckState.Checked if QT6 else Qt.Checked
        checked = self._int(index.data(role)) == self._int(checked_const)
        if hasattr(QStyle, "State"):
            sel_const = QStyle.State.State_Selected
        elif hasattr(QStyle, "StateFlag"):
            sel_const = QStyle.StateFlag.State_Selected
        else:
            sel_const = QStyle.State_Selected
        selected = bool(option.state & sel_const)

        r = option.rect
        painter.save()
        # фон строки (selection подсвечивается тем же цветом, что и в QSS)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(
            QColor(THEME["selected"] if selected else THEME["panel"]))
        painter.drawRect(r)

        # квадрат чекбокса
        x = r.left() + 6
        y = r.top() + (r.height() - self.BOX) // 2
        if checked:
            painter.setBrush(QColor(THEME["accent"]))
            painter.setPen(QColor(THEME["accent"]))
            painter.drawRoundedRect(x, y, self.BOX, self.BOX, 3, 3)
            painter.setPen(QColor("#201505"))
            painter.drawLine(x + 3, y + 7, x + 6, y + 10)
            painter.drawLine(x + 6, y + 10, x + 11, y + 4)
        else:
            painter.setBrush(QColor(THEME["field"]))
            painter.setPen(QColor(THEME["border"]))
            painter.drawRoundedRect(x, y, self.BOX, self.BOX, 3, 3)

        # текст (как у базового делегата: шрифт элемента, foreground или
        # палитра; усечение с многоточием по правому краю)
        display_role = (Qt.ItemDataRole.DisplayRole if QT6
                        else Qt.DisplayRole)
        text = index.data(display_role) or ""
        fg_role = (Qt.ItemDataRole.ForegroundRole if QT6
                   else Qt.ForegroundRole)
        fg = index.data(fg_role)
        if selected:
            color = THEME["sel_text"]
        elif isinstance(fg, QColor):
            color = fg.name()
        else:
            color = THEME["text"]
        painter.setFont(option.font)
        painter.setPen(QColor(color))
        elide = (Qt.TextElideMode.ElideRight if QT6 else Qt.ElideRight)
        align = (Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
                 if QT6 else Qt.AlignLeft | Qt.AlignVCenter)
        fm = painter.fontMetrics()
        avail = r.right() - self.TEXT_X - 6
        text = fm.elidedText(str(text), elide, max(avail, 0))
        painter.drawText(
            QRect(r.left() + self.TEXT_X, r.top(), avail, r.height()),
            align, text)
        painter.restore()


class MainDialog(QDialog):
    # P0-1: маршалинг muтирующего вызова из фонового потока в GUI-поток.
    # В реальном Qt emit из другого потока даёт queued-соединение — слот
    # _on_confirm_requested исполняется в цикле событий GUI; в тестовом
    # стенде сигнал вызывается синхронно в текущем потоке.
    confirm_requested = pyqtSignal(dict)
    # P1-8: диспетчер mobase-вызовов из рабочих/HTTP-потоков. Привязка
    # к этому диалогу выполняется в __init__ через
    # plugin.attach_dialog_dispatcher(self): emit из другого потока даёт
    # queued connection — _run_dispatch_job исполняется в GUI-потоке.
    dispatch_job = pyqtSignal(object)

    def __init__(self, plugin):
        super().__init__(plugin.parent_widget)
        self.plugin = plugin
        # P1-8: диалог — GUI-получатель диспетчера mobase-вызовов
        attach = getattr(plugin, "attach_dialog_dispatcher", None)
        self.dispatcher = (attach(self) if callable(attach)
                           else MainThreadDispatcher())
        self.organizer = plugin.organizer
        self.worker: Optional[Worker] = None
        # колбэки текущего воркера; дёргаются только в GUI-потоке
        # через связные слоты _on_worker_* (см. start_worker)
        self._worker_callback: Optional[Callable[[Any], None]] = None
        self._worker_on_error: Optional[Callable[[str], None]] = None
        self.last_script = ""
        self.widgets: dict = {}
        # журнал аудита muтирующих вызовов (P0-1): в памяти + GUI-лог
        self._audit_entries: list = []

        # реестр переводимых виджетов: (widget, key, mode, fmt)
        self._texts: list = []
        self._tab_titles: list = []
        self._headers: list = []
        self._combo_items: list = []
        self._nexus_status: tuple = ("info", "nexus_unchecked", {})
        self._worker_state: Optional[str] = None
        self._cancel_event: Optional[threading.Event] = None
        self._patch_target_name = ""
        self._lang = resolve_language(DEFAULTS.get("language", "ru"))

        self.setWindowTitle(t("plugin_display_name", self._lang))
        self.resize(1280, 900)
        self.setStyleSheet(THEME_QSS)

        self._load_settings()
        self._build_ui()
        # P0-1: muтирующие вызовы подтверждает пользователь в GUI-потоке
        self.confirm_requested.connect(self._on_confirm_requested)
        self._load_mcp_servers()
        self._install_shortcuts()
        self._load_probe_cache()

        # Периодический сброс буфера лога (для вызовов из фоновых потоков)
        self._log_flush_timer = QTimer(self)
        self._log_flush_timer.setInterval(200)
        self._log_flush_timer.timeout.connect(self._flush_policy_log)
        self._log_flush_timer.start()

    # ----------------------------- settings -------------------------------

    @staticmethod
    def _as_bool(value: Any, default: bool = False) -> bool:
        """bool("false") == True — поэтому строки читаем явно."""
        if isinstance(value, bool):
            return value
        if value is None:
            return default
        text = str(value).strip().lower()
        if text in ("1", "true", "yes", "on"):
            return True
        if text in ("0", "false", "no", "off", ""):
            return False
        return bool(value)

    @staticmethod
    def _as_int(value: Any, default: int) -> int:
        try:
            return int(str(value).strip())
        except (TypeError, ValueError):
            return default

    def _get_setting(self, key: str, cast: Optional[str] = None) -> Any:
        default = DEFAULTS.get(key)
        try:
            value = self.organizer.pluginSetting(PLUGIN_NAME, key)
        except Exception:
            return default
        if value is None:
            return default
        if cast == "bool":
            return self._as_bool(value, bool(default))
        if cast == "int":
            return self._as_int(value, int(default or 0))
        return value

    def _set_setting(self, key: str, value: Any) -> None:
        try:
            self.organizer.setPluginSetting(PLUGIN_NAME, key, value)
        except Exception as exc:
            log_error(f"failed to save setting {key}: {safe_error(exc)}")

    _CASTS = {
        "auto_tools": "bool",
        "patch_esl": "bool",
        "enrich_descriptions": "bool",
        "llm_timeout": "int",
        "llm_max_tokens": "int",
        "setup_done": "bool",
    }

    def _load_settings(self) -> None:
        self.settings = {
            key: self._get_setting(key, self._CASTS.get(key))
            for key in DEFAULTS
        }
        self._lang = resolve_language(self.settings.get("language", "ru"))

    def _save_settings(self) -> None:
        missing: list = []

        def read(key: str, getter, fallback):
            widget = self.widgets.get(key)
            if widget is None:
                # раньше отсутствующий виджет молча перезаписывал
                # сохранённое значение дефолтом
                missing.append(key)
                return fallback
            try:
                return getter(widget)
            except Exception as exc:
                missing.append(key)
                log_error(f"read setting {key}: {safe_error(exc)}")
                return fallback

        values: dict = {
            "language": read("language", lambda w: w.currentData(),
                             self.settings.get("language", "ru")),
            "llm_provider": read("provider", lambda w: w.currentText(),
                                 self.settings.get("llm_provider", "ollama")),
            "llm_url": read("llm_url", lambda w: w.text().strip(),
                            self.settings.get("llm_url", "")),
            "llm_model": read("llm_model", lambda w: w.text().strip(),
                              self.settings.get("llm_model", "")),
            "llm_api_key": read("llm_key", lambda w: w.text(),
                                self.settings.get("llm_api_key", "")),
            "llm_timeout": read("llm_timeout", lambda w: w.value(),
                                self.settings.get("llm_timeout", 120)),
            "nexus_key": read("nexus_key", lambda w: w.text(),
                              self.settings.get("nexus_key", "")),
            "nexus_app": read("nexus_app", lambda w: w.text().strip(),
                              self.settings.get("nexus_app", PLUGIN_NAME)),
            "system_prompt": read("prompt", lambda w: w.toPlainText(),
                                  self.settings.get("system_prompt", DEFAULT_SYSTEM_PROMPT)),
            "xedit_path": read("xedit", lambda w: w.text().strip(),
                               self.settings.get("xedit_path", "")),
            "patch_name": read("patch_name", lambda w: w.text().strip(),
                               self.settings.get("patch_name", "LLM_AutoPatch")),
            "patch_esl": read("patch_esl", lambda w: w.isChecked(),
                              self.settings.get("patch_esl", False)),
        }

        auto_check = getattr(self, "auto_tools_check", None)
        if auto_check is not None:
            values["auto_tools"] = auto_check.isChecked()

        write_check = getattr(self, "allow_write_check", None)
        if write_check is not None:
            values["allow_write_tools"] = write_check.isChecked()

        safe_check = getattr(self, "safe_mode_check", None)
        if safe_check is not None:
            values["safe_mode"] = safe_check.isChecked()

        enrich_check = getattr(self, "enrich_descriptions_check", None)
        if enrich_check is not None:
            values["enrich_descriptions"] = enrich_check.isChecked()

        max_tokens_spin = self.widgets.get("llm_max_tokens")
        if max_tokens_spin is not None:
            values["llm_max_tokens"] = max_tokens_spin.value()

        for key, value in values.items():
            if key in missing:
                continue
            self._set_setting(key, value)

        self.settings.update(values)

    # ----------------------------- UI --------------------------------------

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        root.addWidget(self.tabs)

        # Вкладка «Патчи» — первая, потому что главная
        self._build_policies_tab()
        self._build_chat_tab()
        self._build_prompt_tab()
        self._build_mcp_tab()
        self._build_connection_tab()
        self._build_advanced_tab()

        # Нижняя панель: статус, прогресс, кнопки
        bottom = QHBoxLayout()

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)

        self.status = QLabel("")
        self.cancel_btn = QPushButton(self.t("cancel"))
        self._reg(self.cancel_btn, "cancel")
        self.cancel_btn.clicked.connect(self.cancel_worker)
        self.cancel_btn.setEnabled(False)

        self.close_btn = QPushButton(self.t("close"))
        self._reg(self.close_btn, "close")
        self.close_btn.clicked.connect(self.close)

        bottom.addWidget(self.status, 1)
        bottom.addWidget(self.progress)
        bottom.addWidget(self.cancel_btn)
        bottom.addWidget(self.close_btn)
        root.addLayout(bottom)
        
    def _flush_policy_log(self) -> None:
        """Перенести накопленные из фоновых потоков логи в виджет."""
        try:
            self.policy_log.flush()
        except Exception:
            pass
        if getattr(self, "_log_collapsed", False):
            self._update_log_summary()

    def _toggle_policy_log(self) -> None:
        """Свернуть/развернуть панель лога."""
        self._log_collapsed = not getattr(self, "_log_collapsed", False)
        widget = self._policy_log_widget
        summary = self._log_summary
        if self._log_collapsed:
            self._update_log_summary()
            widget.hide()
            summary.show()
            self._log_toggle_btn.setText("▶")
        else:
            widget.show()
            summary.hide()
            self._log_toggle_btn.setText("▼")

    def _update_log_summary(self) -> None:
        """Последняя строка лога как свёрнутая сводка."""
        summary = getattr(self, "_log_summary", None)
        if summary is None:
            return
        try:
            lines = [
                ln for ln in self._policy_log_widget.toPlainText().splitlines()
                if ln.strip()
            ]
            last = lines[-1] if lines else ""
        except Exception:
            last = ""
        if len(last) > 160:
            last = last[:157] + "…"
        summary.setText(last)
        
    # ----------------------------- policies --------------------------------

    def _policies_folder(self) -> Path:
        folder = _plugin_directory() / "policies"
        folder.mkdir(parents=True, exist_ok=True)
        return folder
        
    def _probe_cache_path(self) -> Path:
        return _plugin_directory() / "probe_cache.json"

    def _probe_fingerprint(self) -> str:
        """Состав профиля привязан к кэшу: без этого кэш показывает
        конфликты от другого профиля. P1-11: порядок загрузки важен
        (победитель зависит от того, кто ниже), поэтому список НЕ
        сортируется; дополнительно добавляются игра и профиль."""
        import hashlib

        try:
            plugins = list(self.active_plugins())
        except Exception:
            plugins = []
        try:
            game = self._nexus_domain()
        except Exception:
            game = ""
        profile = ""
        try:
            if self.organizer is not None:
                fn = getattr(self.organizer, "currentProfile", None)
                if fn is not None:
                    profile = str(fn() or "")
        except Exception:
            profile = ""
        blob = "\n".join([game, profile] + plugins).encode(
            "utf-8", errors="replace"
        )
        return hashlib.sha1(blob).hexdigest()[:16]

    def _load_probe_cache(self) -> None:
        """Загрузить кэш probe с диска, если есть."""
        path = self._probe_cache_path()
        if not path.exists():
            return

        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:
            log_error(f"probe cache load: {safe_error(exc)}")
            return

        structured = data.get("structured") or {}
        if not isinstance(structured, dict) or not structured:
            return

        stored_fp = (data.get("meta") or {}).get("fingerprint", "")
        # P1-11: нет отпечатка или несовпадение — безусловная устарелость
        self._probe_stale = (not stored_fp) or (
            stored_fp != self._probe_fingerprint()
        )

        self.probe_structured = structured

        # Восстанавливаем Counter из structured
        from collections import Counter
        conflicts: Counter = Counter()
        for sig, plugins in structured.items():
            for pa, others in plugins.items():
                for pb, cnt in others.items():
                    if pa < pb:
                        conflicts[(sig, pa, pb)] = cnt
        self.probe_conflicts = conflicts

        # Обновляем таблицу категорий
        try:
            self._wizard_populate_categories()
        except Exception:
            pass

        # Обновляем статус
        self._update_probe_status()

    def _save_probe_cache(self) -> None:
        """Сохранить probe_structured на диск."""
        structured = getattr(self, "probe_structured", None)
        if structured is None:
            return  # пустой dict — легальный результат: анализ был, конфликтов нет

        from datetime import datetime as _dt

        pairs = sum(
            len(others)
            for plugins in structured.values()
            for others in plugins.values()
        )
        pairs //= 2  # пары считались дважды

        payload = {
            "meta": {
                "timestamp": _dt.now().strftime("%d.%m.%Y %H:%M"),
                "pairs": pairs,
                "fingerprint": self._probe_fingerprint(),
            },
            "structured": structured,
        }

        try:
            self._probe_cache_path().write_text(
                json.dumps(payload, ensure_ascii=False),
                encoding="utf-8",
            )
            log_info(f"probe cache saved: {pairs} pairs")
        except Exception as exc:
            log_error(f"probe cache save: {safe_error(exc)}")

    def _update_probe_status(self) -> None:
        """Обновить метку статуса probe."""
        label = getattr(self, "probe_status_label", None)
        if label is None:
            return

        path = self._probe_cache_path()
        if not path.exists():
            label.setText(self.t("probe_never"))
            label.setStyleSheet(
                "color: %s; padding: 2px 4px;" % THEME["dim"]
            )
            return

        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            meta = data.get("meta") or {}
            ts = meta.get("timestamp", "?")
            pairs = meta.get("pairs", 0)
        except Exception:
            ts = "?"
            pairs = 0

        if getattr(self, "_probe_stale", False):
            label.setText(self.t("probe_stale"))
            label.setStyleSheet(
                "color: %s; padding: 2px 4px;" % THEME["accent"]
            )
            return

        # одна строка вместо трёх: без лишних абзацев
        label.setText(self.t("probe_analyzed", ts=ts, pairs=pairs).replace("\n", " · "))
        label.setStyleSheet(
            "color: %s; padding: 2px 4px;" % THEME["ok"]
        )

    _PROBE_SPIN_FRAMES = ("⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏")

    def _start_probe_spinner(self) -> None:
        """Крутиться на иконке анализа, пока xEdit собирает конфликты."""
        btn = getattr(self, "probe_btn", None)
        if btn is None:
            return
        if not hasattr(self, "_probe_spin_timer"):
            self._probe_spin_timer = QTimer(self)
            self._probe_spin_timer.setInterval(120)
            self._probe_spin_timer.timeout.connect(self._spin_probe_step)
        self._probe_spin_idx = 0
        btn.setEnabled(False)
        self._probe_spin_timer.start()

    def _spin_probe_step(self) -> None:
        btn = getattr(self, "probe_btn", None)
        if btn is None:
            return
        self._probe_spin_idx = (
            (self._probe_spin_idx + 1) % len(self._PROBE_SPIN_FRAMES)
        )
        btn.setText(self._PROBE_SPIN_FRAMES[self._probe_spin_idx])

    def _stop_probe_spinner(self) -> None:
        timer = getattr(self, "_probe_spin_timer", None)
        if timer is not None:
            timer.stop()
        btn = getattr(self, "probe_btn", None)
        if btn is not None:
            btn.setEnabled(True)
            btn.setText(self.t("btn_probe"))

    def _ensure_policy_loader(self) -> None:
        if not hasattr(self, "policy_loader"):
            self.policy_loader = PolicyLoader(self._policies_folder())
            self.policy_loader.load_all()
        if not hasattr(self, "policy_selection"):
            self.policy_selection: set = set()
        if not hasattr(self, "compiled_policy_script"):
            self.compiled_policy_script = ""

    def reload_policies(self) -> None:
        self._ensure_policy_loader()
        self.policy_loader.load_all()
        self._refresh_policies_table()

        if self.policy_loader.errors:
            self.policy_log.append(self.t("log_load_errors"))
            for err in self.policy_loader.errors:
                if isinstance(err, tuple):
                    key, fmt = err
                    self.policy_log.append("  • " + self.t(key, **fmt))
                else:
                    self.policy_log.append(f"  • {err}")

    def open_policies_folder(self) -> None:
        folder = self._policies_folder()
        try:
            if os.name == "nt":
                os.startfile(str(folder))
            elif os.name == "posix":
                subprocess.Popen(["xdg-open", str(folder)])
        except Exception as exc:
            self.operation_error(safe_error(exc))
            
    def open_probe_report(self) -> None:
        """Открыть probe-отчёт в текстовом редакторе ОС."""
        report_path = _plugin_directory() / "mo2_llm_probe.txt"

        if not report_path.exists():
            self.operation_error(self.t("report_missing"))
            return

        try:
            if os.name == "nt":
                os.startfile(str(report_path))
            elif os.name == "posix":
                subprocess.Popen(["xdg-open", str(report_path)])
        except Exception as exc:
            self.operation_error(safe_error(exc))

    def _refresh_policies_table(self) -> None:
        self._ensure_policy_loader()
        table = self.policies_table
        table.setRowCount(0)

        for pid, policy in sorted(self.policy_loader.policies.items()):
            row = table.rowCount()
            table.insertRow(row)

            check = QTableWidgetItem()
            check.setFlags(
                Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled
                if QT6 else
                Qt.ItemIsUserCheckable | Qt.ItemIsEnabled
            )
            check.setCheckState(
                Qt.CheckState.Checked if pid in self.policy_selection
                else Qt.CheckState.Unchecked
                if QT6 else
                Qt.Checked if pid in self.policy_selection
                else Qt.Unchecked
            )
            check.setData(Qt.ItemDataRole.UserRole if QT6 else Qt.UserRole, pid)
            table.setItem(row, 0, check)

            table.setItem(row, 1, QTableWidgetItem(policy.name))
            table.setItem(row, 2, QTableWidgetItem(policy.version))
            table.setItem(row, 3, QTableWidgetItem(policy.author))
            table.setItem(row, 4, QTableWidgetItem(str(len(policy.rules))))

        self.policies_count_label.setText(
            self.t("policies_count", n=len(self.policy_loader.policies))
        )

        # раньше disconnect() снимал ВСЕ связи itemChanged, включая
        # восстановленные другими местами
        try:
            table.itemChanged.disconnect(self._on_policy_check_changed)
        except Exception:
            pass
        table.itemChanged.connect(self._on_policy_check_changed)

    def _on_policy_check_changed(self, item) -> None:
        if item.column() != 0:
            return
        pid = item.data(Qt.ItemDataRole.UserRole if QT6 else Qt.UserRole)
        if not pid:
            return
        checked = (
            Qt.CheckState.Checked if QT6 else Qt.Checked
        )
        partial = (
            Qt.CheckState.PartiallyChecked if QT6 else Qt.PartiallyChecked
        )
        if item.checkState() == checked:
            self.policy_selection.add(pid)
        elif item.checkState() == partial:
            # частичная отметка не должна молча становиться «выбрано»
            item.setCheckState(checked)
            self.policy_selection.add(pid)
        else:
            self.policy_selection.discard(pid)

    def _selected_policy_id(self) -> Optional[str]:
        rows = self.policies_table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.policies_table.item(rows[0].row(), 0)
        if not item:
            return None
        return item.data(Qt.ItemDataRole.UserRole if QT6 else Qt.UserRole)

    def on_policy_selected(self) -> None:
        pid = self._selected_policy_id()
        if not pid:
            self.policy_name_label.setText("-")
            self.policy_desc_label.setText("-")
            self.policy_path_label.setText("-")
            self.policy_rules_view.clear()
            return

        policy = self.policy_loader.policies.get(pid)
        if not policy:
            return

        self.policy_name_label.setText(policy.name)
        self.policy_desc_label.setText(policy.description or self.t("no_desc"))
        self.policy_path_label.setText(policy.source_path)

        lines = []
        for rule in policy.rules:
            lines.append(
                f"[{rule.priority:>3}] {rule.signature:<5} {rule.operation:<14} "
                f"{rule.id}"
            )
            if rule.match:
                lines.append(
                    "         match: "
                    + json.dumps(rule.match, ensure_ascii=False)
                )
        self.policy_rules_view.setPlainText("\n".join(lines))

    def _patch_generation_params(self) -> tuple:
        """Единый helper параметров генерации: (patch_file, make_esl).

        P2-3: preview_policy и generate_policy_patch должны использовать
        одни и те же параметры — раньше preview компилировал с дефолтным
        именем и без ESL-флага, показывая пользователю не тот результат.
        """
        return safe_patch_file_name(
            self.patch_name.text().strip() or "LLM_PolicyPatch",
            make_esl=self.patch_esl.isChecked(),
        ), self.patch_esl.isChecked()

    def preview_policy(self) -> None:
        """Показать, что будет скомпилировано, без записи.

        Компилируем ровно тот набор, который возьмет generate_policy_patch:
        отмеченные чекбоксом политики; если ничего не отмечено — выделенную
        строку таблицы.
        """
        self._ensure_policy_loader()

        ids = list(self.policy_selection)
        if not ids:
            pid = self._selected_policy_id()
            if not pid:
                self.operation_error(self.t("err_select_policy"))
                return
            ids = [pid]

        policies = [
            self.policy_loader.policies[pid]
            for pid in ids
            if pid in self.policy_loader.policies
        ]
        if not policies:
            self.operation_error(self.t("err_no_policy"))
            return

        # P2-3: те же параметры, что и у generate_policy_patch
        patch_file, make_esl = self._patch_generation_params()
        try:
            script = PolicyCompiler.compile(policies, patch_name=patch_file,
                                            make_esl=make_esl)
        except Exception as exc:
            self.operation_error(self.t("operation_failed", err=safe_error(exc)))
            return

        self.policy_log.append(self.t("log_preview_header"))
        self.policy_log.append(self.t("log_preview_count", n=len(policies)))
        self.policy_log.append(
            self.t("log_preview_target", name=patch_file,
                   esl="ESL" if make_esl else "ESP")
        )
        self.policy_log.append(script)

    def generate_policy_patch(self) -> None:
        self._ensure_policy_loader()

        if not self.policy_selection:
            self.operation_error(self.t("err_no_policy"))
            return

        ordered, missing, cycles = self.policy_loader.resolve_dependencies(
            list(self.policy_selection)
        )
        # P1-4: missing И циклы блокируют генерацию. Раньше missing вообще
        # игнорировался (_missing), а цикл лишь логировался — и скрипт
        # собирался с неполным/неопределённым набором политик.
        if cycles or missing:
            self.policy_log.append(self.t("log_deps_issues"))
            for p in cycles:
                self.policy_log.append(f"  • {p}")
            for pid in sorted(set(missing)):
                self.policy_log.append(f"  • {pid}")
        if cycles:
            self.operation_error(self.t("err_deps_cycle"))
            return
        if missing:
            self.operation_error(self.t("err_deps_missing"))
            return

        policies = [
            self.policy_loader.policies[pid]
            for pid in ordered
            if pid in self.policy_loader.policies
        ]

        # P2-3/P1-13: общий helper + ESL-флаг передаётся в compile
        patch_file, make_esl = self._patch_generation_params()

        try:
            script = PolicyCompiler.compile(policies, patch_name=patch_file,
                                            make_esl=make_esl)
        except Exception as exc:
            self.operation_error(self.t("operation_failed", err=safe_error(exc)))
            return

        out_dir = self._policies_folder() / "generated"
        out_path = out_dir / f"{patch_file}.pas"
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path.write_text(script, encoding="utf-8")
        except OSError as exc:
            self.operation_error(self.t("script_failed", err=safe_error(exc)))
            return

        self.compiled_policy_script = str(out_path)
        self._patch_target_name = patch_file
        self.policy_log.append(self.t("log_generation"))
        self.policy_log.append(self.t("log_policy_generated", path=out_path))
        self.policy_log.append(
            self.t("log_policies_active", n=len(policies), m=len(ordered))
        )
        self.policy_log.append(
            self.t("log_rules_total", n=sum(len(p.rules) for p in policies))
        )

        self._save_settings()

    def _set_patch_buttons(self, enabled: bool) -> None:
        for attr in ("btn_generate", "btn_run", "btn_apply"):
            button = getattr(self, attr, None)
            if button is not None:
                try:
                    button.setEnabled(enabled)
                except Exception:
                    pass

    def _patch_manifest(self) -> "PatchManifest":
        """P1-10: ленивый манифест файлов, созданных этим плагином."""
        m = getattr(self, "_patch_manifest_obj", None)
        if m is None:
            try:
                base = _plugin_directory()
            except Exception:
                base = Path(".")
            m = PatchManifest(base / "patch_manifest.json")
            self._patch_manifest_obj = m
        return m

    def run_policy_patch(self) -> None:
        self.policy_log.append(self.t("log_patch_header"))

        xedit = self.xedit.text().strip()
        script = getattr(self, "compiled_policy_script", "")

        if not xedit or not Path(xedit).exists():
            self.operation_error(self.t("err_xedit_path"))
            return

        if not script or not Path(script).exists():
            self.operation_error(self.t("err_generate_first"))
            return

        # имя результата то же, что в compiled-скрипте
        patch_file = getattr(self, "_patch_target_name", "") or safe_patch_file_name(
            self.patch_name.text().strip() or "LLM_PolicyPatch",
            make_esl=self.patch_esl.isChecked(),
        )
        self._patch_target_name = patch_file

        overwrite_dir = self._mo2_overwrite_dir()
        game_data = self._game_data_dir()

        # P1-10: до запуска ничего не удаляем наугад. Старый target,
        # записанный в наш манифест (создан этим плагином ранее),
        # резервируется в <имя>.mo2bak; чужой файл не трогаем вообще —
        # xEdit перезапишет его при успехе, а при неудаче он останется
        # на месте (раньше удалялся безусловно).
        manifest = self._patch_manifest()
        target = overwrite_dir / patch_file
        stale_cands = [target]
        if game_data is not None:
            stale_cands.append(game_data / patch_file)
        self._stale_patch_backups = []
        for old in stale_cands:
            if not old.exists():
                continue
            if manifest.is_ours(old):
                bak = old.with_name(old.name + ".mo2bak")
                try:
                    if bak.exists():
                        bak.unlink()
                    old.replace(bak)
                    self._stale_patch_backups.append(bak)
                    self.policy_log.append(
                        f"old patch backed up (manifest match): {bak}")
                except Exception as exc:
                    log_error(f"stale patch backup failed: "
                              f"{safe_error(exc)}")
            else:
                self.policy_log.append(
                    f"NOTE: pre-existing file not created by this plugin, "
                    f"leaving untouched: {old}")

        args = [
            f"-script:{script}",
            "-autoexit",
            "-IKnowWhatImDoing",
            # P0-2: -AllowMasterFilesEdit убран — скрипт работает только над
            # копией в gPatch и не должен менять исходные плагины/мастеры
            "-autoMerge",
            "-nobuildrefs",
            "-quiet",
        ]

        self.policy_log.append(f"xEdit: {xedit}")
        self.policy_log.append(self.t("log_patch_script", path=script))
        self.policy_log.append(self.t("log_wait_target", path=target))
        if game_data is not None:
            self.policy_log.append(f"xEdit may also write the patch to: {game_data}")
        self.policy_log.append(self.t("log_launching"))

        try:
            process = self.organizer.startApplication(xedit, args)
        except Exception as exc:
            self.policy_log.append(
                self.t("log_launch_error", err=safe_error(exc))
            )
            return

        if process is None:
            self.policy_log.append(self.t("log_process_none"))
            return

        self._patch_process = process
        self._set_patch_buttons(False)
        self.policy_log.append(self.t("log_waiting_esp"))
        self._start_file_wait("patch", target, 300, self._on_patch_ready, process)

    def _mo2_instance_base(self) -> Path:
        """Корень инстанса MO2 (где лежат mods/profiles/overwrite).

        MO2 2.5.x может держать данные инстанса отдельно от exe: ключ
        base_directory в %LOCALAPPDATA%/ModOrganizer/<game>/ModOrganizer.ini.
        Читаем тот же ключ, что и MO2; запасной вариант — каталог плагина
        и его подкаталог LOADMODS, где profiles и overwrite лежат вместе.
        """
        names: list = []
        try:
            mg = self.organizer.managedGame()
            fn = getattr(mg, "gameName", None)
            if fn is not None:
                names.append(str(fn()).strip())
        except Exception:
            pass
        root = Path(os.environ.get("LOCALAPPDATA", "")) / "ModOrganizer"
        try:
            inis = sorted(root.glob("*/ModOrganizer.ini"))
        except Exception:
            inis = []
        cands: list = []
        for ini in inis:
            try:
                text = ini.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            m = re.search(r"base_directory=(.+)", text)
            if not m:
                continue
            val = m.group(1).strip()
            if val.startswith("@ByteArray(") and val.endswith(")"):
                val = val[len("@ByteArray("):-1]
            val = val.replace("\\\\", "\\").strip()
            if not val:
                continue
            cand = Path(val)
            if not cand.is_dir():
                continue
            cands.append((0 if ini.parent.name in names else 1, cand))
        if cands:
            cands.sort(key=lambda item: item[0])
            return cands[0][1]
        try:
            base = _plugin_directory().parent
        except Exception:
            base = Path(".")
        for cand in (base, base / "LOADMODS"):
            if (cand / "profiles").is_dir() and (cand / "overwrite").is_dir():
                return cand
        return base

    def _mo2_overwrite_dir(self) -> Path:
        """Каталог Overwrite инстанса MO2 (base_directory, иначе эвристика)."""
        return self._mo2_instance_base() / "overwrite"

    def _game_data_dir(self) -> Optional[Path]:
        """Data игры из MO2-ini (gamePath): xEdit вне VFS пишет патч туда."""
        names: list = []
        try:
            mg = self.organizer.managedGame()
            fn = getattr(mg, "gameName", None)
            if fn is not None:
                names.append(str(fn()).strip())
        except Exception:
            pass
        root = Path(os.environ.get("LOCALAPPDATA", "")) / "ModOrganizer"
        try:
            inis = sorted(root.glob("*/ModOrganizer.ini"))
        except Exception:
            inis = []
        candidates: list = []
        for ini in inis:
            try:
                text = ini.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            m = re.search(r"gamePath=@ByteArray\(([^)]*)\)", text)
            if not m:
                continue
            val = m.group(1).replace("\\\\", "\\").strip()
            if not val:
                continue
            data = Path(val) / "Data"
            if not data.is_dir():
                continue
            candidates.append((0 if ini.parent.name in names else 1, data))
        if not candidates:
            return None
        candidates.sort(key=lambda item: item[0])
        return candidates[0][1]

    def _harvest_patch_file(self, name: str, overwrite_dir: Path,
                            since=None) -> Optional[Path]:
        """Если xEdit записал патч мимо Overwrite (в Data игры) — перенести.

        P1-10: с параметром since переносится только файл, созданный в
        текущем запуске xEdit (mtime >= since - 5 секунд); чужой/старый
        файл с таким именем в Data остаётся на месте.
        """
        exact = overwrite_dir / name
        if exact.is_file():
            return exact
        game_data = self._game_data_dir()
        if game_data is None:
            return None
        cand = game_data / name
        if not cand.is_file():
            return None
        if since is not None:
            try:
                if cand.stat().st_mtime < since - 5:
                    self.policy_log.append(
                        f"NOTE: {cand} is older than this xEdit run — "
                        f"not moving it")
                    return None
            except Exception:
                pass
        try:
            import shutil
            shutil.move(str(cand), str(exact))
            try:
                self._patch_manifest().record(exact)
            except Exception as exc:
                log_error(f"harvest manifest record failed: "
                          f"{safe_error(exc)}")
            self.policy_log.append(
                f"xEdit wrote the patch to {game_data} — moved to {overwrite_dir}"
            )
            return exact
        except Exception as exc:
            log_error(f"patch harvest failed: {safe_error(exc)}")
            return None

    def _harvest_after_stop(self, state) -> bool:
        """Собрать патч после остановки ожидания; True — файл найден."""
        found = self._harvest_patch_file(state["target"].name,
                                         state["target"].parent,
                                         since=state.get("started_at"))
        if found is None:
            return False
        state["on_ready"](found)
        return True

    def _on_patch_ready(self, target: Path) -> None:
        self._set_patch_buttons(True)
        # P1-10: новый патч записан в манифест — только такие файлы
        # плагин имеет право удалять/перемещать
        try:
            self._patch_manifest().record(target)
        except Exception as exc:
            log_error(f"patch manifest record failed: {safe_error(exc)}")
        self.policy_log.append(self.t("patch_done", name=target.name))
        self.policy_log.append(self.t("log_apply_hint"))
        
    def apply_patch_to_mo2(self) -> None:
        """Перенести .esp из Overwrite в отдельный мод MO2 и активировать."""
        patch_name = self.patch_name.text().strip() or "LLM_PolicyPatch"
        expected = getattr(self, "_patch_target_name", "") or safe_patch_file_name(
            patch_name, make_esl=self.patch_esl.isChecked()
        )

        try:
            mods_dir = self._mo2_instance_base() / "mods"
        except Exception as exc:
            self.operation_error(
                self.t("log_mo2_paths_error", err=safe_error(exc))
            )
            return
        overwrite_dir = self._mo2_overwrite_dir()
        # патч мог записаться в Data игры (xEdit вне VFS) — переносим заранее
        self._harvest_patch_file(expected, overwrite_dir)

        # --- Диагностика: покажем, что лежит в Overwrite ---
        self.policy_log.append(self.t("log_overwrite", path=overwrite_dir))
        if not overwrite_dir.exists():
            self.operation_error(self.t("log_overwrite_missing", path=overwrite_dir))
            return

        # один обход каталога: раньше iterdir() вызывался дважды
        try:
            entries = [f for f in overwrite_dir.iterdir() if f.is_file()]
        except Exception as exc:
            self.operation_error(
                self.t("log_overwrite_read_error", err=safe_error(exc))
            )
            return

        self.policy_log.append(self.t("log_overwrite_files", n=len(entries)))
        for name in [f.name for f in entries[:30]]:
            self.policy_log.append(f"  {name}")

        # --- Ищем наш файл: только точное имя (P1-10) ---
        # Fallback по маске убран: подстрока patch_name могла схватить
        # старый/чужой файл, который затем удалялся из Overwrite.
        exact = overwrite_dir / expected
        if not exact.is_file():
            self.operation_error(self.t("apply_not_found", name=expected))
            return

        esp_src = exact
        esp_name = expected
        self.policy_log.append(self.t("log_found_file", name=esp_name))

        try:
            size = esp_src.stat().st_size
        except Exception:
            size = 0

        if size < 1000:
            self.operation_error(
                self.t("file_too_small", name=esp_name, size=size)
            )
            return

        # --- Копируем в мод ---
        # P1-10: имя папки — из safe_mod_folder_name (сырой ввод поля не
        # склеивается с путём), плюс проверка, что итоговый путь остался
        # внутри mods (F10: patch_name=r"..\..\..\escaped" раньше
        # создавал папку вне mods_dir).
        mod_name = "LLM Patches (" + safe_mod_folder_name(patch_name) + ")"
        try:
            mods_root = mods_dir.resolve()
            mod_dir = (mods_dir / mod_name).resolve()
            if not mod_dir.is_relative_to(mods_root):
                raise ValueError(f"mod folder escaped mods dir: {mod_dir}")
        except Exception as exc:
            self.operation_error(
                self.t("log_mod_dir_error", err=safe_error(exc))
            )
            return

        try:
            mod_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            self.operation_error(
                self.t("log_mod_dir_error", err=safe_error(exc))
            )
            return

        esp_dst = mod_dir / esp_name
        # P1-10: предыдущая версия плагина сохраняется как резервная
        # копия (.mo2bak), а не удаляется молча
        if esp_dst.exists():
            try:
                bak = esp_dst.with_name(esp_dst.name + ".mo2bak")
                if bak.exists():
                    bak.unlink()
                esp_dst.replace(bak)
            except Exception as exc:
                log_error(f"old plugin backup failed: {safe_error(exc)}")

        # P1-10: атомарная запись — сначала временный файл в целевой
        # папке, затем os.replace;.partial-плагин не остаётся
        tmp_dst = mod_dir / (esp_name + ".tmp")
        try:
            import shutil
            shutil.copy2(str(esp_src), str(tmp_dst))
            os.replace(str(tmp_dst), str(esp_dst))
        except Exception as exc:
            try:
                tmp_dst.unlink()
            except Exception as cleanup_exc:
                log_error(f"tmp patch cleanup failed: "
                          f"{safe_error(cleanup_exc)}")
            self.operation_error(
                self.t("log_copy_failed", name=esp_name, err=safe_error(exc))
            )
            return

        try:
            self._patch_manifest().record(esp_dst)
        except Exception as exc:
            log_error(f"patch manifest record failed: {safe_error(exc)}")

        self.policy_log.append(self.t("log_mod_created", path=mod_dir))

        # --- Удаляем из Overwrite (только файл из нашего манифеста) ---
        # P1-10: раньше удалялся любой найденный кандидат; теперь — только
        # подтверждённый нами файл, иначе он остаётся в Overwrite.
        if self._patch_manifest().is_ours(esp_src):
            try:
                esp_src.unlink()
                self.policy_log.append(
                    self.t("log_removed_from_overwrite", name=esp_name)
                )
            except Exception:
                self.policy_log.append(
                    self.t("log_delete_failed", name=esp_name)
                )
        else:
            self.policy_log.append(
                f"NOTE: {esp_src} is not in the patch manifest — "
                f"leaving it in Overwrite")

        # --- Обновляем списки MO2 ---
        try:
            self.organizer.refreshModList()
        except Exception as exc:
            log_error(f"refreshModList failed: {safe_error(exc)}")

        try:
            pl = self.organizer.pluginList()
            if hasattr(pl, "refresh"):
                pl.refresh()
        except Exception as exc:
            log_error(f"pluginList().refresh failed: {safe_error(exc)}")

        # --- Активируем мод ---
        try:
            self.organizer.modList().setActive(mod_name, True)
            self.policy_log.append(self.t("log_mod_activated", name=mod_name))
        except Exception as exc:
            self.policy_log.append(
                self.t("log_activate_failed", err=safe_error(exc))
            )

        # --- Плагин включаем с retry (MO2 обновляет список с задержкой) ---
        self._enable_plugin_retry(esp_name, attempt=1)

        self.policy_log.append("")
        self.policy_log.append(self.t("log_done_check_panel"))
        
    def _enable_plugin_retry(self, esp_name: str, attempt: int = 1) -> None:
        """Включить плагин с повторами — MO2 обновляет список с задержкой."""
        if attempt > 5:
            self.policy_log.append(
                self.t("plugin_manual_hint", name=esp_name)
            )
            return

        try:
            # Обновляем список плагинов перед попыткой
            try:
                pl = self.organizer.pluginList()
                if hasattr(pl, "refresh"):
                    pl.refresh()
            except Exception as exc:
                log_error(f"pluginList().refresh failed (retry {attempt}): "
                          f"{safe_error(exc)}")

            # PluginState.active (enum-член); STATE_ACTIVE в API нет (probe4).
            state_active = _plugin_state_member(True)
            try:
                self.organizer.pluginList().setState(esp_name, state_active)
            except TypeError:
                self.organizer.pluginList().setState(esp_name, int(state_active))
            self.policy_log.append(self.t("log_plugin_enabled", name=esp_name))
            return
        except Exception as exc:
            if attempt == 1:
                self.policy_log.append(self.t("log_plugin_wait"))

        # Через 600мс пробуем снова. Таймер принадлежит диалогу: если окно
        # закрыто, таймер умирает вместе с ним и callback не трогает
        # удалённые объекты.
        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(
            lambda: self._enable_plugin_retry(esp_name, attempt + 1)
        )
        timer.start(600)        

    def t(self, key: str, **fmt) -> str:
        return t(key, self._lang, **fmt)

    # ------------------- подтверждение записей (P0-1) ----------------------

    CONFIRM_TIMEOUT_S = 300

    def audit_write(self, tool: str, args: Any, result: str) -> None:
        """Запись в журнал аудита muтирующих вызовов (P0-1).

        Память + GUI-лог + лог плагина. Вызывается из любого потока;
        policy_log (ThreadSafeLog) буферизует для GUI-потока.
        """
        entry = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "tool": str(tool),
            "args": _safe_json_dump(args)[:500],
            "result": str(result),
        }
        self._audit_entries.append(entry)
        try:
            line = self.t(
                "audit_write",
                tool=entry["tool"], args=entry["args"],
                result=entry["result"],
            )
        except Exception:
            line = f"{entry['tool']}({entry['args']}) — {entry['result']}"
        try:
            self.policy_log.append(line)
        except Exception:
            pass
        try:
            log_info(line)
        except Exception:
            pass

    def confirm_mutating_tool(self, name: str, args: dict) -> bool:
        """Двухшаговое подтверждение muтирующего инструмента (P0-1).

        Вызывается из EmbeddedMCPTools.call() — возможно, из фонового
        потока (агентный цикл / HTTP-мост). Диалог показывается только
        в GUI-потоке: запрос уходит сигналом confirm_requested (в Qt —
        queued-соединение), этот поток ждёт результата через Event.
        Таймаут / ошибка / отказ — False (fail-closed).
        """
        request = {
            "name": str(name),
            "args": args if isinstance(args, dict) else {},
            "done": threading.Event(),
            "result": False,
        }
        try:
            self.confirm_requested.emit(request)
        except Exception as exc:
            log_error(f"confirm signal emit failed: {safe_error(exc)}")
            self.audit_write(name, request["args"], "emit_error")
            return False
        if not request["done"].wait(self.CONFIRM_TIMEOUT_S):
            self.audit_write(name, request["args"], "timeout")
            return False
        confirmed = bool(request["result"])
        self.audit_write(
            name, request["args"], "confirmed" if confirmed else "declined"
        )
        return confirmed

    def _run_dispatch_job(self, job: "_DispatchJob") -> None:
        """P1-8: слот диспетчера — исполняет замаршалированный вызов
        в GUI-потоке (queued connection от рабочего/HTTP-потока)."""
        job.run()

    def _on_confirm_requested(self, request: dict) -> None:
        """Слот GUI-потока: показать диалог подтверждения (P0-1)."""
        confirmed = False
        try:
            name = request.get("name", "?")
            args = request.get("args", {})
            body = self.t(
                "confirm_write_body",
                tool=name, args=_safe_json_dump(args)[:500],
            )
            try:
                yes = QMessageBox.StandardButton.Yes
                no = QMessageBox.StandardButton.No
            except AttributeError:
                yes, no = 1, 0
            resp = QMessageBox.question(
                self,
                self.t("confirm_write_title"),
                body,
                yes | no,
                no,  # кнопка по умолчанию — «Нет» (fail-closed)
            )
            confirmed = resp == yes
        except Exception as exc:
            log_error(f"confirm dialog: {safe_error(exc)}")
            confirmed = False
        request["result"] = confirmed
        request["done"].set()

    def _lbl(self, key: str, **fmt) -> QLabel:
        w = QLabel(self.t(key, **fmt))
        return self._reg(w, key, **fmt)

    def _btn(self, key: str, tip: Optional[str] = None, **fmt) -> QPushButton:
        w = QPushButton(self.t(key, **fmt))
        if tip:
            w.setToolTip(self.t(tip))
            self._reg(w, tip, "tooltip")
        return self._reg(w, key, **fmt)

    def _check(self, key: str, checked: bool,
               tip: Optional[str] = None) -> QCheckBox:
        w = QCheckBox(self.t(key))
        w.setChecked(checked)
        if tip:
            w.setToolTip(self.t(tip))
            self._reg(w, tip, "tooltip")
        return self._reg(w, key)

    def _reg(self, widget, key: str, mode: str = "text", **fmt):
        """Зарегистрировать виджет для перерисовки при смене языка."""
        self._texts.append((widget, key, mode, fmt))
        return widget

    def _reg_tab(self, index: int, key: str) -> None:
        self._tab_titles.append((index, key))

    def _reg_headers(self, widget, keys: list) -> None:
        self._headers.append((widget, keys))

    def _reg_combo_item(self, combo, index: int, key: str) -> None:
        self._combo_items.append((combo, index, key))

    def retranslate_ui(self) -> None:
        """Смена языка без пересоздания диалога."""
        try:
            self.setWindowTitle(self.t("plugin_display_name"))
        except Exception:
            pass
        for widget, key, mode, fmt in self._texts:
            try:
                text = self.t(key, **fmt)
                if mode == "text":
                    widget.setText(text)
                elif mode == "tooltip":
                    widget.setToolTip(text)
                elif mode == "placeholder":
                    widget.setPlaceholderText(text)
                elif mode == "title":
                    # QGroupBox: заголовок — setTitle, не setText
                    widget.setTitle(text)
            except Exception:
                pass
        for index, key in self._tab_titles:
            try:
                # QTabWidget.setTabText (setTabTitle в Qt нет)
                self.tabs.setTabText(index, self.t(key))
            except Exception:
                pass
        for widget, keys in self._headers:
            try:
                labels = [self.t(k) for k in keys]
                if hasattr(widget, "setHorizontalHeaderLabels"):
                    widget.setHorizontalHeaderLabels(labels)
                else:
                    widget.setHeaderLabels(labels)
            except Exception:
                pass
        for combo, index, key in self._combo_items:
            try:
                combo.setItemText(index, self.t(key))
            except Exception:
                pass
        self.retranslate_dynamic()

    def retranslate_dynamic(self) -> None:
        """Перерисовать статусы/лог-маркеры на новом языке."""
        try:
            self._render_nexus_status()
        except Exception:
            pass
        try:
            self._update_probe_status()
        except Exception:
            pass
        try:
            self._render_worker_status()
        except Exception:
            pass
        # статус MCP в таблице и дерево категорий — тоже на новом языке
        try:
            self.refresh_mcp()
        except Exception:
            pass
        try:
            if getattr(self, "wizard_tree", None) is not None:
                self._wizard_populate_categories()
        except Exception:
            pass

    def _render_nexus_status(self) -> None:
        label = getattr(self, "nexus_status_label", None)
        if label is None:
            return
        kind, key, fmt = self._nexus_status
        label.setText(self.t(key, **fmt))
        colors = {
            "ok": "background: #16241a; color: #79c267;",
            "error": "background: #2a1718; color: #e0605f;",
            "info": "background: #1b2027; color: #8b95a5;",
        }
        label.setStyleSheet(
            colors.get(kind, colors["info"]) + " padding: 6px; border-radius: 4px;"
        )

    def _render_worker_status(self) -> None:
        label = getattr(self, "status", None)
        if label is None:
            return
        if self._worker_state == "running":
            label.setText(self.t("worker_running"))
        elif self._worker_state == "done":
            label.setText(self.t("worker_done"))
        elif self._worker_state == "cancelled":
            label.setText(self.t("worker_cancelled"))
        else:
            label.setText("")

    def _on_language_changed(self, _index: int = 0) -> None:
        combo = getattr(self, "language_combo", None)
        if combo is None:
            return
        lang = resolve_language(combo.currentData())
        self._lang = lang
        self.settings["language"] = lang
        self._set_setting("language", lang)
        self.retranslate_ui()
        try:
            self.policy_log.append(
                t("log_language_switch", lang,
                  lang_name=t("lang_name_ru" if lang == "ru" else "lang_name_en", lang))
            )
        except Exception:
            pass

    def _build_chat_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        self.chat_output = QTextEdit()
        self.chat_output.setObjectName("log")
        self.chat_output.setReadOnly(True)
        # Live-отчёт №10: длинная строка JSON обрезалась краем поля
        # (переноса не было) — ответ выглядел «кривым» комком. Перенос
        # длинных строк по ширине виджета.
        try:
            self.chat_output.setLineWrapMode(QTextEdit.WidgetWidth)
        except AttributeError:  # PyQt6: scoped enum
            self.chat_output.setLineWrapMode(
                QTextEdit.LineWrapMode.WidgetWidth
            )

        self.chat_input = QTextEdit()
        self.chat_input.setPlaceholderText(self.t("chat_placeholder"))
        self._reg(self.chat_input, "chat_placeholder", "placeholder")
        self.chat_input.setMaximumHeight(130)

        buttons = QHBoxLayout()
        self.send_btn = self._btn("send")
        self.scan_btn = self._btn("scan")

        self.send_btn.clicked.connect(self.send_message)
        self.scan_btn.clicked.connect(self.scan_mods)

        buttons.addWidget(self.send_btn)
        buttons.addWidget(self.scan_btn)

        self.auto_tools_check = self._check(
            "auto_tools",
            self._as_bool(self.settings.get("auto_tools", True), True),
            "tip_auto_tools",
        )
        buttons.addWidget(self.auto_tools_check)

        # P0-1: галочка «Разрешить изменения профиля» — открывает LLM
        # muтирующие инструменты; каждый вызов всё равно подтверждается
        self.allow_write_check = self._check(
            "allow_write_tools",
            self._as_bool(self.settings.get("allow_write_tools", False), False),
            "tip_allow_write_tools",
        )
        buttons.addWidget(self.allow_write_check)

        # Идея 5: безопасный режим — LLM не может изменять профиль вообще
        self.safe_mode_check = self._check(
            "safe_mode",
            self._as_bool(self.settings.get("safe_mode", False), False),
            "tip_safe_mode",
        )
        buttons.addWidget(self.safe_mode_check)
        buttons.addStretch()

        quick = QHBoxLayout()
        btn_mods = self._btn("plugins")
        btn_mods.clicked.connect(lambda: self.quick_tool("list_mods", {}))

        btn_plugins = self._btn("load_selected")
        btn_plugins.clicked.connect(lambda: self.quick_tool("list_plugins", {}))

        btn_conflicts = self._btn("quick_probe", "tip_quick_probe")
        # Live-отчёт №11: раньше кнопка печатала сырую JSON-обёртку в чат;
        # теперь собирает конфликты, строит промпт со списком и отдаёт его
        # модели — в чат приходит вывод модели, а не дамп
        btn_conflicts.clicked.connect(self.analyze_conflicts)

        btn_tools = self._btn("tools")
        btn_tools.clicked.connect(
            lambda: self.start_worker(
                lambda: self.plugin.mcp.tools_list(EMBEDDED_SERVER_NAME),
                self.show_json,
            )
        )

        for b in (btn_mods, btn_plugins, btn_conflicts, btn_tools):
            quick.addWidget(b)
        quick.addStretch()

        layout.addWidget(self.chat_output)
        layout.addWidget(self.chat_input)
        layout.addLayout(buttons)
        layout.addLayout(quick)

        self._reg_tab(self.tabs.addTab(tab, self.t("chat")), "chat")
        self.widgets["chat_tab"] = tab

    def _build_prompt_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        self.prompt_edit = QTextEdit()
        self.prompt_edit.setObjectName("prompt")
        self.prompt_edit.setPlainText(self.settings["system_prompt"])
        self.widgets["prompt"] = self.prompt_edit

        buttons = QHBoxLayout()
        save = self._btn("save")
        reset = self._btn("reset", "prompt_reset_hint")

        save.clicked.connect(self.save_prompt)
        reset.clicked.connect(
            lambda: self.prompt_edit.setPlainText(DEFAULT_SYSTEM_PROMPT)
        )

        buttons.addWidget(save)
        buttons.addWidget(reset)
        buttons.addStretch()

        layout.addWidget(self.prompt_edit)
        layout.addLayout(buttons)

        self._reg_tab(self.tabs.addTab(tab, self.t("prompt")), "prompt")

    def _build_connection_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        form = QFormLayout()

        # названия языков не переводим: они обозначают сами языки
        self.language_combo = QComboBox()
        self.language_combo.addItem("Русский", "ru")
        self.language_combo.addItem("English", "en")
        self.language_combo.addItem("Auto (системная локаль)", "auto")

        current_lang = self.settings.get("language", "ru")
        index = self.language_combo.findData(current_lang)
        self.language_combo.setCurrentIndex(index if index >= 0 else 0)

        self.widgets["language"] = self.language_combo
        form.addRow(self._lbl("language"), self.language_combo)
        # раньше комбо языка ни к чему не был подключен -> смена языка
        # не применялась до перезапуска MO2
        self.language_combo.currentIndexChanged.connect(
            self._on_language_changed
        )

        self.provider = QComboBox()
        self.provider.addItems(["ollama", "lmstudio", "openai"])
        provider_value = str(self.settings.get("llm_provider", "ollama"))
        idx = self.provider.findText(provider_value)
        if idx >= 0:
            self.provider.setCurrentIndex(idx)
        else:
            # сохранённый провайдер вне списка: не молча сбрасываем в ollama
            self.provider.addItem(provider_value)
            self.provider.setCurrentIndex(self.provider.findText(provider_value))

        self.llm_url = QLineEdit(str(self.settings["llm_url"]))
        self.llm_model = QLineEdit(str(self.settings["llm_model"]))
        self.llm_key = QLineEdit(str(self.settings["llm_api_key"]))
        self.llm_key.setEchoMode(
            QLineEdit.EchoMode.Password if QT6 else QLineEdit.Password
        )

        self.llm_timeout = QSpinBox()
        self.llm_timeout.setRange(1, 3600)
        self.llm_timeout.setValue(
            self._as_int(self.settings.get("llm_timeout"), 120)
        )

        self.llm_max_tokens = QSpinBox()
        self.llm_max_tokens.setRange(256, 32768)
        self.llm_max_tokens.setValue(
            self._as_int(self.settings.get("llm_max_tokens"), 4096)
        )

        self.widgets.update({
            "provider": self.provider,
            "llm_url": self.llm_url,
            "llm_model": self.llm_model,
            "llm_key": self.llm_key,
            "llm_timeout": self.llm_timeout,
            "llm_max_tokens": self.llm_max_tokens,
        })

        form.addRow(self._lbl("provider"), self.provider)
        form.addRow(self._lbl("url"), self.llm_url)
        form.addRow(self._lbl("model"), self.llm_model)
        form.addRow(self._lbl("api_key"), self.llm_key)
        form.addRow(self._lbl("timeout"), self.llm_timeout)
        form.addRow(self._lbl("max_tokens"), self.llm_max_tokens)

        llm_buttons = QHBoxLayout()
        test_llm = self._btn("test")
        save_llm = self._btn("save")

        test_llm.clicked.connect(self.test_llm)
        save_llm.clicked.connect(self._save_settings)

        llm_buttons.addWidget(test_llm)
        llm_buttons.addWidget(save_llm)

        # Идея 16: мастер первичной настройки — доступен и повторно
        wizard_btn = self._btn("wizard_open", tip="tip_wizard_open")
        wizard_btn.clicked.connect(self.open_setup_wizard)
        llm_buttons.addWidget(wizard_btn)

        llm_buttons.addStretch()

        layout.addLayout(form)
        layout.addLayout(llm_buttons)

        nexus_label = QLabel(f"<b>{self.t('nexus')}</b>")
        self._reg(nexus_label, "nexus")
        layout.addWidget(nexus_label)

        nexus_form = QFormLayout()
        self.nexus_key = QLineEdit(str(self.settings["nexus_key"]))
        self.nexus_key.setEchoMode(
            QLineEdit.EchoMode.Password if QT6 else QLineEdit.Password
        )
        self.nexus_app = QLineEdit(str(self.settings["nexus_app"]))

        self.widgets["nexus_key"] = self.nexus_key
        self.widgets["nexus_app"] = self.nexus_app

        nexus_form.addRow(self._lbl("api_key"), self.nexus_key)
        nexus_form.addRow(self._lbl("app_name"), self.nexus_app)

        nexus_btn = self._btn("nexus_test")
        nexus_btn.clicked.connect(self.test_nexus)

        layout.addLayout(nexus_form)
        layout.addWidget(nexus_btn)

        # Индикатор результата проверки Nexus
        self.nexus_status_label = QLabel(self.t("nexus_unchecked"))
        self.nexus_status_label.setWordWrap(True)
        self.nexus_status_label.setStyleSheet(
            "background: #1b2027; color: #8b95a5; padding: 6px; "
            "border-radius: 4px;"
        )
        layout.addWidget(self.nexus_status_label)

        layout.addStretch()

        self._reg_tab(self.tabs.addTab(tab, self.t("connection")), "connection")

    def _build_mcp_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        self.mcp_table = QTableWidget(0, 2)
        self.mcp_table.setHorizontalHeaderLabels(
            [self.t("mcp_col_name"), self.t("mcp_col_status")]
        )
        self._reg_headers(self.mcp_table, ["mcp_col_name", "mcp_col_status"])
        self.mcp_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
            if QT6 else
            QAbstractItemView.SelectRows
        )
        self.mcp_table.horizontalHeader().setStretchLastSection(True)
        # стиль донора: без нумерации строк; неподкрашенный base
        # вертикального заголовка давал светлую полосу под последней строкой
        self.mcp_table.verticalHeader().setVisible(False)
        self.mcp_table.setColumnWidth(0, 260)

        form = QFormLayout()
        self.mcp_name = QLineEdit()
        self.mcp_command = QLineEdit()
        form.addRow(self._lbl("server_name"), self.mcp_name)
        form.addRow(self._lbl("command"), self.mcp_command)

        hint = self._lbl("mcp_hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        buttons = QHBoxLayout()
        add = self._btn("add")
        start = self._btn("start")
        stop = self._btn("stop")
        tools = self._btn("tools")

        add.clicked.connect(self.add_mcp)
        start.clicked.connect(self.start_mcp)
        stop.clicked.connect(self.stop_mcp)
        tools.clicked.connect(self.list_mcp_tools)

        buttons.addWidget(add)
        buttons.addWidget(start)
        buttons.addWidget(stop)
        buttons.addWidget(tools)
        buttons.addStretch()

        layout.addWidget(self.mcp_table)
        layout.addLayout(form)
        layout.addLayout(buttons)

        # --- внешний MCP-доступ: JSON-RPC по HTTP поверх bridge ---
        ext_row = QHBoxLayout()
        ext_lbl = QLabel()
        ext_lbl.setText(
            self.t("mcp_external_url").format(port=self.plugin.bridge.port)
        )
        ext_lbl.setWordWrap(True)
        ext_row.addWidget(ext_lbl, 1)
        copy_cfg = self._btn("copy_mcp_config", "tip_copy_mcp_config")
        copy_cfg.clicked.connect(self.copy_mcp_config)
        ext_row.addWidget(copy_cfg)
        layout.addLayout(ext_row)
        self.mcp_ext_status = QLabel("")
        self.mcp_ext_status.setWordWrap(True)
        layout.addWidget(self.mcp_ext_status)

        # --- браузер инструментов выбранного сервера ---
        self.mcp_tools_view = QPlainTextEdit()
        self.mcp_tools_view.setReadOnly(True)
        self.mcp_tools_view.setPlaceholderText(self.t("mcp_tools_empty"))
        self.mcp_tools_view.setMinimumHeight(140)
        layout.addWidget(self.mcp_tools_view, 1)

        self._reg_tab(self.tabs.addTab(tab, self.t("mcp")), "mcp")

        
    def _build_policies_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        # ==================================================================
        # ШАГ 1. Выбор плагинов
        # ==================================================================
        step1 = QGroupBox(self.t("step1"))
        self._reg(step1, "step1", "title")
        step1_layout = QVBoxLayout()

        # Панель инструментов: поиск + фильтр + иконки действий
        toolbar = QHBoxLayout()

        self.policy_plugin_search = QLineEdit()
        self.policy_plugin_search.setPlaceholderText(self.t("search_placeholder"))
        self._reg(self.policy_plugin_search, "search_placeholder", "placeholder")
        self.policy_plugin_search.textChanged.connect(self._filter_policy_plugins)
        toolbar.addWidget(self.policy_plugin_search, 1)

        # Кнопки действий текстом: эмодзи-иконки в тёмной теме выглядят криво
        self.probe_btn = QPushButton(self.t("btn_probe"))
        self._reg(self.probe_btn, "btn_probe")
        self.probe_btn.setToolTip(self.t("tip_probe_update"))
        self._reg(self.probe_btn, "tip_probe_update", "tooltip")
        self.probe_btn.clicked.connect(self.run_profile_probe)
        toolbar.addWidget(self.probe_btn)

        btn_open_report = QPushButton(self.t("btn_report"))
        self._reg(btn_open_report, "btn_report")
        btn_open_report.setToolTip(self.t("tip_open_report"))
        self._reg(btn_open_report, "tip_open_report", "tooltip")
        btn_open_report.clicked.connect(self.open_probe_report)
        toolbar.addWidget(btn_open_report)

        btn_clear = QPushButton(self.t("btn_reset_plugins"))
        self._reg(btn_clear, "btn_reset_plugins")
        btn_clear.setToolTip(self.t("clear_plugins"))
        self._reg(btn_clear, "clear_plugins", "tooltip")
        btn_clear.clicked.connect(self._wizard_clear_plugins)
        toolbar.addWidget(btn_clear)

        self._plugin_count_label = QLabel("")
        self._plugin_count_label.setStyleSheet(
            "color: %s;" % THEME["dim"]
        )
        toolbar.addWidget(self._plugin_count_label)

        step1_layout.addLayout(toolbar)

        # Статус анализа: одна строка, точечный цвет, без крупных плашек
        self.probe_status_label = QLabel(self.t("probe_never"))
        self.probe_status_label.setWordWrap(False)
        self._reg(self.probe_status_label, "probe_never")
        self.probe_status_label.setStyleSheet(
            "color: %s; padding: 2px 4px;" % THEME["dim"]
        )
        step1_layout.addWidget(self.probe_status_label)

        # Два списка: слева все плагины с чекбоксами, справа выбранные
        panes = QHBoxLayout()

        left_box = QVBoxLayout()
        left_box.addWidget(self._lbl("pane_plugins"))
        self.policy_plugins = QListWidget()
        self.policy_plugins.setMaximumHeight(130)
        self.policy_plugins.setToolTip(self.t("tip_plugin_list"))
        self._reg(self.policy_plugins, "tip_plugin_list", "tooltip")
        self.policy_plugins.itemChanged.connect(self._on_plugin_check_changed)
        # Двойной клик по моду отмечает его или снимает отметку; пустой
        # квадрат чекбокса рисует делегат на каждой строке, поэтому отметка
        # видна всегда и не зависит от нативного индикатора
        self.policy_plugins.itemDoubleClicked.connect(
            self._on_plugin_double_clicked
        )
        self.policy_plugins.setItemDelegate(
            PluginCheckDelegate(self.policy_plugins)
        )
        left_box.addWidget(self.policy_plugins)

        right_box = QVBoxLayout()
        right_box.addWidget(self._lbl("pane_selected"))
        self.policy_selected_list = QListWidget()
        self.policy_selected_list.setMaximumHeight(130)
        # двойной клик в «Выбрано» убирает плагин из отмеченных
        self.policy_selected_list.itemDoubleClicked.connect(
            self._on_selected_double_clicked
        )
        right_box.addWidget(self.policy_selected_list)

        panes.addLayout(left_box, 1)
        panes.addLayout(right_box, 1)
        step1_layout.addLayout(panes)

        step1.setLayout(step1_layout)
        layout.addWidget(step1)

        # ==================================================================
        # ШАГ 2. Категории и победители
        # ==================================================================
        step2 = QGroupBox(self.t("step2"))
        self._reg(step2, "step2", "title")
        step2_layout = QVBoxLayout()

        step2_top = QHBoxLayout()

        btn_llm_auto = self._btn("llm_auto", "tip_llm_auto")
        btn_llm_auto.setObjectName("primary")
        btn_llm_auto.clicked.connect(self._wizard_llm_autoselect)
        step2_top.addWidget(btn_llm_auto)

        # Объяснение — не кнопка, а настройка рядом с LLM-кнопкой
        self.explain_choice_check = QCheckBox(self.t("llm_explain"))
        self._reg(self.explain_choice_check, "llm_explain")
        self.explain_choice_check.setToolTip(self.t("tip_llm_explain"))
        self._reg(self.explain_choice_check, "tip_llm_explain", "tooltip")
        step2_top.addWidget(self.explain_choice_check)

        btn_auto = self._btn("data_auto", "tip_data_auto")
        btn_auto.clicked.connect(self._wizard_auto_select)
        step2_top.addWidget(btn_auto)

        btn_reset = self._btn("reset_winners")
        btn_reset.clicked.connect(self._wizard_reset_winners)
        self.enrich_descriptions_check = self._check(
            "cb_enrich",
            self._as_bool(self.settings.get("enrich_descriptions", True), True),
            "tip_enrich",
        )
        step2_top.addWidget(self.enrich_descriptions_check)
        step2_top.addWidget(btn_reset)

        step2_top.addStretch()
        btn_expand = self._btn("expand", "tip_expand")
        btn_expand.clicked.connect(lambda: self.wizard_tree.expandAll())
        step2_top.addWidget(btn_expand)

        btn_collapse = self._btn("collapse", "tip_collapse")
        btn_collapse.clicked.connect(lambda: self.wizard_tree.collapseAll())
        step2_top.addWidget(btn_collapse)
        step2_layout.addLayout(step2_top)

        self.wizard_tree = QTreeWidget()
        self.wizard_tree.setHeaderLabels(
            [
                self.t("tree_col_sig"),
                self.t("tree_col_what"),
                self.t("tree_col_conflicts"),
                self.t("tree_col_winner"),
            ]
        )
        self._reg_headers(
            self.wizard_tree,
            ["tree_col_sig", "tree_col_what", "tree_col_conflicts", "tree_col_winner"],
        )
        self.wizard_tree.setColumnWidth(0, 420)
        self.wizard_tree.setColumnWidth(3, 340)
        # Колонки «что это» и «конфликтов» скрыты: счётчик конфликтов
        # дублируется в тексте категории и в подсказке сигнатуры
        self.wizard_tree.setColumnHidden(1, True)
        self.wizard_tree.setColumnHidden(2, True)
        self.wizard_tree.setMinimumHeight(160)
        self.wizard_tree.setAlternatingRowColors(True)
        self.wizard_tree.setRootIsDecorated(True)
        self.wizard_tree.setIndentation(20)
        self.wizard_tree.setUniformRowHeights(True)
        self.wizard_tree.setStyleSheet(
            "QTreeWidget::item { padding: 4px 0; }"
            "QComboBox { margin: 2px 4px; }"
        )
        self.wizard_tree.setSelectionMode(
            QAbstractItemView.SelectionMode.NoSelection
            if QT6 else QAbstractItemView.NoSelection
        )
        step2_layout.addWidget(self.wizard_tree)

        step2.setLayout(step2_layout)
        layout.addWidget(step2, 1)

        # ==================================================================
        # ШАГ 3. Создание патча
        # ==================================================================
        step3 = QGroupBox(self.t("step3"))
        self._reg(step3, "step3", "title")
        step3_layout = QFormLayout()

        xedit_line = QHBoxLayout()
        self.xedit = QLineEdit(str(self.settings.get("xedit_path", "")))
        btn_browse = self._btn("browse")
        btn_browse.clicked.connect(self.browse_xedit)
        xedit_line.addWidget(self.xedit)
        xedit_line.addWidget(btn_browse)
        step3_layout.addRow(self._lbl("xedit"), xedit_line)

        self.patch_name = QLineEdit(
            str(self.settings.get("patch_name", "LLM_PolicyPatch"))
        )
        step3_layout.addRow(self._lbl("patch_name"), self.patch_name)

        self.patch_esl = self._check(
            "cb_esl_label",
            self._as_bool(self.settings.get("patch_esl", False), False),
        )
        step3_layout.addRow("", self.patch_esl)

        step3.setLayout(step3_layout)
        layout.addWidget(step3)

        self.widgets["xedit"] = self.xedit
        self.widgets["patch_name"] = self.patch_name
        self.widgets["patch_esl"] = self.patch_esl

        # Кнопки действий
        actions = QHBoxLayout()
        btn_generate = self._btn("gen_patch", "tip_gen_patch")
        btn_generate.clicked.connect(self._wizard_generate)
        btn_run = self._btn("run_xedit_btn", "tip_run_xedit")
        btn_run.clicked.connect(self.run_policy_patch)
        btn_apply = self._btn("apply_mo2", "tip_apply_mo2")
        btn_apply.clicked.connect(self.apply_patch_to_mo2)
        # кнопки блокируются на время ожидания xEdit
        btn_generate.setObjectName("primary")
        btn_apply.setObjectName("primary")
        self.btn_generate = btn_generate
        self.btn_run = btn_run
        self.btn_apply = btn_apply

        actions.addWidget(btn_generate)
        actions.addWidget(btn_run)
        actions.addWidget(btn_apply)
        actions.addStretch()
        layout.addLayout(actions)

        # --- Низ: лог (сворачиваемый, с цветовой маркировкой) ---
        log_widget = QWidget()
        log_layout = QVBoxLayout(log_widget)
        log_layout.setContentsMargins(4, 4, 4, 4)

        log_head = QHBoxLayout()
        log_head.addWidget(self._lbl("log_label"))

        # В свёрнутом виде виден только заголовок и последняя строка
        self._log_summary = QLabel("")
        self._log_summary.setVisible(False)
        self._log_summary.setStyleSheet("color: %s;" % THEME["dim"])
        log_head.addWidget(self._log_summary, 1)

        self._log_toggle_btn = QPushButton("▼")
        self._log_toggle_btn.setFixedWidth(28)
        self._log_toggle_btn.setToolTip(self.t("tip_log_toggle"))
        self._reg(self._log_toggle_btn, "tip_log_toggle", "tooltip")
        self._log_toggle_btn.clicked.connect(self._toggle_policy_log)
        log_head.addWidget(self._log_toggle_btn)
        log_layout.addLayout(log_head)

        self._policy_log_widget = _ColoredTextEdit()
        self._policy_log_widget.setObjectName("log")
        self._policy_log_widget.setReadOnly(True)
        self._policy_log_widget.setMaximumHeight(150)
        self.policy_log = ThreadSafeLog(self._policy_log_widget)

        log_layout.addWidget(self._policy_log_widget)

        # Лог свёрнут по умолчанию: в шапке видна только последняя строка
        self._log_collapsed = True
        self._policy_log_widget.setVisible(False)
        self._log_summary.setVisible(True)
        self._log_toggle_btn.setText("▶")

        layout.addWidget(log_widget)

        self._reg_tab(self.tabs.addTab(tab, self.t("patches_tab")), "patches_tab")

        # Заполняем списки
        self._wizard_selection = []
        self._wizard_populate_plugins()
        self._wizard_populate_categories()
        
    def _build_advanced_tab(self) -> None:
        tab = QWidget()
        layout = QVBoxLayout(tab)

        header = QLabel(self.t("adv_header"))
        self._reg(header, "adv_header")
        header.setWordWrap(True)
        layout.addWidget(header)

        adv_toolbar = QHBoxLayout()
        btn_reload = self._btn("reload_policies")
        btn_reload.clicked.connect(self.reload_policies)
        btn_open = self._btn("open_policies_folder")
        btn_open.clicked.connect(self.open_policies_folder)
        btn_preview = self._btn("preview_policy")
        btn_preview.clicked.connect(self.preview_policy)

        adv_toolbar.addWidget(btn_reload)
        adv_toolbar.addWidget(btn_open)
        adv_toolbar.addWidget(btn_preview)
        adv_toolbar.addStretch()

        self.policies_count_label = self._lbl("policies_count", n=0)
        adv_toolbar.addWidget(self.policies_count_label)
        layout.addLayout(adv_toolbar)

        self.policies_table = QTableWidget(0, 5)
        self.policies_table.setHorizontalHeaderLabels(
            [
                self.t("policies_active_col"),
                self.t("policy_col_name"),
                self.t("policy_col_version"),
                self.t("policy_col_author"),
                self.t("rules_count_col"),
            ]
        )
        self._reg_headers(
            self.policies_table,
            ["policies_active_col", "policy_col_name", "policy_col_version",
             "policy_col_author", "rules_count_col"],
        )
        self.policies_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
            if QT6 else QAbstractItemView.SelectRows
        )
        self.policies_table.horizontalHeader().setStretchLastSection(True)
        self.policies_table.verticalHeader().setVisible(False)
        self.policies_table.itemSelectionChanged.connect(self.on_policy_selected)
        self.policies_table.setMinimumHeight(150)
        layout.addWidget(self.policies_table)

        details = QFormLayout()
        self.policy_name_label = QLabel("-")
        self.policy_desc_label = QLabel("-")
        self.policy_desc_label.setWordWrap(True)
        self.policy_path_label = QLabel("-")
        self.policy_path_label.setWordWrap(True)
        details.addRow(self._lbl("policy_name"), self.policy_name_label)
        details.addRow(self._lbl("policy_desc"), self.policy_desc_label)
        details.addRow(self._lbl("policy_file"), self.policy_path_label)
        layout.addLayout(details)

        self.policy_rules_view = QTextEdit()
        self.policy_rules_view.setReadOnly(True)
        self.policy_rules_view.setMinimumHeight(120)
        layout.addWidget(self._lbl("policies_rules_label"))
        layout.addWidget(self.policy_rules_view)

        self._reg_tab(self.tabs.addTab(tab, self.t("advanced")), "advanced")
        # политики не перечитывались, если вкладка создана позже wizard
        self.reload_policies()
     
    # ----------------------------------------------------------------------
    # Wizard logic
    # ----------------------------------------------------------------------

    def _wizard_populate_plugins(self) -> None:
        """Заполнить единый список плагинов с чекбоксами."""
        self._wizard_populating = True
        self.policy_plugins.clear()

        try:
            plugins = self.active_plugins()
        except Exception as exc:
            log_error(f"failed to list plugins: {safe_error(exc)}")
            plugins = []

        self._wizard_all_plugins = sorted(plugins)
        selected_set = set(getattr(self, "_wizard_selection", []) or [])
        bold = QFont()
        bold.setBold(True)
        checked = Qt.CheckState.Checked if QT6 else Qt.Checked
        for name in self._wizard_all_plugins:
            item = QListWidgetItem(name)
            if name in selected_set:
                item.setCheckState(checked)
                item.setForeground(QBrush(QColor(THEME["accent"])))
                item.setFont(bold)
            self.policy_plugins.addItem(item)
        self._wizard_populating = False
        self._filter_policy_plugins(self.policy_plugin_search.text())
        self._refresh_wizard_dependents()

    def _on_plugin_double_clicked(self, item) -> None:
        """Двойной клик по моду отмечает его или снимает отметку."""
        if getattr(self, "_wizard_populating", False):
            return
        checked = Qt.CheckState.Checked if QT6 else Qt.Checked
        unchecked = Qt.CheckState.Unchecked if QT6 else Qt.Unchecked
        item.setCheckState(unchecked if item.checkState() == checked else checked)
        # itemChanged уже вызвал _on_plugin_check_changed; повторный вызов
        # не нужен

    def _on_selected_double_clicked(self, item) -> None:
        """Двойной клик в «Выбрано» снимает отметку соответствующего плагина."""
        lw = getattr(self, "policy_plugins", None)
        if lw is None:
            return
        for i in range(lw.count()):
            it = lw.item(i)
            if it.text() == item.text():
                it.setCheckState(Qt.CheckState.Unchecked if QT6 else Qt.Unchecked)
                break

    def _on_plugin_check_changed(self, item) -> None:
        """Отметка плагина: пересчёт выбранных, лимит 5, дерево и фильтр."""
        if getattr(self, "_wizard_populating", False):
            return

        checked_state = Qt.CheckState.Checked if QT6 else Qt.Checked
        unchecked_state = Qt.CheckState.Unchecked if QT6 else Qt.Unchecked

        checked = [
            self.policy_plugins.item(i).text()
            for i in range(self.policy_plugins.count())
            if self.policy_plugins.item(i).checkState() == checked_state
        ]
        if len(checked) > 5:
            # откатить отметку, доведшую счётчик до шести
            self._wizard_populating = True
            item.setCheckState(unchecked_state)
            self._wizard_populating = False
            QMessageBox.warning(self, PLUGIN_NAME, self.t("err_max_plugins"))
            return

        self._wizard_selection = checked
        bold = QFont()
        bold.setBold(True)
        for i in range(self.policy_plugins.count()):
            it = self.policy_plugins.item(i)
            if it.checkState() == checked_state:
                it.setForeground(QBrush(QColor(THEME["accent"])))
                it.setFont(bold)
            else:
                it.setForeground(QBrush(QColor(THEME["text"])))
                plain = it.font()
                plain.setBold(False)
                it.setFont(plain)
        self._filter_policy_plugins(self.policy_plugin_search.text())
        self._wizard_populate_categories()
        self._refresh_wizard_dependents()

    def _filter_policy_plugins(self, text: str) -> None:
        """Фильтр левого списка по строке поиска."""
        needle = (text or "").strip().lower()
        for i in range(self.policy_plugins.count()):
            item = self.policy_plugins.item(i)
            item.setHidden(bool(needle) and needle not in item.text().lower())

    def _wizard_clear_plugins(self) -> None:
        """Снять все отметки (кнопка «Сброс»)."""
        self._wizard_populating = True
        unchecked_state = Qt.CheckState.Unchecked if QT6 else Qt.Unchecked
        for i in range(self.policy_plugins.count()):
            item = self.policy_plugins.item(i)
            item.setCheckState(unchecked_state)
            item.setForeground(QBrush(QColor(THEME["text"])))
            plain = item.font()
            plain.setBold(False)
            item.setFont(plain)
        self._wizard_populating = False
        self._wizard_selection = []
        self._wizard_populate_categories()
        self._refresh_wizard_dependents()

    def _wizard_selected_plugins(self) -> list:
        checked_state = Qt.CheckState.Checked if QT6 else Qt.Checked
        return [
            self.policy_plugins.item(i).text()
            for i in range(self.policy_plugins.count())
            if self.policy_plugins.item(i).checkState() == checked_state
        ]

    def _refresh_wizard_dependents(self) -> None:
        """Счётчик «выбрано N/5», правая панель выбранных и доступность
        «Объяснить выбор»."""
        selected = self._wizard_selected_plugins()
        count = len(selected)
        label = getattr(self, "_plugin_count_label", None)
        if label is not None:
            label.setText(f"{count} / 5")
        sel_list = getattr(self, "policy_selected_list", None)
        if sel_list is not None:
            sel_list.clear()
            for name in selected:
                sel_list.addItem(name)
        check = getattr(self, "explain_choice_check", None)
        if check is not None:
            check.setEnabled(count >= 1)

    def _wizard_populate_categories(self) -> None:
        """Заполнить дерево: категории + сигнатуры с визуальной иерархией."""
        tree = self.wizard_tree

        # победители, выбранные пользователем, переживают перестроение дерева
        saved_sig: dict = {}
        saved_cat: dict = {}
        for i in range(tree.topLevelItemCount()):
            cat = tree.topLevelItem(i)
            cat_combo = tree.itemWidget(cat, 3)
            if isinstance(cat_combo, QComboBox):
                saved_cat[str(cat_combo.property("group") or "")] = (
                    cat_combo.currentData() or ""
                )
            for j in range(cat.childCount()):
                child = cat.child(j)
                sig = child.data(0, Qt.ItemDataRole.UserRole if QT6 else Qt.UserRole)
                combo = tree.itemWidget(child, 3)
                if sig and isinstance(combo, QComboBox):
                    saved_sig[str(sig)] = combo.currentData() or ""

        tree.clear()

        selected = self._wizard_selected_plugins()
        structured = getattr(self, "probe_structured", {}) or {}
        selected_set = set(selected)

        # НЕ называть переменную group_name: она затеняет модульную функцию
        # group_name(group, lang), и вызов ниже падал с TypeError: 'str' object
        # is not callable при любом непустом отчёте (баг живого прогона MO2).
        for group, signatures in SIGNATURE_GROUPS.items():
            if group == "world":
                continue

            sig_rows: list = []
            total = 0

            for sig in signatures:
                sig_data = structured.get(sig, {})
                plugin_score: dict = {}
                conflicts = 0
                for plugin, others in sig_data.items():
                    if selected_set and plugin not in selected_set:
                        continue
                    for other, cnt in others.items():
                        if selected_set and other not in selected_set:
                            continue
                        conflicts += cnt
                        plugin_score[plugin] = plugin_score.get(plugin, 0) + cnt
                conflicts //= 2
                if conflicts > 0:
                    sig_rows.append((sig, conflicts, plugin_score))
                    total += conflicts

            if not sig_rows:
                continue

            # =========================================================
            # Category item — жирный, синий фон, БЕЗ отступа
            # =========================================================
            cat_item = QTreeWidgetItem(tree)
            cat_item.setData(
            0, Qt.ItemDataRole.UserRole if QT6 else Qt.UserRole, group
        )
            cat_item.setText(0, f"▸ {group.upper()} · {group_name(group, self._lang)}")
            cat_item.setText(1, self.t("cat_all_rows"))
            cat_item.setText(2, str(total))
            # сумма конфликтов видна прямо в строке категории (tooltip дублирует)
            cat_item.setText(
                0,
                cat_item.text(0) + "  ·  " + self.t("tip_conflicts_total", n=total),
            )
            cat_item.setToolTip(0, self.t("tip_conflicts_total", n=total))

            cat_font = cat_item.font(0)
            cat_font.setBold(True)
            cat_font.setPointSize(cat_font.pointSize() + 1)
            for col in (0, 1, 2):
                cat_item.setFont(col, cat_font)

            bg_color = QColor(70, 130, 180, 28)
            for col in range(4):
                cat_item.setBackground(col, QBrush(bg_color))
            cat_item.setForeground(0, QBrush(QColor(140, 190, 235)))

            # Combo категории
            cat_combo = QComboBox()
            cat_combo.addItem(self.t("combo_apply_all"), "")
            self._reg_combo_item(cat_combo, 0, "combo_apply_all")

            all_plugins: dict = {}
            for _, _, ps in sig_rows:
                for p, s in ps.items():
                    all_plugins[p] = all_plugins.get(p, 0) + s

            for plugin, score in sorted(all_plugins.items(), key=lambda kv: -kv[1]):
                cat_combo.addItem(f"{plugin} ({score})", plugin)

            cat_combo.setProperty("group", group)
            cat_combo.currentIndexChanged.connect(
                self._on_category_combo_changed
            )
            tree.setItemWidget(cat_item, 3, cat_combo)

            restored = saved_cat.get(group, "")
            if restored:
                idx = cat_combo.findData(restored)
                if idx >= 0:
                    cat_combo.setCurrentIndex(idx)

            # =========================================================
            # Signature items — обычный шрифт, серый фон, отступ
            # =========================================================
            for sig, conflicts, plugin_score in sig_rows:
                child = QTreeWidgetItem(cat_item)
                child.setText(0, f"   {sig}")
                child.setText(1, sig_hint(sig, self._lang))
                child.setText(2, str(conflicts))
                child.setData(0, Qt.ItemDataRole.UserRole if QT6 else Qt.UserRole, sig)

                # Приглушённый цвет для имени сигнатуры
                child.setForeground(0, QBrush(QColor(150, 158, 170)))

                # Подсказка: сигнатура + её смысл + счётчик конфликтов
                child.setToolTip(
                    0,
                    "{} — {} · {}".format(
                        sig,
                        sig_hint(sig, self._lang),
                        self.t("tip_conflicts_total", n=conflicts),
                    ),
                )

                # Combo для сигнатуры
                combo = QComboBox()
                combo.addItem(self.t("combo_no_change"), "")
                self._reg_combo_item(combo, 0, "combo_no_change")
                ranked = sorted(plugin_score.items(), key=lambda kv: -kv[1])
                for plugin, score in ranked:
                    combo.addItem(f"{plugin} ({score})", plugin)
                combo.setProperty("sig", sig)
                tree.setItemWidget(child, 3, combo)

                restored = saved_sig.get(sig, "")
                if restored:
                    idx = combo.findData(restored)
                    if idx >= 0:
                        combo.setCurrentIndex(idx)

            # Категории свёрнуты: виден только заголовок с суммой конфликтов
            cat_item.setExpanded(False)

    def _on_category_combo_changed(self, _idx: int) -> None:
        """Combo категории применяет выбор ко всем дочерним сигнатурам."""
        sender = self.sender()
        if sender is None:
            return

        group = sender.property("group")
        winner = sender.currentData() or ""

        tree = self.wizard_tree
        for i in range(tree.topLevelItemCount()):
            cat = tree.topLevelItem(i)
            # Строка категории: "▸ KEY · Перевод" — сравниваем только KEY до "·",
            # иначе "npc · npc" не совпадёт с ключом "npc" и комбо молча не
            # применялось бы к дочерним сигнатурам.
            cat_name = cat.text(0).replace("▸", "").split("·")[0].strip().lower()
            if cat_name != group.lower():
                continue

            for j in range(cat.childCount()):
                child = cat.child(j)
                combo = tree.itemWidget(child, 3)
                if isinstance(combo, QComboBox):
                    idx = combo.findData(winner)
                    if idx < 0 and winner == "":
                        idx = 0
                    if idx >= 0:
                        combo.blockSignals(True)
                        combo.setCurrentIndex(idx)
                        combo.blockSignals(False)
            break
            
    def _wizard_reset_winners(self) -> None:
        """Сбросить все dropdown-ы в дереве."""
        tree = self.wizard_tree

        for i in range(tree.topLevelItemCount()):
            cat = tree.topLevelItem(i)

            # Combo категории
            cat_combo = tree.itemWidget(cat, 3)
            if isinstance(cat_combo, QComboBox):
                cat_combo.blockSignals(True)
                cat_combo.setCurrentIndex(0)
                cat_combo.blockSignals(False)

            # Combo каждой сигнатуры
            for j in range(cat.childCount()):
                child = cat.child(j)
                combo = tree.itemWidget(child, 3)
                if isinstance(combo, QComboBox):
                    combo.setCurrentIndex(0)

        self.policy_log.append(self.t("winners_reset"))

    def _wizard_auto_select(self) -> None:
        """Заполнить победителей по эвристике — на уровне сигнатур."""
        selected = self._wizard_selected_plugins()
        selected_set = set(selected)
        structured = getattr(self, "probe_structured", {}) or {}

        if not selected_set:
            self.operation_error(self.t("err_need_plugins"))
            return

        tree = self.wizard_tree
        applied = 0

        for i in range(tree.topLevelItemCount()):
            cat = tree.topLevelItem(i)
            for j in range(cat.childCount()):
                child = cat.child(j)
                sig = child.data(0, Qt.ItemDataRole.UserRole if QT6 else Qt.UserRole)
                if not sig:
                    continue

                sig_data = structured.get(sig, {})
                plugin_score: dict = {}
                for plugin, others in sig_data.items():
                    if plugin not in selected_set:
                        continue
                    for other, cnt in others.items():
                        if other not in selected_set:
                            continue
                        plugin_score[plugin] = plugin_score.get(plugin, 0) + cnt

                if not plugin_score:
                    continue

                ranked = sorted(plugin_score.items(), key=lambda kv: -kv[1])

                best = ""
                for plugin, _ in ranked:
                    lp = plugin.lower()
                    if lp.endswith(".esp") or lp.endswith(".esl"):
                        best = plugin
                        break
                if not best and ranked:
                    best = ranked[0][0]

                combo = tree.itemWidget(child, 3)
                if not isinstance(combo, QComboBox):
                    continue

                idx = combo.findData(best)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
                    applied += 1

        self.policy_log.append(self.t("auto_select_applied", n=applied))            

    def _wizard_collect_winners(self) -> dict:
        """Собирает {signature: winner} из дерева."""
        result: dict = {}
        tree = self.wizard_tree

        for i in range(tree.topLevelItemCount()):
            cat = tree.topLevelItem(i)
            for j in range(cat.childCount()):
                child = cat.child(j)
                sig = child.data(0, Qt.ItemDataRole.UserRole if QT6 else Qt.UserRole)
                if not sig:
                    continue
                combo = tree.itemWidget(child, 3)
                if not isinstance(combo, QComboBox):
                    continue
                winner = combo.currentData() or ""
                if winner:
                    result[sig] = winner

        return result

    def _wizard_build_policies(self) -> list:
        """Собрать Policy из дерева — по правилу на каждую сигнатуру."""
        winners = self._wizard_collect_winners()
        selected = self._wizard_selected_plugins()

        if not selected:
            raise RuntimeError(self.t("err_no_plugins"))
        if len(selected) < 2:
            raise RuntimeError(self.t("err_min_two"))

        if not winners:
            raise RuntimeError(self.t("err_no_winners"))

        rules: list = []
        for sig, winner in winners.items():
            rules.append(PolicyRule(
                id=f"wizard_{sig}",
                signature=sig,
                operation="pick_from",
                priority=100,
                match={"source_plugin": [winner]},
            ))

        policy = Policy(
            id="wizard-generated",
            name="Wizard Patch",
            version="1.0",
            author="user",
            description=self.t("gen_from_selection", n=len(selected)),
            rules=rules,
        )
        return [policy]

    def _probe_needs_refresh(self) -> bool:
        """Кэш анализа конфликтов отсутствует или устарел."""
        try:
            if not self._probe_cache_path().exists():
                return True
        except Exception:
            return True
        return bool(getattr(self, "_probe_stale", False))

    def _wizard_generate(self) -> None:
        """Сгенерировать патч из wizard-выбора."""
        # КРИТИЧЕСКИ ВАЖНО: если анализ конфликтов не выполнялся или устарел,
        # не давать генерировать патч по непроверенным данным — сначала
        # запросить подтверждение и обновить probe
        if self._probe_needs_refresh():
            yes = QMessageBox.StandardButton.Yes if QT6 else QMessageBox.Yes
            answer = QMessageBox.question(
                self, PLUGIN_NAME, self.t("ask_refresh_probe"),
                yes | (QMessageBox.StandardButton.No if QT6 else QMessageBox.No),
            )
            if answer == yes:
                self.run_profile_probe()
                return

        try:
            policies = self._wizard_build_policies()
        except Exception as exc:
            self.operation_error(self.t("operation_failed", err=safe_error(exc)))
            return

        # P2-3/P1-13: общий helper + ESL-флаг передаётся в compile
        patch_file, make_esl = self._patch_generation_params()

        try:
            script = PolicyCompiler.compile(policies, patch_name=patch_file,
                                            make_esl=make_esl)
        except Exception as exc:
            self.operation_error(self.t("operation_failed", err=safe_error(exc)))
            return

        out_dir = self._policies_folder() / "generated"
        out_path = out_dir / f"{patch_file}.pas"
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path.write_text(script, encoding="utf-8")
        except OSError as exc:
            self.operation_error(self.t("script_failed", err=safe_error(exc)))
            return

        self.compiled_policy_script = str(out_path)
        self._patch_target_name = patch_file
        self.policy_log.append(self.t("log_generation"))
        self.policy_log.append(self.t("script_created", path=out_path))
        self.policy_log.append(
            self.t("log_rules_in_patch", n=len(policies[0].rules))
        )
        for r in policies[0].rules:
            self.policy_log.append(
                self.t("log_rule_line", sig=r.signature,
                       src=r.match.get("source_plugin"))
            )

        self._save_settings()

    def _winner_lines(self, winners: dict) -> list:
        """Строки «категория: победитель» для промпта, по группе сигнатуры."""
        lines: list = []
        for sig, winner in winners.items():
            if not winner:
                continue
            group = SIG_TO_GROUP.get(str(sig).upper(), str(sig))
            lines.append(
                llm_prompt("winner_line", self._lang, group=group, sig=sig,
                           winner=winner)
            )
        return lines

    def _wizard_ask_llm(self) -> None:
        """Объяснить выбор победителей (запускает обогащение в фоне)."""
        selected = self._wizard_selected_plugins()
        if len(selected) < 2:
            self.operation_error(self.t("err_need_plugins"))
            return

        winners = self._wizard_collect_winners()
        lines = self._winner_lines(winners)

        if not lines:
            self.operation_error(self.t("err_no_winners_manual"))
            return

        self._wizard_pending_lines = lines
        self._wizard_pending_selected = selected

        enrich_enabled = (
            getattr(self, "enrich_descriptions_check", None) is not None
            and self.enrich_descriptions_check.isChecked()
        )

        if not enrich_enabled:
            self.policy_log.append(self.t("log_enrich_off"))
            self._wizard_after_enrich({})
            return

        self.policy_log.append(self.t("log_enrich_on"))
        self.policy_log.append(self.t("log_bg_note"))
        self.policy_log.append("")

        self._snapshot_nexus()
        self.start_worker(
            lambda: self._gather_mod_descriptions(selected),
            self._wizard_after_enrich,
        )
        
    def _group_conflicts(self, selected_set: set, structured: dict) -> dict:
        """{group: (conflicts, плагины с числом правок)} только для выбранного."""
        result: dict = {}
        for group_name, signatures in SIGNATURE_GROUPS.items():
            if group_name == "world":
                continue

            total = 0
            score: dict = {}
            for sig in signatures:
                sig_data = structured.get(sig, {})
                for plugin, others in sig_data.items():
                    if plugin not in selected_set:
                        continue
                    for other, cnt in others.items():
                        if other not in selected_set:
                            continue
                        total += cnt
                        score[plugin] = score.get(plugin, 0) + cnt
            total //= 2
            if total > 0:
                result[group_name] = (total, score)
        return result

    def _wizard_llm_autoselect(self) -> None:
        """LLM выбирает победителей и применяет их к dropdown-ам."""
        # P1-11: без свежего probe решения по конфликтам недоверенны —
        # не запускать LLM по устаревшему кэшу
        if self._probe_needs_refresh():
            self.operation_error(self.t("err_probe_stale"))
            return

        selected = self._wizard_selected_plugins()
        if len(selected) < 2:
            self.operation_error(self.t("err_need_plugins"))
            return

        # конфликт проверяем ДО сетевых запросов и до LLM
        conflicts = self._group_conflicts(
            set(selected), getattr(self, "probe_structured", {}) or {}
        )
        if not conflicts:
            self.operation_error(self.t("no_conflicts"))
            return

        self._llm_autoselect_selected = selected
        self._llm_autoselect_conflicts = conflicts

        self.policy_log.append(self.t("log_llm_auto_header"))

        enrich_enabled = (
            getattr(self, "enrich_descriptions_check", None) is not None
            and self.enrich_descriptions_check.isChecked()
        )
        if not enrich_enabled:
            self.policy_log.append(self.t("log_enrich_off"))
            self._llm_autoselect_after_enrich({})
            return

        self.policy_log.append(self.t("log_fetching_desc"))
        self.policy_log.append("")

        self._snapshot_nexus()
        self.start_worker(
            lambda: self._gather_mod_descriptions(selected),
            self._llm_autoselect_after_enrich,
        )

    def _llm_autoselect_after_enrich(self, descriptions) -> None:
        """Callback: описания получены. Формируем промпт для LLM."""
        if not isinstance(descriptions, dict):
            descriptions = {}

        selected = getattr(self, "_llm_autoselect_selected", []) or []
        conflicts = getattr(self, "_llm_autoselect_conflicts", {}) or {}
        if not conflicts:
            conflicts = self._group_conflicts(
                set(selected), getattr(self, "probe_structured", {}) or {}
            )

        # --- Категории: gate только по тем плагинам, которые реально
        # конфликтуют в этой категории (раньше gate считался по всем) ---
        # Gate НЕ должен противоречить дереву: если он отфильтровал ВСЕ
        # категории при наличии конфликтов (например, ru-описания и
        # ключевые слова не совпали ни в одном языке), отправляем все —
        # «конфликты есть» решает дерево, а не фильтр (лог/скрин MO2).
        relevant_groups: list = []
        for group_name, (total, score) in conflicts.items():
            keywords = CATEGORY_KEYWORDS.get(group_name, [])
            relevant = False
            for p in score:
                desc = (descriptions.get(p, "") or "").lower()
                if not desc:
                    relevant = True
                    break
                if any(kw in desc for kw in keywords):
                    relevant = True
                    break
            if relevant:
                relevant_groups.append(group_name)

        if not relevant_groups and conflicts:
            self.policy_log.append(
                self.t("log_gate_failopen", n=len(conflicts))
            )
            relevant_groups = list(conflicts.keys())

        category_data: list = [
            llm_prompt("conflict_line", self._lang, group=g,
                       n=conflicts[g][0])
            for g in relevant_groups
        ]
        if not category_data:
            self.operation_error(self.t("no_conflicts"))
            return

        # --- Описаний вообще нет -> LLM выбирает по именам (P2-1) ---
        # Раньше это был фатальный ранний возврат: автовыбор полностью
        # отказывал без описаний, хотя промпт ветку desc_missing для
        # отдельных описаний уже покрывает. Теперь — предупреждение и
        # продолжение: надёжность ниже, но функция не мертва.
        if not any((descriptions.get(p, "") or "").strip() for p in selected):
            self.policy_log.append(self.t("log_autoselect_no_desc"))
            self.policy_log.append(self.t("log_autoselect_names_only"))

        # --- Описания ---
        desc_block: list = []
        for p in selected:
            d = descriptions.get(p, "").strip()
            if d:
                desc_block.append(f"  {p}:\n    {d[:500]}")
            else:
                desc_block.append(
                    llm_prompt("desc_missing", self._lang, plugin=p)
                )

        question = llm_prompt(
            "autoselect",
            self._lang,
            desc_block="\n".join(desc_block),
            category_data="\n".join(category_data),
        )

        self.policy_log.append(self.t("log_send_llm"))
        self.policy_log.append(self.t("log_wait_llm"))

        prompt = self.prompt_edit.toPlainText()
        # клиент создаётся в главном потоке (читает виджеты),
        # сетевой chat — в Worker
        try:
            llm = self.make_llm()
        except Exception as exc:
            self.operation_error(self.t("operation_failed", err=safe_error(exc)))
            return

        self.start_worker(
            lambda: llm.chat(prompt, question, cancel=self._cancel_event),
            self._llm_autoselect_apply,
        )

    def _llm_autoselect_apply(self, answer) -> None:
        """Применяет ответ LLM к дереву сигнатур.

        Обёртка: любое исключение внутри попадает и в лог-панель, и в
        mo2_llm.log (log_error). Раньше исключение слота Qt уходило в
        stderr MO2 и молча рвало исполнение — лог обрывался без следа.
        """
        try:
            self._llm_autoselect_apply_inner(answer)
        except Exception as exc:
            tb = traceback.format_exc()
            self.policy_log.append(
                f"EXCEPTION in autoselect: {type(exc).__name__}: {exc}")
            for line in tb.splitlines()[-8:]:
                self.policy_log.append("  " + line)
            try:
                log_error("autoselect apply exception:\n" + tb)
            except Exception:
                pass

    def _confirm_autoselect_changes(self, changes: list) -> bool:
        """Идея 15: явное подтверждение перед применением ответа модели.

        Отдельный метод: тесты подменяют его без Qt-диалога. Возвращает
        True только при «Применить изменения».
        """
        lines = "\n".join(f"• {g}: {cur} → {w}" for g, cur, w in changes)
        yes = QMessageBox.StandardButton.Yes if QT6 else QMessageBox.Yes
        no = QMessageBox.StandardButton.No if QT6 else QMessageBox.No
        resp = QMessageBox.question(
            self,
            self.t("autoselect_confirm_title"),
            self.t("autoselect_confirm_text") + "\n\n" + lines,
            yes | no,
            yes,
        )
        return resp == yes

    def _llm_autoselect_apply_inner(self, answer) -> None:
        self.policy_log.append("[build 0606b] apply start")
        if isinstance(answer, dict):
            text = str(answer.get("content", ""))
        else:
            text = str(answer)
        # tool-вызовы и обрывки markdown не должны попадать в парсер
        text = strip_tool_calls(text)
        self.policy_log.append("")
        self.policy_log.append(self.t("log_llm_answer"))
        self.policy_log.append(text)

        # --- Карты для парсинга ---
        group_lower = {g.lower(): g for g in SIGNATURE_GROUPS}

        selected = getattr(self, "_llm_autoselect_selected", []) or []
        selected_lower = {p.lower(): p for p in selected}
        fuzzy_notes: list = []

        # Whitelist категорий: модель отвечает и категориями, которых нет
        # среди конфликтов выбранных плагинов (лог MO2 05:39: weapons/
        # quests против дерева DIAL/SCEN/INFO/MISC/PERKS). Такие строки
        # пропускаются с явной заметкой в лог, а не принимаются молча —
        # «категории расставлены» только там, где конфликты реально есть.
        allowed_groups = {
            str(g).lower()
            for g in (getattr(self, "_llm_autoselect_conflicts", {}) or {})
        }
        skipped_notes: list = []
        noted_groups: set = set()

        def allowed_group(g: Optional[str]) -> bool:
            if g is None:
                return False
            if g in allowed_groups:
                return True
            if g not in noted_groups:
                noted_groups.add(g)
                skipped_notes.append(
                    self.t("llm_group_not_conflict", group=g)
                )
            return False

        def find_group(raw: str) -> Optional[str]:
            """Нормализует строку категории → canonical group name."""
            s = re.sub(r"[*_`#:▸▼►▶\-]+", " ", raw).strip().lower()
            s = re.sub(r"\s+", " ", s).strip()
            if not s:
                return None
            if s in group_lower:
                return group_lower[s]
            if s.upper() in SIG_TO_GROUP:
                return SIG_TO_GROUP[s.upper()]
            # граница слова, а не подстрока: "misc" не должен ловить "magic"
            for g_lower, g_real in group_lower.items():
                if re.search(rf"\b{re.escape(g_lower)}\b", s):
                    return g_real
            return None

        def find_plugin(raw: str) -> str:
            """Возвращает точное имя плагина из выбора или пусто."""
            s = re.sub(r"[*_`]+", "", raw).strip()
            # Убираем скобки с числами "(681)"
            s = re.sub(r"\s*\(\d+\)\s*$", "", s).strip()
            sl = s.lower()
            if sl in selected_lower:
                return selected_lower[sl]
            # нормализация: без расширения и без лишнего пробела
            stem = re.sub(r"\.(esp|esm|esl|ess)$", "", sl).strip()
            for pl, orig in selected_lower.items():
                pl_stem = re.sub(r"\.(esp|esm|esl|ess)$", "", pl).strip()
                if stem and stem == pl_stem:
                    return orig
            for pl, orig in selected_lower.items():
                if re.search(rf"\b{re.escape(stem)}\b", pl):
                    fuzzy_notes.append(
                        self.t("llm_fuzzy_match", from_=raw.strip(), to=orig)
                    )
                    return orig
            for pl, orig in selected_lower.items():
                if pl in sl or sl in pl:
                    fuzzy_notes.append(
                        self.t("llm_fuzzy_match", from_=raw.strip(), to=orig)
                    )
                    return orig
            return ""

        # --- Парсим ответ: {group: winner} ---
        applied_winners: dict = {}

        # Парсер 1: pipe "cat | plugin | ..."
        for raw_line in text.splitlines():
            line = raw_line.strip()
            if "|" not in line:
                continue
            parts = [p.strip() for p in line.split("|")]
            if len(parts) < 2:
                continue
            group = find_group(parts[0])
            if not allowed_group(group):
                continue
            plugin = find_plugin(parts[1])
            if plugin and group not in applied_winners:
                applied_winners[group] = plugin

        # Парсер 2: markdown "**cat:** plugin"
        if not applied_winners:
            current_group: Optional[str] = None
            for raw_line in text.splitlines():
                line = raw_line.strip()
                if not line:
                    continue

                m = re.match(
                    r"^\**([A-Za-z_]+)\**[:\s]+\**([^\n*|]+?)\**\s*$",
                    line,
                )
                if m:
                    g = find_group(m.group(1))
                    if not allowed_group(g):
                        continue
                    p = find_plugin(m.group(2))
                    if p and g not in applied_winners:
                        applied_winners[g] = p
                        current_group = None
                        continue

                m = re.match(r"^\**([A-Za-z_]+)\**:\s*$", line)
                if m:
                    g = find_group(m.group(1))
                    current_group = g if allowed_group(g) else None
                    continue

                if current_group:
                    p = find_plugin(line)
                    if p and current_group not in applied_winners:
                        applied_winners[current_group] = p
                        current_group = None

        self.policy_log.append("")
        self.policy_log.append(
            self.t("log_parsed_groups", n=len(applied_winners))
        )
        for g, w in applied_winners.items():
            self.policy_log.append(f"  {g} → {w}")
        for note in fuzzy_notes:
            self.policy_log.append(f"  {note}")
        for note in skipped_notes:
            self.policy_log.append(f"  {note}")

        # Категории конфликтов, на которые модель НЕ ответила: раньше они
        # молча оставались «— не трогать —», пользователь не мог понять,
        # расставлены ли категории вообще (лог 05:39)
        conflicts_now = getattr(self, "_llm_autoselect_conflicts", {}) or {}
        unanswered = [g for g in conflicts_now if g not in applied_winners]
        if unanswered:
            self.policy_log.append(self.t(
                "log_unanswered_cats", names=", ".join(sorted(unanswered))
            ))

        # Идея 15: ответ модели — рекомендация, а не основание менять
        # профиль. Сначала показываем список изменений (текущий победитель
        # → предлагаемый), применяем только после явного подтверждения.
        tree = self.wizard_tree
        changes: list = []
        for i in range(tree.topLevelItemCount()):
            cat = tree.topLevelItem(i)
            cg = str(cat.data(
                0, Qt.ItemDataRole.UserRole if QT6 else Qt.UserRole) or "")
            w = applied_winners.get(cg)
            if not w:
                g = find_group(cat.text(0))
                w = applied_winners.get(g) if g else None
            if not w:
                continue
            cur = "—"
            for j in range(cat.childCount()):
                combo = tree.itemWidget(cat.child(j), 3)
                if isinstance(combo, QComboBox):
                    cur = combo.currentText() or "—"
                    break
            changes.append((cg or cat.text(0), cur, w))
        if changes:
            self.policy_log.append(self.t("log_changes_preview_title"))
            for g, cur, w in changes:
                self.policy_log.append(f"  {g}: {cur} → {w}")
            if not self._confirm_autoselect_changes(changes):
                self.policy_log.append(self.t("log_autoselect_canceled"))
                return

        # --- Применяем к дереву ---
        # категория берётся из data(0), а не из текста: текст меняется
        # вместе с языком интерфейса
        self.policy_log.append("--> applying to tree")
        tree = self.wizard_tree
        tree_groups: list = []
        for i in range(tree.topLevelItemCount()):
            cg = str(tree.topLevelItem(i).data(
                0, Qt.ItemDataRole.UserRole if QT6 else Qt.UserRole) or "")
            if cg and cg not in tree_groups:
                tree_groups.append(cg)

        if not applied_winners:
            self.policy_log.append(self.t("log_no_lines"))
            self.policy_log.append(self.t("log_no_lines_hint"))
            self.policy_log.append(self.t(
                "log_applied_none_detail",
                winners="—",
                tree=", ".join(tree_groups) or "—",
            ))
            return

        applied_count = 0

        for i in range(tree.topLevelItemCount()):
            cat = tree.topLevelItem(i)
            cat_group = str(cat.data(
                0, Qt.ItemDataRole.UserRole if QT6 else Qt.UserRole) or "")

            winner = ""
            if cat_group in applied_winners:
                winner = applied_winners[cat_group]
            else:
                g = find_group(cat.text(0))
                if g and g in applied_winners:
                    winner = applied_winners[g]

            if not winner:
                continue

            for j in range(cat.childCount()):
                child = cat.child(j)
                combo = tree.itemWidget(child, 3)
                if not isinstance(combo, QComboBox):
                    continue

                idx = combo.findData(winner)
                if idx < 0:
                    wl = winner.lower()
                    for k in range(combo.count()):
                        data = combo.itemData(k) or ""
                        if wl in data.lower() or data.lower() in wl:
                            idx = k
                            break

                if idx >= 0:
                    combo.setCurrentIndex(idx)
                    applied_count += 1

        self.policy_log.append("")
        if applied_count:
            self.policy_log.append(self.t("llm_applied", n=applied_count))
            for g, w in applied_winners.items():
                self.policy_log.append(f"  • {g} → {w}")
            self.policy_log.append(self.t("log_check_tree"))
        else:
            self.policy_log.append(self.t("log_applied_none"))
            self.policy_log.append(self.t(
                "log_applied_none_detail",
                winners=", ".join(applied_winners) or "—",
                tree=", ".join(tree_groups) or "—",
            ))

        # «Объяснить выбор» — галочка рядом с LLM-кнопкой: после
        # автовыбора сразу добавляем объяснение победителей в лог
        explain = getattr(self, "explain_choice_check", None)
        if explain is not None and explain.isChecked():
            self.policy_log.append(self.t("log_explain_after_auto"))
            self._wizard_ask_llm()

    def _wizard_after_enrich(self, descriptions) -> None:
        """Callback: описания получены (или пусто). Запускаем LLM."""
        if not isinstance(descriptions, dict):
            descriptions = {}

        selected = getattr(self, "_wizard_pending_selected", []) or []
        lines = getattr(self, "_wizard_pending_lines", []) or []

        self.policy_log.append(self.t("log_enrich_result"))
        for p in selected:
            d = descriptions.get(p, "")
            preview = (d[:120] + "...") if len(d) > 120 else d
            self.policy_log.append(
                f"  {p}: {preview or self.t('no_data')}"
            )

        # Фильтр мусора
        clean: dict = {}
        for p, d in descriptions.items():
            low = (d or "").lower()
            if (
                "duckduckgo" in low
                or "duck.ai" in low
                or "protection. privacy" in low
            ):
                continue
            if len(d or "") < 80:
                continue
            clean[p] = d
        descriptions = clean

        prompt = self.prompt_edit.toPlainText()

        # Путь А — есть описания
        if descriptions:
            desc_block: list = []
            for p in selected:
                d = descriptions.get(p, "").strip()
                if d:
                    desc_block.append(f"  {p}:\n    {d[:400]}")
                else:
                    desc_block.append(
                        llm_prompt("desc_missing", self._lang, plugin=p)
                    )

            question = llm_prompt(
                "explain",
                self._lang,
                desc_block="\n".join(desc_block),
                winners="\n".join(lines),
            )

            self.policy_log.append("")
            self.policy_log.append(self.t("log_send_llm"))
            self.policy_log.append(self.t("log_wait_llm"))

            try:
                llm = self.make_llm()
            except Exception as exc:
                self.operation_error(
                    self.t("operation_failed", err=safe_error(exc))
                )
                return

            self.start_worker(
                lambda: llm.chat(prompt, question, cancel=self._cancel_event),
                self._wizard_show_llm_answer,
            )
            return

        # Путь Б — нет описаний
        self.policy_log.append("")
        self.policy_log.append(self.t("log_no_desc_llm"))
        self.policy_log.append(self.t("log_send_llm"))
        self.policy_log.append(self.t("log_wait_llm"))

        question = llm_prompt(
            "explain_no_desc",
            self._lang,
            plugins=", ".join(selected),
            winners="\n".join(lines),
        )

        try:
            llm = self.make_llm()
        except Exception as exc:
            self.operation_error(
                self.t("operation_failed", err=safe_error(exc))
            )
            return

        self.start_worker(
            lambda: llm.chat(prompt, question, cancel=self._cancel_event),
            self._wizard_show_llm_answer,
        )
        
    def run_profile_probe(self) -> None:
        """Запустить probe-скрипт и разобрать отчёт."""
        xedit = self.xedit.text().strip()

        if not xedit or not Path(xedit).exists():
            self.operation_error(self.t("err_xedit_step3"))
            return

        output_path = _plugin_directory() / "mo2_llm_probe.txt"

        if output_path.exists():
            try:
                output_path.unlink()
            except Exception as exc:
                log_error(f"old probe report not removed: {safe_error(exc)}")

        script_dir = self._policies_folder() / "generated"
        script_path = script_dir / "probe.pas"
        try:
            script_dir.mkdir(parents=True, exist_ok=True)
            script_path.write_text(
                build_probe_script(str(output_path)),
                encoding="utf-8",
            )
        except OSError as exc:
            self.operation_error(self.t("script_failed", err=safe_error(exc)))
            return

        self.policy_log.append(self.t("log_probe_header"))
        self.policy_log.append(self.t("log_probe_script", path=script_path))
        self.policy_log.append(self.t("log_probe_report", path=output_path))
        self.policy_log.append(self.t("log_probe_launch"))
        self.policy_log.append(self.t("log_probe_window_note"))

        args = [
            f"-script:{script_path}",
            "-autoexit",
            "-IKnowWhatImDoing",
            # P0-2: -AllowMasterFilesEdit убран из штатного запуска — скрипт
            # работает только над копией в gPatch и не должен трогать мастеры.
        ]

        try:
            process = self.organizer.startApplication(xedit, args)
        except Exception as exc:
            self.policy_log.append(
                self.t("log_launch_error", err=safe_error(exc))
            )
            return

        if process is None:
            self.policy_log.append(self.t("log_process_none"))
            return

        self._probe_process = process
        self._probe_output_path = output_path
        self.policy_log.append(self.t("log_waiting_report"))
        # 15 минут: как раньше, но таймаут теперь срабатывает и когда файл есть
        self._start_file_wait("probe", output_path, 900,
                              self._on_probe_report_ready, process)
        self._start_probe_spinner()

    @staticmethod
    def _process_exited(process) -> bool:
        """MO2 возвращает QProcess-подобный объект; проверяем мягко."""
        if process is None:
            return False
        is_running = getattr(process, "isRunning", None)
        if callable(is_running):
            try:
                return not bool(is_running())
            except Exception:
                return False
        state = getattr(process, "state", None)
        if callable(state):
            try:
                # QProcess.NotRunning == 0
                return int(state()) == 0
            except Exception:
                return False
        poll = getattr(process, "poll", None)
        if callable(poll):
            try:
                return poll() is not None
            except Exception:
                return False
        return False

    def _start_file_wait(
        self,
        kind: str,
        target: Path,
        timeout_sec: int,
        on_ready: Callable[[Path], None],
        process=None,
    ) -> None:
        """Ожидание файла результата: свежий mtime + стабильный размер."""
        self._wait_state = {
            "kind": kind,
            "target": Path(target),
            "timeout": timeout_sec,
            "on_ready": on_ready,
            "process": process,
            "elapsed": 0,
            "last_size": -1,
            "seen": False,
            "started_at": time.time(),
        }
        if not hasattr(self, "_wait_timer"):
            self._wait_timer = QTimer(self)
            self._wait_timer.setInterval(1000)
            self._wait_timer.timeout.connect(self._tick_file_wait)
        self._wait_timer.start()

    def _stop_file_wait(self) -> None:
        state = getattr(self, "_wait_state", None) or {}
        kind = state.get("kind")
        timer = getattr(self, "_wait_timer", None)
        if timer is not None:
            timer.stop()
        self._wait_state = None
        if kind == "probe":
            self._stop_probe_spinner()

    def _finish_patch_wait(self, is_probe: bool, message: str) -> None:
        """Единая терминальная ветка ожидания: лог + возврат кнопок патча.

        P2-2: раньше кнопки «Сгенерировать/Применить патч» выключались при
        старте ожидания и не включались никогда при таймауте, остановке
        процесса или ошибке stat — UI залипал в полурабочем состоянии.
        Probe-ожидание кнопки не трогало.
        """
        self.policy_log.append(message)
        if not is_probe:
            self._set_patch_buttons(True)

    def _tick_file_wait(self) -> None:
        state = getattr(self, "_wait_state", None)
        if state is None:
            self._stop_file_wait()
            return

        state["elapsed"] += 1
        elapsed = state["elapsed"]
        is_probe = state["kind"] == "probe"

        if elapsed % 15 == 0:
            self.policy_log.append(self.t("log_wait_tick", n=elapsed))

        # общий таймаут проверяется всегда, а не только «файла нет»
        if elapsed > state["timeout"]:
            harvested = False if is_probe else self._harvest_after_stop(state)
            self._stop_file_wait()
            if harvested:
                return
            # P2-2: раньше лог писался, но кнопки патча не возвращались
            self._finish_patch_wait(
                is_probe,
                self.t("probe_timeout" if is_probe else "patch_timeout",
                       n=elapsed),
            )
            return

        if self._process_exited(state.get("process")):
            harvested = False if is_probe else self._harvest_after_stop(state)
            self._stop_file_wait()
            if harvested:
                return
            # P2-2: то же — процесс завершился без результата
            self._finish_patch_wait(
                is_probe,
                self.t("probe_process_exit" if is_probe
                       else "patch_process_exit"),
            )
            return

        target = state["target"]
        if not target.exists():
            return

        try:
            stat = target.stat()
        except OSError as exc:
            # P2-2: ошибка stat тоже терминальна — кнопки не должны залипать
            self._finish_patch_wait(
                is_probe,
                self.t("log_report_read_error", err=safe_error(exc)),
            )
            self._stop_file_wait()
            return

        # файл от прошлойrun'а не считается результатом этой
        if stat.st_mtime < state["started_at"] - 2.0:
            return

        size_now = stat.st_size
        if size_now <= 0:
            return

        if state["seen"] and size_now == state["last_size"]:
            self._stop_file_wait()
            self.policy_log.append(
                self.t("log_report_ready" if is_probe else "log_patch_ready",
                       size=f"{size_now:,}", n=elapsed)
            )
            state["on_ready"](target)
            return

        if not state["seen"]:
            state["seen"] = True
            self.policy_log.append(
                self.t("log_esp_appeared", name=target.name, size=size_now)
            )
        state["last_size"] = size_now

    def _wizard_show_llm_answer(self, answer) -> None:
        if isinstance(answer, dict):
            text = str(answer.get("content", ""))
        else:
            text = str(answer)
        self.policy_log.append("")
        self.policy_log.append(self.t("log_llm_answer"))
        self.policy_log.append(strip_tool_calls(text))
        self.policy_log.append("")
        self.policy_log.append(self.t("llm_explain_note"))

    def _on_probe_report_ready(self, path: Path) -> None:
        """Чтение и разбор отчёта — в Worker, чтобы UI не зависал."""
        self.start_worker(
            lambda: self._read_probe_report(path),
            self._apply_probe_report,
        )

    def _read_probe_report(self, path: Path) -> dict:
        """Pure-чтение отчёта (вызывается из Worker-потока)."""
        from collections import Counter

        raw = path.read_text(encoding="utf-8", errors="replace")

        conflicts: Counter = Counter()
        plugin_sigs: dict = {}
        structured: dict = {}

        for line in raw.splitlines():
            line = line.strip()
            if not line.startswith("C|"):
                continue
            parts = line.split("|")
            if len(parts) != 4:
                continue
            _, sig, pa, pb = parts
            if pa > pb:
                pa, pb = pb, pa
            conflicts[(sig, pa, pb)] += 1
            plugin_sigs.setdefault(pa, set()).add(sig)
            plugin_sigs.setdefault(pb, set()).add(sig)

            structured.setdefault(sig, {})
            structured[sig].setdefault(pa, {})
            structured[sig].setdefault(pb, {})
            structured[sig][pa][pb] = structured[sig][pa].get(pb, 0) + 1
            structured[sig][pb][pa] = structured[sig][pb].get(pa, 0) + 1

        return {
            "raw": raw,
            "conflicts": conflicts,
            "plugin_sigs": plugin_sigs,
            "structured": structured,
        }

    def _apply_probe_report(self, parsed) -> None:
        """Callback: показать результат и обновить дерево."""
        if not isinstance(parsed, dict):
            self.policy_log.append(self.t("probe_empty"))
            return

        raw = parsed.get("raw", "")
        conflicts = parsed.get("conflicts") or {}
        plugin_sigs = parsed.get("plugin_sigs") or {}
        structured = parsed.get("structured") or {}

        self.probe_structured = structured
        self.probe_conflicts = conflicts
        self._probe_stale = False

        # Кэш и статус обновляем ВСЕГДА — в том числе при нуле конфликтов:
        # иначе после «чистого» анализа метка оставалась «Анализ не
        # выполнялся», хотя отчёт разобран (баг живого прогона).
        self._save_probe_cache()
        self._update_probe_status()
        self._wizard_populate_categories()

        self.policy_log.append("")
        self.policy_log.append(self.t("log_report_size", size=f"{len(raw):,}"))
        self.policy_log.append(self.t("log_report_pairs", n=len(conflicts)))

        if not conflicts:
            self.policy_log.append("")
            self.policy_log.append(self.t("probe_no_conflicts"))
            self.policy_log.append(self.t("probe_no_conflicts_note"))
            self.policy_log.append(self.t("probe_file_conflict_note"))
            return

        top = conflicts.most_common(30)

        self.policy_log.append("")
        self.policy_log.append(self.t("probe_table_header"))
        self.policy_log.append("-" * 85)
        for (sig, pa, pb), count in top:
            self.policy_log.append(
                f"{sig:<5} {count:>8}  {pa[:32]:<32}  {pb[:32]:<32}"
            )

        self.policy_log.append("")
        self.policy_log.append(self.t("probe_top_plugins"))
        ranked = sorted(
            plugin_sigs.items(),
            key=lambda kv: -len(kv[1]),
        )[:5]
        for plugin, sigs in ranked:
            self.policy_log.append(
                self.t("probe_plugin_line", plugin=plugin, n=len(sigs),
                       sigs=", ".join(sorted(sigs)))
            )

    # ----------------------------- MO2 helpers -----------------------------

    def active_mods(self) -> list:
        result = []
        try:
            mod_list = self.organizer.modList()
            mods = mod_list.allModsByProfilePriority()
            for mod in mods:
                name = str(mod)
                try:
                    state = mod_list.state(name)
                    if _is_mod_active(state):
                        result.append(name)
                except Exception:
                    result.append(name)
        except Exception as exc:
            log_error(f"failed to list mods: {safe_error(exc)}")
        return result

    @staticmethod
    def _active_state() -> int:
        """PluginState.active (== 2 в MO2 2.x, проверено зондом probe4).

        IPluginList.STATE_ACTIVE в Python API НЕТ — старый код читал
        отсутствующую константу и получал фолбэк 4, который никогда не
        совпадал с реальным active (2). Теперь — enum-член или 2.
        """
        ps = getattr(mobase, "PluginState", None) if mobase is not None else None
        if ps is not None:
            for attr in ("ACTIVE", "active"):
                value = getattr(ps, attr, None)
                if value is not None:
                    try:
                        return int(value)
                    except Exception:
                        pass
        return 2

    def active_plugins(self) -> list:
        """Только активные плагины (PluginState.active).

        pluginNames() отдаёт ВСЕ плагины, поэтому раньше в контекст LLM
        попадали отключённые (isActive() отсутствует в API, а state()==4
        никогда не совпадало с реальным active==2). Фильтр — state(name) ==
        PluginState.active (паттерн installer_wizard). Если состояние плагина
        прочитать не удалось — оставляем его (как раньше), чтобы не терять
        весь список из-за одного сбоя.
        """
        result = []
        try:
            plugins = self.organizer.pluginList()
            try:
                iterable = plugins.pluginNames()
            except Exception:
                iterable = plugins
            for plugin in iterable:
                name = str(plugin)
                try:
                    state = plugins.state(name)
                except Exception:
                    result.append(name)
                    continue
                if _is_plugin_active(state):
                    result.append(name)
        except Exception as exc:
            log_error(f"failed to read plugin list: {safe_error(exc)}")
        return result
        
    def _build_enriched_context(
        self, user_question: str, cancel: Optional[threading.Event] = None
    ) -> str:
        """Обогащённый контекст с точными именами и конфликтами."""
        parts: list = []

        # 1. Активные плагины — с явным указанием расширений
        # Список ограничиваем: 300+ имён в каждом запросе раздувают контекст
        # и упираются в max_tokens.
        ctx_cap = 120

        def add_list(header: str, items: list) -> None:
            parts.append(header)
            parts.extend(f"- {x}" for x in items[:ctx_cap])
            if len(items) > ctx_cap:
                parts.append(self.t("context_more_items", n=len(items) - ctx_cap))
            parts.append("")

        try:
            mods = self.active_mods()
            add_list(f"ACTIVE MODS (installed mods, {len(mods)} total):", mods)
        except Exception as exc:
            log_error(f"active_mods in context: {safe_error(exc)}")
        plugins = self.active_plugins()
        esp_count = sum(1 for p in plugins if p.lower().endswith(".esp"))
        esm_count = sum(1 for p in plugins if p.lower().endswith(".esm"))
        esl_count = sum(1 for p in plugins if p.lower().endswith(".esl"))
        # P2-4: light-счётчик из заголовка плагина (isLightFlagged), а не из
        # расширения; если API недоступен — не показываем его вообще.
        light_count = None
        try:
            pl = self.organizer.pluginList()
            light_count = sum(
                1 for p in plugins if _plugin_light_flag(pl, p)[0]
            )
        except Exception:
            pass

        parts.append(
            "ACTIVE PLUGINS (EXACT NAMES — do NOT change extensions):"
        )
        counts = (
            f"File type counts: .esp={esp_count}, .esm={esm_count}, "
            f".esl={esl_count} (by extension), total={len(plugins)}"
        )
        if light_count is not None:
            counts += f", light_flagged={light_count} (from plugin headers)"
        parts.append(counts)
        parts.append(
            "IMPORTANT: .esm are master files, .esp are regular plugins, "
            ".esl are light plugins by extension. Light status comes from "
            "the plugin's header flag, NOT the extension: an .esp can be "
            "light (ESPFE). Use EXACTLY the extensions shown below."
        )
        add_list("ACTIVE PLUGINS:", plugins)

        # 2. Реальные конфликты из probe — ТОЛЬКО если вопрос про конфликты
        q_lower = user_question.lower()
        conflict_keywords = (
            "конфликт", "conflict", "победител", "winner",
            "пересечен", "пересека", "совместим", "compat",
            "load order", "порядок загрузки",
        )
        needs_conflicts = any(kw in q_lower for kw in conflict_keywords)

        probe = getattr(self, "probe_conflicts", None)
        # P1-11: устаревшие конфликты (другой load order/профиль) не даём LLM
        probe_stale = bool(getattr(self, "_probe_stale", False))
        if needs_conflicts and probe and not probe_stale:
            top = probe.most_common(30)
            parts.append("CONFIRMED CONFLICTS (from xEdit probe):")
            for (sig, pa, pb), cnt in top:
                parts.append(f"- {sig}  {pa}  ↔  {pb}  ({cnt} records)")
            parts.append("")
        elif needs_conflicts and not probe and not probe_stale:
            parts.append(
                "CONFIRMED CONFLICTS: " + self.t("ctx_no_conflicts")
            )
            parts.append("")
        # Иначе — не добавляем блок конфликтов вообще

        # 4. Явные правила для модели
        parts.append("=== CRITICAL RULES ===")
        for rule in LLM_PROMPTS[self._lang]["rules"]:
            parts.append(rule)
        parts.append("======================")

        if cancel is not None and cancel.is_set():
            return "\n".join(parts)

        return "\n".join(parts)       
        
    def _clean_plugin_name_for_search(self, plugin: str) -> str:
        """Преобразовать имя плагина в поисковый запрос."""
        name = plugin
        for ext in (".esp", ".esm", ".esl"):
            if name.lower().endswith(ext):
                name = name[:-len(ext)]
        # Убрать версии вида -12345-1-0 в конце
        name = re.sub(r"-\d+(-\d+)*$", "", name)
        # Разделители → пробелы
        name = name.replace("_", " ").replace(".", " ")
        return name.strip()

    def _nexus_domain(self) -> str:
        """Домен игры в Nexus.

        IOrganizer.gameName() НЕ существует (probe5) — старый код всегда ловил
        AttributeError и молча отдавал дефолт Skyrim SE. Правильный источник —
        managedGame().gameNexusName() (IPluginGame), затем gameName(); затем
        таблица известных имён; откат — Skyrim SE.
        """
        raw = ""
        game = None
        try:
            if self.organizer is not None:
                game = self.organizer.managedGame()
        except Exception:
            game = None
        if game is not None:
            for method in ("gameNexusName", "gameName"):
                try:
                    raw = str(getattr(game, method)() or "")
                except Exception:
                    raw = ""
                if raw:
                    break
        raw_lower = raw.strip().lower()
        known = {
            "skyrimse": "skyrimspecialedition",
            "skyrim ae": "skyrimspecialedition",
            "skyrim special edition": "skyrimspecialedition",
            "skyrim special edition (ae)": "skyrimspecialedition",
            "skyrim": "skyrim",
            "fallout4": "fallout4",
            "fallout 4": "fallout4",
            "starfield": "starfield",
            "oblivion": "oblivion",
            "morrowind": "morrowind",
        }
        if raw_lower in known:
            return known[raw_lower]
        name = re.sub(r"[^a-z0-9]", "", raw_lower)
        if name in known:
            return known[name]
        if name:
            # gameNexusName() уже является доменом Nexus (например
            # "skyrimspecialedition") — используем как есть.
            return name
        return "skyrimspecialedition"

    def _nexus_mod_id_from_search(self, base: str) -> str:
        """mod_id для Nexus API из поиска DuckDuckGo без чтения HTML.

        Cloudflare блокирует HTML-чтение nexusmods.com (403), но API
        (mod_info) работает — тот же каскад, что и у chat-агента. Поиск
        отдаёт URL; берём первый nexusmods.com-URL с /mods/<id> в пути,
        страницы игры (/games/...) пропускаем.
        """
        # хвост вида "12345 1 0" (версия после замены дефисов) убираем
        query = re.sub(r"(?:\s\d+)+$", "", base).strip() or base
        try:
            hits = WebTools.search(f"{query} Skyrim mod nexus", limit=10)
        except Exception as exc:
            log_error(f"Nexus search: {safe_error(exc)}")
            return ""
        for hit in hits or []:
            if not isinstance(hit, dict):
                continue
            real_url = unwrap_ddg_url(hit.get("url", ""))
            if "nexusmods.com" not in real_url.lower():
                continue
            m = re.search(r"/mods/(\d+)", real_url)
            if m:
                return m.group(1)
        return ""

    @staticmethod
    def _pick_nexus_candidate(hits: list, base: str) -> Optional[dict]:
        """Лучший кандидат GraphQL-поиска под имя плагина.

        Очки: пересечение слов (тот же нормлайзер, что у кэша Nexus)
        плюс бонус за точное/вложенное совпадение имени; затем штраф
        _nexus_demote за патчи/переводы; при равенстве побеждает больший
        downloads, затем endorsements.
        """
        if not hits:
            return None
        needle = NexusBridge._normalize_for_match(base)
        best = None
        best_key = None
        for item in hits:
            if not isinstance(item, dict) or not item.get("mod_id"):
                continue
            name_words = NexusBridge._normalize_for_match(
                str(item.get("name") or "")
            )
            if not name_words:
                continue
            score = len(needle & name_words) / max(len(needle), 1)
            name_l = str(item.get("name") or "").lower()
            base_l = base.lower()
            if score <= 0.0:
                # Общих слов нет: кандидат всё ещё может быть «нашим»
                # модом только через вхождение подстроки или полное
                # покрытие слов имени плагина в названии. Иначе — чужой
                # мод, и его описание только сбило бы модель (лог 07:32).
                if not (base_l and base_l in name_l):
                    if not all(w in name_l for w in needle if len(w) >= 4):
                        continue
            if name_l == base_l:
                score += 1.0
            elif base_l and base_l in name_l:
                score += 0.5
            key = (
                round(score, 3),
                -MainDialog._nexus_demote(item, base),
                int(item.get("downloads") or 0),
                int(item.get("endorsements") or 0),
            )
            if best is None or key > best_key:
                best = item
                best_key = key
        return best

    # языковые метки в имени мода: переводчик, а не оригинал
    _NEXUS_LANG_WORDS = (
        "translation", "russian", "spanish", "deutsch", "german", "french",
        "chs", "polish", "italian", "japanese", "korean", "portugu",
        "brasil", "ru",
    )

    @staticmethod
    def _nexus_demote(item: dict, base: str) -> int:
        """Штраф за кандидата-«поликлинику» вокруг имени плагина.

        Лог 13:26: stem sorcery с сортировкой по downloads поднимал
        «Path of Sorcery - Assorted Patches» (4.5 млн загрузок, категория
        Patches) выше оригинала «Path of Sorcery - Magic Perk Overhaul»
        (1.3 млн, Overhauls). Категория Patches/Bug Fixes или языковая
        метка в имени означают патч/перевод, а не оригинал мода: при
        равных очках совпадения имён такой кандидат проигрывает. Если сам
        плагин — патч или перевод (метка в базе), штрафы не применяются.
        """
        name_l = str(item.get("name") or "").lower()
        cat_l = str(item.get("category_name") or "").lower()
        base_l = base.lower()
        demote = 0
        base_patchy = "patch" in base_l or "compat" in base_l
        if not base_patchy and (
                "patch" in cat_l or "bug fix" in cat_l or "patch" in name_l):
            demote += 1
        base_words = set(re.findall(r"[a-zа-яё0-9]+", base_l))
        if not (base_words & set(MainDialog._NEXUS_LANG_WORDS)):
            words = set(re.findall(r"[a-zа-яё0-9]+", name_l))
            if words & set(MainDialog._NEXUS_LANG_WORDS):
                demote += 1
        return demote

    @staticmethod
    def _name_matches(mod_name: str, base: str) -> bool:
        """Похоже ли имя мода Nexus на имя плагина-основы.

        Тот же нормлайзер и те же критерии, что у _pick_nexus_candidate:
        доля общих слов строго > 0.5 (одно общее слово больше не считается
        совпадением: «Mysticism Magic» против «Path of Sorcery - Magic Perk
        Overhaul», лог 13:51), вхождение подстроки в любую сторону или
        полное покрытие значимых слов базы в имени. Защита от подстановки
        чужого описания: web-fallback берёт ПЕРвый nexusmods-URL из DDG,
        и он не обязательно про наш мод (лог 07:32: pathOfSorcery получил
        описание другого мода, и LLM «не понял», что это за мод).
        """
        needle = NexusBridge._normalize_for_match(base)
        words = NexusBridge._normalize_for_match(mod_name)
        if not needle or not words:
            return False
        if len(needle & words) / max(len(needle), 1) > 0.5:
            return True
        name_l = mod_name.lower()
        base_l = base.lower()
        if base_l and (base_l in name_l or name_l in base_l):
            return True
        return all(w in name_l for w in needle if len(w) >= 4)

    def _nexus_gql_search(self, api, domain: str, base: str,
                          plugin: str) -> list:
        """GraphQL-поиск с деградацией по токенам имени.

        Имя esp ("MysticismMagic") почти никогда не встречается в названии
        мода ("Mysticism - A Magic Overhaul") целиком, а стем-поиск живёт
        на одном токене — поиск по целой строке даёт 0 узлов при HTTP 200.
        Поэтому: сначала цельная строка, затем самые длинные значимые
        токены; на каждый attempt search сам проходит каскад форм
        (стем → точное имя). Ранний выход по первому непустому attempt'у
        убран (лог 13:26): стем фразы «Mysticism Magic» отдавал один
        MX24 Mystic Magic Armor и глушил токен-поиск, где лежит оригинал.
        Все непустые ответы объединяем без дублей по mod_id, а выбор
        делает _pick_nexus_candidate по совпадению имён.
        """
        attempts = [base.strip()]
        stop = {"the", "of", "and", "for", "with", "from", "that", "this",
                "your", "our", "new", "old"}
        words = [w for w in re.findall(r"[A-Za-z0-9]+", base)
                 if w.lower() not in stop and len(w) >= 4]
        for word in sorted(words, key=len, reverse=True)[:2]:
            if word.lower() not in [a.lower() for a in attempts]:
                attempts.append(word)
        merged: list = []
        seen = set()
        for attempt in attempts:
            try:
                hits = api.search(domain, attempt, count=10) or []
            except Exception as exc:
                hits = []
                log_error(
                    f"Nexus gql {plugin} '{attempt}': {safe_error(exc)}"
                )
            self.policy_log.append(
                self.t("log_nexus_gql", n=len(hits), q=attempt)
            )
            for hit in hits:
                if not isinstance(hit, dict) or not hit.get("mod_id"):
                    continue
                mid = str(hit["mod_id"])
                if mid in seen:
                    continue
                seen.add(mid)
                merged.append(hit)
        return merged

    def _remember_nexus_entry(self, bridge, game: str, mod_id,
                              title: str, summary: str,
                              name: str = "") -> None:
        """Сохранить результат API в кэш описаний: следующий прогон не
        тратит запросы и не зависит от сети.

        name — истинное имя мода с Nexus (отличается от title-базы):
        по нему кэш проверяется на самолечении при чтении (лог 08:00:
        в кэш попал чужой summary под заголовком-базой)."""
        if bridge is None or not summary:
            return
        try:
            with bridge.lock:
                key = f"{game}:{mod_id}"
                entry = dict(bridge.cache.get(key) or {})
                entry.update({
                    "game": game,
                    "mod_id": str(mod_id),
                    "title": title,
                    "name": name or title,
                    "summary": summary,
                    "source": "api",
                })
                if len(bridge.cache) >= _BRIDGE_MAX_CACHE_ENTRIES:
                    bridge.cache.pop(next(iter(bridge.cache), None), None)
                bridge.cache[key] = entry
                bridge._save_cache()
        except Exception as exc:
            log_error(f"Nexus cache remember: {safe_error(exc)}")

    def _snapshot_nexus(self) -> None:
        """Снимок ключа/приложения Nexus в главном потоке: Worker не трогает
        виджеты, а сетевой каскад работает на значениях."""
        self._nexus_key_snapshot = (
            self.nexus_key.text().strip() if hasattr(self, "nexus_key") else ""
        )
        self._nexus_app_snapshot = (
            self.nexus_app.text().strip() if hasattr(self, "nexus_app") else PLUGIN_NAME
        )

    def _fetch_nexus_descriptions(self, plugins: list,
                                  cancel: Optional[threading.Event] = None) -> dict:
        """Nexus: сначала кэш описаний, потом API по mod_id."""
        result: dict = {}

        bridge = getattr(self.plugin, "bridge", None)
        if bridge is None:
            self.policy_log.append(self.t("log_cache_unavailable"))
            return result

        # виджеты читаются только в главном потоке (_snapshot_nexus);
        # здесь — только снимок, никакого обращения к QLineEdit из Worker
        nexus_key = getattr(self, "_nexus_key_snapshot", "")
        if not nexus_key:
            self.policy_log.append(self.t("log_nexus_no_key"))
            return result

        api = None
        if nexus_key:
            app_name = getattr(self, "_nexus_app_snapshot", PLUGIN_NAME)
            try:
                api = NexusAPI(nexus_key, app_name)
            except Exception as exc:
                log_error(f"Nexus init: {safe_error(exc)}")

        domain = self._nexus_domain()
        # проба форм фильтра GraphQL: отчёт виден в policy-логе, чтобы
        # «0 nodes» больше не оставался без объяснения (лог 08:17)
        if api:
            try:
                api.probe(domain)
                for line in getattr(api, "_probe_report", []) or []:
                    self.policy_log.append("  [Nexus] probe: " + line)
            except Exception:
                pass
        cache_size = len(getattr(bridge, "cache", {}) or {})
        self.policy_log.append(self.t("log_cache_size", n=cache_size))
        # Идея 11b: негативный кэш промахов (in-memory, TTL 24 ч) —
        # плагин, для которого прошлый прогон уже ходил в API и не
        # нашёл описания, не расходуя запросы повторно.
        if not hasattr(self, "_miss_cache"):
            self._miss_cache: dict = {}
        # один мод не описывает два плагина: второй раз тот же summary
        # только путает LLM (лог 13:51 — «описания идентичны (дубликат)»)
        used_ids: set = set()
        # Диагностика: список названий в кэше
        if bridge and cache_size > 0 and cache_size <= 10:
            try:
                titles = [
                    (item.get("title") or "?")[:50]
                    for item in bridge.cache.values()
                ]
                self.policy_log.append(self.t("log_cache_list"))
                for index, title in enumerate(titles, 1):
                    self.policy_log.append(
                        "       • " + self.t("log_cache_entry", index=index,
                                             title=title)
                    )
            except Exception:
                pass        

        for plugin in plugins:
            # P1-7: отмена между плагинами — worker освобождается сразу,
            # не дожидаясь окончания цикла обогащения
            _check_cancel(cancel)
            try:
                # Имя плагина без расширения
                base = plugin
                for ext in (".esp", ".esm", ".esl"):
                    if base.lower().endswith(ext):
                        base = base[:-len(ext)]
                        break
                base = re.sub(r"([a-z])([A-Z])", r"\1 \2", base)
                base = base.replace("_", " ").replace("-", " ")
                base = re.sub(r"\s+", " ", base).strip()
                # ключ негативного кэша: домен + нормализованное имя
                miss_key = f"{domain}|{base.lower()}"

                self.policy_log.append(self.t("log_cache_search", query=base))

                # 1. Прямое совпадение по кэшу
                entry = bridge.find_by_title(base) if bridge else None

                # 1b. Самолечение кэша: запись могла остаться от старого
                # прогона, где web-fallback подставил чужой mod_id, а title
                # записался базой плагина (лог 08:00: nexus_cache.json хранил
                # summary perk-мода 6660 под заголовком «Path Of Sorcery»,
                # и каждый прогон каскад молча кормил LLM чужим описанием).
                # Сверяем истинное имя мода из mod_info с именем плагина;
                # при несовпадении выбрасываем запись и идём в API заново.
                if entry and entry.get("mod_id") and api:
                    try:
                        info = api.mod_info(domain, entry["mod_id"])
                        true_name = str(info.get("name") or "").strip()
                        if true_name and not self._name_matches(
                                true_name, base):
                            self.policy_log.append(self.t(
                                "log_cache_entry_mismatch",
                                name=true_name[:60], base=base,
                            ))
                            try:
                                with bridge.lock:
                                    bridge.cache.pop(
                                        f"{domain}:{entry['mod_id']}", None)
                                    bridge._save_cache()
                            except Exception:
                                pass
                            entry = None
                        elif true_name:
                            entry = dict(entry)
                            entry.setdefault("name", true_name)
                    except Exception:
                        pass  # сеть недоступна — доверяем кэшу как раньше

                # 1c. Этот мод уже описывает другой плагин: кэш пропускаем
                if entry and str(entry.get("mod_id") or "") in used_ids:
                    self.policy_log.append(self.t(
                        "log_cache_dup", id=str(entry.get("mod_id"))))
                    entry = None

                # 2. Если в кэше нашлось — используем mod_id
                if entry:
                    self.policy_log.append(
                        self.t("log_cache_hit", title=entry.get("title", "?"),
                               id=entry.get("mod_id"))
                    )

                    # если API уже сохранил summary в кэш — не тратим запрос
                    summary = str(entry.get("summary") or "").strip()
                    if summary:
                        self.policy_log.append(
                            self.t("log_cache_summary_hit", n=len(summary))
                        )
                    # иначе пытаемся получить summary через mod_info
                    if not summary and api and entry.get("mod_id"):
                        try:
                            info = api.mod_info(domain, entry["mod_id"])
                            summary = str(
                                info.get("summary") or
                                info.get("description") or ""
                            ).strip()
                            if summary:
                                self.policy_log.append(
                                    self.t("log_mod_info_ok", n=len(summary))
                                )
                            else:
                                self.policy_log.append(self.t("log_mod_info_empty"))
                        except Exception as exc:
                            self.policy_log.append(
                                self.t("log_mod_info_err", err=safe_error(exc))
                            )

                    # Если summary нет — синтезируем из bridge-данных
                    if not summary:
                        parts = []
                        if entry.get("title"):
                            parts.append(f"{self.t('data_title')}: {entry['title']}")
                        if entry.get("author"):
                            parts.append(f"{self.t('data_author')}: {entry['author']}")
                        if entry.get("category"):
                            parts.append(f"{self.t('data_category')}: {entry['category']}")
                        if entry.get("tags"):
                            parts.append(
                                f"{self.t('data_tags')}: {', '.join(entry['tags'][:8])}"
                            )
                        summary = " | ".join(parts)

                    if summary:
                        result[plugin] = summary
                        self._miss_cache.pop(miss_key, None)
                        if str(entry.get("mod_id") or ""):
                            used_ids.add(str(entry["mod_id"]))
                        self.policy_log.append(
                            self.t("log_result_chars", n=len(summary))
                        )
                    continue

                # 2b. Идея 11b: негативный кэш промахов — прошлый прогон
                #    уже проверял это имя в API и ничего не нашёл; не
                #    тратим GraphQL/web-запросы в течение TTL.
                miss_until = float(self._miss_cache.get(miss_key, 0.0))
                if miss_until > time.time():
                    self.policy_log.append(self.t("log_miss_cached"))
                    continue

                # 3. В кэше нет — идём в API напрямую, без браузерного
                #    расширения: Nexus GraphQL v2 ищет mod_id по имени,
                #    затем mod_info → summary. Поиск DuckDuckGo — только
                #    запасной путь, если GraphQL вернул ошибку или 0 узлов.
                self.policy_log.append(self.t("log_not_in_cache"))

                if api:
                    mod_id = ""
                    best: Optional[dict] = None
                    hits = self._nexus_gql_search(api, domain, base, plugin)
                    best = self._pick_nexus_candidate(hits, base)
                    if best and best.get("mod_id"):
                        mod_id = str(best["mod_id"])
                        self.policy_log.append(
                            self.t("log_nexus_gql_hit", id=mod_id,
                                   name=str(best.get("name") or "?")[:60])
                        )
                    else:
                        self.policy_log.append(self.t("log_nexus_gql_miss"))
                        err = str(getattr(api, "_last_error", "") or "")
                        if err:
                            self.policy_log.append(
                                self.t("log_nexus_gql_err", err=err[:200])
                            )
                        mod_id = self._nexus_mod_id_from_search(base)
                    if mod_id and mod_id in used_ids:
                        # GraphQL снова предложил тот же мод, что уже описан
                        self.policy_log.append(self.t("log_pick_dup", id=mod_id))
                        continue
                    if mod_id:
                        try:
                            info = api.mod_info(domain, mod_id)
                            mod_name = str(info.get("name") or "").strip()
                            if mod_name and not self._name_matches(
                                    mod_name, base):
                                # mod_id пришёл из web-fallback (первый
                                # URL в DDG) или GraphQL-кандидат без
                                # общих слов: это чужой мод. Его описание
                                # только запутает LLM — отклоняем и не
                                # кэшируем (лог 07:32).
                                self.policy_log.append(
                                    self.t(
                                        "log_web_name_mismatch",
                                        name=mod_name[:60], base=base,
                                    )
                                )
                                continue
                            summary = str(
                                info.get("summary") or
                                info.get("description") or ""
                            ).strip()
                            if summary:
                                self.policy_log.append(
                                    self.t("log_mod_info_ok", n=len(summary))
                                )
                                result[plugin] = summary
                                used_ids.add(mod_id)
                                self._miss_cache.pop(miss_key, None)
                                self.policy_log.append(
                                    self.t("log_result_chars", n=len(summary))
                                )
                                self._remember_nexus_entry(
                                    bridge, domain, mod_id,
                                    str((best or {}).get("name") or base),
                                    summary, name=mod_name,
                                )
                                continue
                            self.policy_log.append(self.t("log_mod_info_empty"))
                            self._miss_cache[miss_key] = (
                                time.time() + _MISS_TTL_SECONDS
                            )
                            self.policy_log.append(self.t("log_miss_recorded"))
                        except Exception as exc:
                            self.policy_log.append(
                                self.t("log_mod_info_err", err=safe_error(exc))
                            )
                    else:
                        self.policy_log.append(self.t("log_nexus_search_miss"))
                        self._miss_cache[miss_key] = (
                            time.time() + _MISS_TTL_SECONDS
                        )
                        self.policy_log.append(self.t("log_miss_recorded"))

            except Exception as exc:
                log_error(f"Nexus bridge {plugin}: {safe_error(exc)}")
                self.policy_log.append(self.t("log_line_error", err=safe_error(exc)))
                continue

        return result

    def _fetch_web_descriptions(self, plugins: list) -> dict:
        """Получить описания модов через DuckDuckGo."""
        result: dict = {}

        junk_domains = (
            "duckduckgo.com",
            "google.com",
            "bing.com",
            "yahoo.com",
            "yandex.",
            "search.brave.com",
            "ecosia.org",
            "startpage.com",
        )
        junk_markers = (
            "protection. privacy",
            "duck.ai",
            "search engine",
            "search the web",
            "privacy, simplified",
        )

        for plugin in plugins:
            try:
                clean_name = self._clean_plugin_name_for_search(plugin)
                query = f"{clean_name} Skyrim mod nexus"

                if self._cancel_event is not None and self._cancel_event.is_set():
                    break

                self.policy_log.append(self.t("log_web_query", query=query))

                hits = WebTools.search(query, limit=10)
                self.policy_log.append(self.t("log_web_hits", n=len(hits)))

                if not hits:
                    self.policy_log.append(self.t("log_web_empty"))
                    continue

                resolved: list = []
                for h in hits:
                    raw_url = h.get("url", "")
                    real_url = unwrap_ddg_url(raw_url)
                    resolved.append({
                        "title": h.get("title", ""),
                        "url": real_url,
                    })

                clean_hits = []
                for h in resolved:
                    url_lower = h["url"].lower()
                    if not url_lower.startswith(("http://", "https://")):
                        continue
                    if any(d in url_lower for d in junk_domains):
                        continue
                    clean_hits.append(h)

                self.policy_log.append(
                    self.t("log_domain_filter", n=len(clean_hits))
                )

                if not clean_hits:
                    continue

                best = None
                for h in clean_hits:
                    if "nexusmods.com" in h["url"].lower():
                        best = h
                        break
                if best is None:
                    best = clean_hits[0]

                self.policy_log.append(self.t("log_web_pick", url=best["url"][:80]))

                text = ""
                try:
                    text = WebTools.read_page(best["url"], max_len=2000) or ""
                except Exception as exc:
                    self.policy_log.append(
                        self.t("log_web_read_error", err=safe_error(exc))
                    )

                text = text.strip()
                lower = text.lower()

                if text and not any(m in lower for m in junk_markers):
                    if len(text) >= 100:
                        result[plugin] = text
                        self.policy_log.append(
                            self.t("log_web_read_ok", n=len(text))
                        )
                        continue

                title = (best.get("title") or "").strip()
                title = re.sub(r"^DuckDuckGo\s*[—–-]\s*", "", title)
                if title and len(title) > 10:
                    result[plugin] = self.t(
                        "log_source_line", title=title, url=best["url"]
                    )
                    self.policy_log.append(
                        self.t("log_web_fallback", title=title[:60])
                    )

            except Exception as exc:
                log_error(f"Web search {plugin}: {safe_error(exc)}")
                self.policy_log.append(self.t("log_line_error", err=safe_error(exc)))
                continue

        return result

    def _gather_mod_descriptions(self, plugins: list) -> dict:
        """Каскад: Nexus → Web. Результаты кэшируются.

        Кэш читается из Worker-потока и из main (статусы), поэтому
        все обращения под замком.
        """
        if not hasattr(self, "_desc_cache"):
            self._desc_cache: dict = {}
            self._desc_lock = threading.Lock()

        result: dict = {}
        missing: list = []
        cache_hit = 0

        with self._desc_lock:
            for plugin in plugins:
                if plugin in self._desc_cache:
                    result[plugin] = self._desc_cache[plugin]
                    cache_hit += 1
                else:
                    missing.append(plugin)

        # --- Уровень 0: встроенные описания официальных мастеров/DLC ---
        # (лог MO2 05:18: DDG за капчей, bridge-кэш пуст — для Skyrim.esm /
        # Dawnguard.esm и других официальных мастеров автовыбор не должен
        # зависеть от сети; описание фактическое, правило 3 соблюдается)
        lang = getattr(self, "_lang", "ru") or "ru"
        known_hit = 0
        with self._desc_lock:
            for plugin in missing:
                base = re.sub(r"\.(esp|esm|esl)$", "", plugin,
                              flags=re.I).lower()
                entry = KNOWN_PLUGIN_DESCRIPTIONS.get(base)
                if entry:
                    text = entry[0] if lang == "ru" else entry[1]
                    result[plugin] = text
                    self._desc_cache[plugin] = text
                    known_hit += 1
        if known_hit:
            self.policy_log.append(self.t("log_known_desc", n=known_hit))
            missing = [p for p in missing if p not in result]
        # Явная строка, почему каскад Nexus/Web молчит: без неё отсутствие
        # поиска выглядело пропуском фазы (лог MO2 06:20, выбор = мастера).
        if not missing and (cache_hit or known_hit):
            self.policy_log.append(self.t("log_desc_search_skipped"))

        # --- Уровень 1: Nexus ---
        nexus_hit = 0
        if missing:
            if self._cancel_event is not None and self._cancel_event.is_set():
                return result
            self.policy_log.append("")
            self.policy_log.append(self.t("log_nexus_section"))
            nexus_data = {}
            try:
                nexus_data = self._fetch_nexus_descriptions(
                    missing, cancel=self._cancel_event
                )
            except InterruptedError:
                # P1-7: отмена — тихо выходим, не логируем как ошибку
                return result
            except Exception as exc:
                log_error(f"Nexus block failed: {safe_error(exc)}")
                self.policy_log.append(self.t("log_nexus_err", err=safe_error(exc)))

            with self._desc_lock:
                for p, d in nexus_data.items():
                    if d:
                        self._desc_cache[p] = d
                        result[p] = d
                        nexus_hit += 1

            missing = [p for p in missing if p not in result]

        # --- Уровень 2: Web ---
        web_hit = 0
        if missing:
            if self._cancel_event is not None and self._cancel_event.is_set():
                return result
            self.policy_log.append("")
            self.policy_log.append(self.t("log_web_section"))
            web_data = {}
            try:
                web_data = self._fetch_web_descriptions(missing)
            except Exception as exc:
                log_error(f"Web block failed: {safe_error(exc)}")
                self.policy_log.append(self.t("log_web_err", err=safe_error(exc)))

            with self._desc_lock:
                for p, d in web_data.items():
                    if d:
                        self._desc_cache[p] = d
                        result[p] = d
                        web_hit += 1

        # --- Сводка источников: видно, проводился ли поиск вообще ---
        # (лог MO2 05:39: пользователь не видел ни секции Nexus/Web и
        # предположил, что поиск не проводился; теперь источник каждого
        # описания виден в логе явно)
        missing_final = [p for p in plugins if p not in result]
        self.policy_log.append(self.t(
            "log_desc_summary",
            cache=cache_hit,
            known=known_hit,
            nexus=nexus_hit,
            web=web_hit,
            missing=len(missing_final),
        ))
        if missing_final:
            self.policy_log.append(self.t(
                "log_desc_missing_list",
                names=", ".join(missing_final),
            ))

        return result

    # ----------------------------- operations ------------------------------

    def start_worker(
        self,
        function: Callable[[], Any],
        callback: Callable[[Any], None],
        on_error: Optional[Callable[[str], None]] = None,
    ) -> None:
        """on_error — свой обработчик (например статус-индикатор вместо
        QMessageBox; раньше test_nexus вешал второй обработчик поверх
        operation_error и пользователь получал две ошибки)."""
        if self.worker and self.worker.isRunning():
            QMessageBox.warning(self, PLUGIN_NAME, self.t("err_worker_busy"))
            return

        holder = threading.Event()
        self._cancel_event = holder

        self.worker = Worker(function)
        self.worker.cancel_event = holder
        # Только связные методы плагина:receiver-объект живёт в GUI-потоке,
        # и Qt доставляет сигнал туда (queued). Обычная функция/лямбда
        # давала прямое соединение, колбэк исполнялся в потоке воркера и
        # трогал виджеты вне GUI-потока — комбобокс автовыбора не менялся,
        # исключение Qt уходило в stderr мимо mo2_llm.log (лог обрывался
        # на строке перед применением к дереву).
        self._worker_callback = callback
        self._worker_on_error = on_error or self.operation_error
        self.worker.finished.connect(self._on_worker_finished)
        self.worker.error.connect(self._on_worker_error)
        self.worker.cancelled.connect(self._on_worker_cancelled)

        self.progress.setVisible(True)
        self.cancel_btn.setEnabled(True)
        self._worker_state = "running"
        self._render_worker_status()
        self.worker.start()

    def _on_worker_finished(self, result) -> None:
        """Слот в GUI-потоке: завершает прогресс и зовёт колбэк."""
        self.worker_finished()
        cb = self._worker_callback
        self._worker_callback = None
        self._worker_on_error = None
        if cb is not None:
            cb(result)

    def _on_worker_error(self, message) -> None:
        self.worker_finished()
        handler = self._worker_on_error
        self._worker_callback = None
        self._worker_on_error = None
        if handler is not None:
            handler(message)

    def _on_worker_cancelled(self) -> None:
        self.worker_cancelled()
        self._worker_callback = None
        self._worker_on_error = None

    def cancel_worker(self) -> None:
        if self.worker:
            self.worker.cancel()
            self._worker_state = "cancelled"
            self._render_worker_status()

    def worker_cancelled(self) -> None:
        self.progress.setVisible(False)
        self.cancel_btn.setEnabled(False)
        self._worker_state = "cancelled"
        self._render_worker_status()
        self.policy_log.append(self.t("cancelled_hint"))

    def worker_finished(self) -> None:
        self.progress.setVisible(False)
        self.cancel_btn.setEnabled(False)
        self._worker_state = "done"
        self._render_worker_status()

    def operation_error(self, message: str) -> None:
        self.chat_output.append(
            f'<span style="color:#cc3333"><b>{html.escape(self.t("err_prefix"))}: </b>'
            f'{html.escape(message)}</span>'
        )
        QMessageBox.warning(self, PLUGIN_NAME, message)

    def send_message(self) -> None:
        text = self.chat_input.toPlainText().strip()
        if not text:
            return

        self.chat_input.clear()

        # ... все существующие ветки /web /read /tools /call /nexus /conflicts — без изменений
        if text.startswith("/web "):
            query = text[5:].strip()
            self.start_worker(
                lambda: WebTools.search(query),
                self.show_web_results,
            )
            return

        if text.startswith("/read "):
            url = text[6:].strip()
            self.start_worker(
                lambda: WebTools.read_page(url),
                lambda result: self.chat_output.append(
                    f"<pre>{html.escape(str(result))}</pre>"
                ),
            )
            return

        if text == "/tools":
            self.start_worker(
                lambda: self.plugin.mcp.tools_list(EMBEDDED_SERVER_NAME),
                self.show_json,
            )
            return

        if text.startswith("/call "):
            rest = text[6:].strip()
            parts = rest.split(" ", 1)
            tool_name = parts[0]
            try:
                args = json.loads(parts[1]) if len(parts) > 1 else {}
            except json.JSONDecodeError as exc:
                self.operation_error(self.t("err_bad_json", err=str(exc)))
                return
            self.start_worker(
                lambda: self.plugin.mcp.tools_call(
                    EMBEDDED_SERVER_NAME, tool_name, args
                ),
                self.show_json,
            )
            return

        if text == "/nexus-validate":
            self.test_nexus()
            return

        if text.startswith("/nexus-mod "):
            parts = text.split()
            if len(parts) != 3:
                self.operation_error(self.t("usage_nexus_mod"))
                return
            domain, mod_id = parts[1], parts[2]
            self.start_worker(
                lambda: NexusAPI(
                    self.nexus_key.text(),
                    self.nexus_app.text(),
                ).mod_info(domain, mod_id),
                self.show_json,
            )
            return

        # --- Обычный вопрос к LLM ---
        self.chat_output.append(
            f"<b>{self.t('chat_you')}</b> {html.escape(text)}<br>"
        )

        prompt = self.prompt_edit.toPlainText()

        auto_enabled = (
            getattr(self, "auto_tools_check", None) is not None
            and self.auto_tools_check.isChecked()
        )

        # LLM-клиент создаётся в главном потоке (читает виджеты и пишет
        # настройки), контекст и сеть — в Worker
        try:
            llm = self.make_llm()
        except Exception as exc:
            self.operation_error(
                self.t("operation_failed", err=safe_error(exc))
            )
            return

        # виджеты читаем только в главном потоке — Worker получает снимки
        self._snapshot_nexus() or PLUGIN_NAME

        lang = self._lang
        directive = self.t(
            "answer_language_directive",
            lang_name=self.t("lang_name_ru" if lang == "ru" else "lang_name_en"),
        )

        def run() -> str:
            # обогащение (Nexus/Web) раньше блокировало GUI — теперь в Worker
            context = self._build_enriched_context(text, cancel=self._cancel_event)
            user_prompt = f"{directive}\n\n{context}\n\nUSER QUESTION:\n{text}"

            if auto_enabled:
                return self.run_agent_loop(
                    prompt, user_prompt, cancel=self._cancel_event, llm=llm
                )

            response = llm.chat(prompt, user_prompt, cancel=self._cancel_event)
            content = (
                response.get("content", "") if isinstance(response, dict)
                else str(response)
            )
            return html.escape(strip_tool_calls(content)).replace(chr(10), "<br>")

        self.start_worker(
            run,
            lambda result: self.chat_output.append(
                f"<b>{self.t('chat_llm')}</b><br>{result}"
            ),
        )

    def make_llm(self) -> LLMClient:
        self._save_settings()
        return LLMClient(
            provider=self.provider.currentText(),
            base_url=self.llm_url.text(),
            model=self.llm_model.text(),
            api_key=self.llm_key.text(),
            timeout=self.llm_timeout.value(),
            max_tokens=self.llm_max_tokens.value(),
            lang=self._lang,
        )

    def show_web_results(self, results: Any) -> None:
        lines = [f"<b>{self.t('web_results_header')}</b>"]
        for item in results:
            lines.append(
                f'<a href="{html.escape(item["url"])}">'
                f'{html.escape(item["title"])}</a><br>'
                f'<small>{html.escape(item["url"])}</small><br>'
            )
        self.chat_output.append("\n".join(lines))

    def show_json(self, result: Any) -> None:
        # Live-отчёт №10: кнопка печатала сырую MCP-обёртку (JSON внутри
        # JSON с \n-эскейпами) — нечитаемый комок, обрезанный краем поля.
        # Разворачиваем content[]-текст и печатаем полезную нагрузку
        # красивым JSON; для не-обёрточных результатов поведение прежнее
        # (_extract_mcp_text сам откатывается на json.dumps).
        text = self._extract_mcp_text(result)
        try:
            text = json.dumps(json.loads(text), ensure_ascii=False, indent=2)
        except Exception:
            pass
        self.chat_output.append(
            "<pre>" + html.escape(text) + "</pre>"
        )

    def scan_mods(self) -> None:
        def scan() -> str:
            mods = self.active_mods()
            plugins = self.active_plugins()
            return self.t("scan_summary", n=len(mods), m=len(plugins))

        self.start_worker(
            scan,
            lambda result: self.chat_output.append(
                "<pre>" + html.escape(result) + "</pre>"
            ),
        )

    def open_setup_wizard(self) -> None:
        """Идея 16: открыть мастер первичной настройки.

        Вызывается кнопкой «Первый запуск» и автоматически при первом
        открытии плагина (настройка setup_done не выставлена).
        """
        try:
            wizard = SetupWizard(self)
            if QT6:
                wizard.exec()
            else:
                wizard.exec_()
        except Exception as exc:
            log_error(f"setup wizard: {safe_error(exc)}")

    def test_llm(self) -> None:
        try:
            llm = self.make_llm()
        except Exception as exc:
            self.operation_error(self.t("operation_failed", err=safe_error(exc)))
            return

        self._set_nexus_status("checking", "status_llm_checking")
        self.start_worker(
            lambda: llm.test(),
            lambda result: self._set_nexus_status(
                "ok", "status_llm_ok", answer=str(result)[:200]
            ),
        )

    def test_nexus(self) -> None:
        """Проверить Nexus API и показать результат рядом с кнопкой."""
        key = self.nexus_key.text().strip()
        app = self.nexus_app.text().strip() or PLUGIN_NAME

        if not key:
            self._set_nexus_status("warning", "status_nexus_no_key")
            return

        self._set_nexus_status("checking", "status_nexus_checking")

        def do_check():
            api = NexusAPI(key, app)
            return api.validate()

        def on_ok(result):
            name = "?"
            premium = False
            if isinstance(result, dict):
                name = result.get("name", "?")
                premium = bool(result.get("is_premium"))
            tier = self.t("tier_premium" if premium else "tier_free")
            self._set_nexus_status("ok", "status_nexus_ok", name=name, tier=tier)

        def on_err(message: str) -> None:
            low = str(message).lower()
            err = str(message)[:120]
            if "401" in low or "403" in low:
                key_name = "status_nexus_bad_key"
            elif "429" in low:
                key_name = "status_nexus_limit"
            elif "timed out" in low or "timeout" in low:
                key_name = "status_nexus_offline"
            else:
                key_name = "operation_failed"
            self._set_nexus_status("error", key_name, err=err)

        self.start_worker(do_check, on_ok, on_error=on_err)
        
    def _set_nexus_status(self, kind: str, key: str, **fmt) -> None:
        """Текст индикатора хранится как ключ: смена языка его перерисует."""
        self._nexus_status = (kind, key, fmt)
        self._render_nexus_status()
        label = getattr(self, "nexus_status_label", None)
        if label is not None:
            label.setVisible(True)   

    def save_prompt(self) -> None:
        self._save_settings()
        QMessageBox.information(self, PLUGIN_NAME, self.t("prompt_saved"))

    # ----------------------------- MCP quick actions -----------------------

    def quick_tool(self, tool_name: str, arguments: dict) -> None:
        self.chat_output.append(
            f"<b>▶ {html.escape(tool_name)}</b> "
            f"<code>{html.escape(json.dumps(arguments, ensure_ascii=False))}</code>"
        )
        self.start_worker(
            lambda: self.plugin.mcp.tools_call(
                EMBEDDED_SERVER_NAME, tool_name, arguments
            ),
            self.show_json,
        )

    def analyze_conflicts(self) -> None:
        """Кнопка «🔍 Конфликты» (Live-отчёт №11).

        Семантика по тултипу кнопки: собрать конфликты и промпт для LLM.
        Раньше здесь печатался сырой MCP-конверт (JSON в JSON) — пользователь
        получал нечитаемый дамп вместо ответа. Теперь: tools_call ->
        промпт со списком конфликтов -> llm.chat -> в чат выводится вывод
        модели. Пустой ответ модели (thinking mode) заменяется одной
        строкой-сводкой из отчёта, без полного JSON."""
        self.chat_output.append(
            f"<b>▶ {html.escape('mod_conflicts')}</b> <code>{{}}</code><br>"
        )

        try:
            llm = self.make_llm()
        except Exception as exc:
            self.operation_error(
                self.t("operation_failed", err=safe_error(exc))
            )
            return

        lang = self._lang
        directive = self.t(
            "answer_language_directive",
            lang_name=self.t(
                "lang_name_ru" if lang == "ru" else "lang_name_en"
            ),
        )
        system_prompt = self.prompt_edit.toPlainText()

        def run() -> str:
            payload = self.plugin.mcp.tools_call(
                EMBEDDED_SERVER_NAME, "mod_conflicts", {}
            )
            report = self._extract_mcp_text(payload)
            data = None
            try:
                data = json.loads(report)
            except Exception:
                data = None

            user_prompt = (
                f"{directive}\n\n"
                "Ниже JSON-отчёт инструмента mod_conflicts — пересечения "
                "файлов между активными модами (приоритет MO2: побеждает "
                "мод выше в порядке/с большим весом). Дай короткий "
                "человеческий вывод: если conflicting_files > 0 — перечисли "
                "пары мод A/B, победителя и примеры файлов списком; если 0 — "
                "прямо скажи, что пересечений файлов нет. Не выводи JSON "
                "целиком и не выдумывай конфликты.\n\n"
                f"ОТЧЁТ mod_conflicts:\n{report}"
            )
            response = llm.chat(
                system_prompt, user_prompt, cancel=self._cancel_event
            )
            content = (
                response.get("content", "")
                if isinstance(response, dict)
                else str(response)
            )
            content = strip_tool_calls(content)
            if not content.strip():
                if isinstance(data, dict):
                    return (
                        "Модель вернула пустой ответ (thinking mode). "
                        "Кратко из отчёта: conflicting_files="
                        f"{data.get('conflicting_files')}, "
                        f"pairs_total={data.get('pairs_total')}."
                    )
                return "Модель вернула пустой ответ (thinking mode)."
            return html.escape(content).replace(chr(10), "<br>")

        self.start_worker(
            run,
            lambda result: self.chat_output.append(
                f"<b>{self.t('chat_llm')}</b><br>{result}"
            ),
        )

    def _extract_mcp_text(self, result: Any) -> str:
        if isinstance(result, dict):
            content = result.get("content")
            if isinstance(content, list):
                parts = []
                for item in content:
                    if isinstance(item, dict) and item.get("type") == "text":
                        parts.append(str(item.get("text", "")))
                if parts:
                    return "\n".join(parts)
        if isinstance(result, str):
            return result
        return json.dumps(result, ensure_ascii=False, indent=2)

    def _estimate_msg_tokens(self, msg: dict) -> int:
        """Грубая оценка числа токенов сообщения (~4 символа на токен)."""
        content = msg.get("content") or ""
        if not isinstance(content, str):
            content = json.dumps(content, ensure_ascii=False)
        return max(len(content) // 4 + 4, 1)

    def _enforce_context_budget(self, messages: list) -> list:
        """Идея 14: бюджет контекста и tool-результатов.

        Если суммарная оценка превышает context_token_budget, старые
        tool-ходы удаляются целыми группами (assistant с tool_calls + его
        tool-ответы), чтобы не рвать пары tool_call_id. System-промпт и
        первый user-промпт никогда не обрезаются. О факте обрезки
        пользователь видит в журнале политики.
        """
        budget = self._as_int(
            self.settings.get("context_token_budget"), 6000
        )
        if budget <= 0 or len(messages) <= 2:
            return messages
        total = sum(self._estimate_msg_tokens(m) for m in messages)
        if total <= budget:
            return messages
        removed = 0
        i = 2
        while i < len(messages) and total > budget:
            msg = messages[i]
            if msg.get("role") == "assistant" and msg.get("tool_calls"):
                group_end = i + 1
                while (
                    group_end < len(messages)
                    and messages[group_end].get("role") == "tool"
                ):
                    group_end += 1
                total -= sum(
                    self._estimate_msg_tokens(m)
                    for m in messages[i:group_end]
                )
                removed += group_end - i
                del messages[i:group_end]
            else:
                i += 1
        if removed:
            self.policy_log.append(
                self.t("agent_budget_trimmed", n=removed, est=total)
            )
        return messages

    def run_agent_loop(
        self,
        system_prompt: str,
        user_prompt: str,
        max_steps: int = 8,
        cancel: Optional[threading.Event] = None,
        llm: Optional[LLMClient] = None,
    ) -> str:
        # llm создаётся в главном потоке (make_llm читает виджеты и пишет
        # настройки); если передан не был — создаём здесь, но это путь
        # только для вызовов из UI-потока
        if llm is None:
            llm = self.make_llm()
        transcript: list = []
        conversation = user_prompt
        seen_signatures: set = set()
        seen_urls: set = set()
        fetch_budget = 4
        fetched = 0
        # P1-9: единый список messages — источник истины для tool-режима:
        # [system, user] + assistant(tool_calls) + tool на каждый вызов.
        # Текстовый conversation с дописанными результатами здесь больше
        # не используется — он остаётся только для режима без tools.
        messages: list = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        provider = getattr(llm, "provider", "")

        # ============================================================
        # Нативная передача tools.
        #
        # Причина, по которой её раньше выключали: Gemma 4 12B в thinking
        # mode уходит в reasoning-цикл на 14K+ токенов и не доходит до
        # финального ответа. Решение — галочка «Авто-инструменты»:
        #tools включаются только когда пользователь их включил.
        # ============================================================
        tools_native: list = []
        # P0-1: muтирующие инструменты (изменение профиля/плагинов) не
        # показываются LLM, пока пользователь явно не включил галочку
        # «Разрешить изменения профиля». Даже если модель всё же вернёт
        # такой вызов, EmbeddedMCPTools.call() откажет без подтверждения.
        allow_write = self._as_bool(
            self.settings.get("allow_write_tools", False), False
        )
        if self._as_bool(self.settings.get("auto_tools", True), True):
            try:
                mcp_tools = self.plugin.mcp.tools_list(EMBEDDED_SERVER_NAME)
                tool_list = (mcp_tools or {}).get("tools", []) or []
                write_hidden = 0
                for tool in tool_list:
                    mutating = bool(tool.get("mutating")) or bool(
                        (tool.get("annotations") or {}).get("destructiveHint")
                    )
                    if mutating and not allow_write:
                        write_hidden += 1
                        continue
                    tools_native.append({
                        "type": "function",
                        "function": {
                            "name": tool.get("name", ""),
                            "description": tool.get("description", ""),
                            "parameters": tool.get("inputSchema", {})
                                          or {"type": "object", "properties": {}},
                        },
                    })
                if write_hidden:
                    self.policy_log.append(
                        self.t("agent_write_tools_hidden", n=write_hidden)
                    )
                self.policy_log.append(
                    self.t("agent_tools_sent", n=len(tools_native))
                )
            except Exception as exc:
                log_error(f"tools_native build: {safe_error(exc)}")

        # ============================================================
        # Если tools отключены — используем простой однократный chat
        # без агентного цикла.
        # ============================================================
        if not tools_native:
            try:
                response = llm.chat(system_prompt, conversation, cancel=cancel)
                content = ""
                if isinstance(response, dict):
                    content = response.get("content", "") or ""
                else:
                    content = str(response)
                return html.escape(strip_tool_calls(content)).replace(chr(10), "<br>")
            except Exception as exc:
                return (
                    f"<span style='color:#cc3333'>"
                    f"{html.escape(self.t('agent_llm_error', err=safe_error(exc)))}"
                    f"</span>"
                )

        # ============================================================
        # Агентный цикл с нативными tool_calls (работает, только если
        # tools_native передан и модель возвращает tool_calls).
        # ============================================================
        for step in range(max_steps):
            if cancel is not None and cancel.is_set():
                transcript.append(
                    f"<i>{html.escape(self.t('cancelled_hint'))}</i>"
                )
                break

            # Идея 14: перед каждым шагом — бюджет контекста; старые
            # tool-ходы обрезаются целыми группами.
            messages = self._enforce_context_budget(messages)

            try:
                response = llm.chat(
                    system_prompt,
                    user_prompt,
                    cancel=cancel,
                    tools=tools_native if tools_native else None,
                    # P1-9: источник истины — единый список messages;
                    # результаты инструментов идут структурой, а не
                    # конкатенацией в user-текст
                    history=messages[2:] if len(messages) > 2 else None,
                )
            except Exception as exc:
                transcript.append(
                    f"<span style='color:#cc3333'>"
                    f"{html.escape(self.t('agent_llm_error', err=safe_error(exc)))}"
                    f"</span>"
                )
                break

            # Поддерживаем и dict, и str на случай старого клиента
            if isinstance(response, dict):
                content = response.get("content", "") or ""
                native_calls = response.get("tool_calls", []) or []
            else:
                content = str(response)
                native_calls = []

            # Если модель не вызвала инструмент — показываем текст и выходим
            if not native_calls:
                if content.strip():
                    transcript.append(
                        html.escape(content).replace(chr(10), "<br>")
                    )
                break

            # Показываем текст (если есть) перед tool_calls
            if content.strip():
                transcript.append(
                    html.escape(content).replace(chr(10), "<br>")
                )

            # P1-9: один assistant-шаг на весь массив tool_calls, затем
            # по одному tool-сообщению на каждый вызов — включая дубль,
            # ошибку и авто-чтение. Все tool_call_id получают пару.
            step_calls: list = []
            step_tool_msgs: list = []
            for call in native_calls:
                name = call.get("name", "")
                args = call.get("arguments", {})
                call_id = call.get("id") or f"call_{name}_{step}_{len(step_calls)}"

                if cancel is not None and cancel.is_set():
                    # оставшиеся вызовы тоже получают пару tool-сообщений,
                    # иначе строгий провайдер отвернёт весь шаг
                    step_calls.append({
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": tool_call_arguments_payload(
                                args, provider
                            ),
                        },
                    })
                    step_tool_msgs.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": self.t("cancelled_hint"),
                    })
                    continue

                signature = f"{name}:{json.dumps(args, sort_keys=True)}"
                if signature in seen_signatures:
                    step_calls.append({
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": tool_call_arguments_payload(
                                args, provider
                            ),
                        },
                    })
                    step_tool_msgs.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": self.t("agent_tool_skipped", name=name),
                    })
                    continue
                seen_signatures.add(signature)

                transcript.append(
                    f"<i>→ <b>{html.escape(name)}</b>"
                    f"({html.escape(json.dumps(args, ensure_ascii=False))})</i>"
                )

                try:
                    result = self.plugin.mcp.tools_call(
                        EMBEDDED_SERVER_NAME, name, args, cancel=cancel
                    )
                    text_result = self._extract_mcp_text(result)
                    # результат режем: иначе история растёт бесконтрольно
                    text_result = text_result[:2000]
                    tool_content = text_result
                    transcript.append(
                        f"<pre>{html.escape(text_result[:1000])}</pre>"
                    )

                    # ↓↓↓ СЮДА ВСТАВЛЯЕМ БЛОК АВТО-ЧТЕНИЯ ↓↓↓
                    auto_parts: list = []
                    if name == "web_search":
                        try:
                            items = result if isinstance(result, list) else []
                            if isinstance(result, dict) and "content" in result:
                                for c in result.get("content", []):
                                    if c.get("type") == "text":
                                        try:
                                            items = json.loads(c["text"])
                                        except Exception as exc:
                                            log_error(
                                                f"tool result is not JSON: "
                                                f"{safe_error(exc)}"
                                            )
                                        break

                            nexus_urls = [
                                it["url"] for it in items
                                if isinstance(it, dict)
                                and "nexusmods.com" in it.get("url", "")
                            ]
                            other_urls = [
                                it["url"] for it in items
                                if isinstance(it, dict)
                                and "nexusmods.com" not in it.get("url", "")
                            ]
                            urls_to_read = [
                                u for u in (nexus_urls + other_urls)[:2]
                                if u not in seen_urls
                            ]
                            if fetch_budget - fetched < len(urls_to_read):
                                urls_to_read = urls_to_read[:max(0, fetch_budget - fetched)]
                            if urls_to_read:
                                self.policy_log.append(
                                    self.t("fetch_budget_note", n=fetch_budget)
                                )

                            for url in urls_to_read:
                                seen_urls.add(url)
                                fetched += 1
                                if cancel is not None and cancel.is_set():
                                    break
                                try:
                                    text_read = ""

                                    # Для Nexus используем mod_info (API) —
                                    # Cloudflare блокирует HTML, но API работает
                                    if "nexusmods.com" in url.lower():
                                        m = re.search(r"/mods/(\d+)", url)

                                        nexus_key = getattr(
                                            self, "_nexus_key_snapshot", ""
                                        )

                                        if m and nexus_key:
                                            mod_id = m.group(1)
                                            try:
                                                app_name = getattr(
                                                    self, "_nexus_app_snapshot", PLUGIN_NAME
                                                )
                                                api = NexusAPI(nexus_key, app_name)
                                                info = api.mod_info(
                                                    "skyrimspecialedition",
                                                    mod_id,
                                                )
                                                # P1-9: не затеняем `name`
                                                # инструмента именем мода
                                                mod_name = info.get("name", "")
                                                author = info.get("author", "")
                                                summary = (
                                                    info.get("summary") or
                                                    info.get("description") or ""
                                                )
                                                version = info.get("version", "")
                                                text_read = (
                                                    f"[Nexus API #{mod_id}]\n"
                                                    f"{self.t('data_title')}: {mod_name}\n"
                                                    f"{self.t('data_author')}: {author}\n"
                                                    f"{self.t('data_version')}: {version}\n"
                                                    f"Description: {summary}"
                                                )
                                                transcript.append(
                                                    f"<i>{html.escape(self.t('agent_nexus_api', id=mod_id, name=mod_name[:60]))}</i>"
                                                )
                                            except Exception as exc_api:
                                                log_error(
                                                    f"Nexus API #{mod_id}: "
                                                    f"{safe_error(exc_api)}"
                                                )
                                                text_read = self.t(
                                                    "agent_nexus_api_fail",
                                                    err=safe_error(exc_api),
                                                )
                                        else:
                                            text_read = self.t("agent_nexus_no_key")
                                    else:
                                        # Для не-Nexus — обычный web_read
                                        read_result = self.plugin.mcp.tools_call(
                                            EMBEDDED_SERVER_NAME,
                                            "web_read",
                                            {"url": url, "max_len": 4000},
                                        )
                                        text_read = self._extract_mcp_text(read_result)[:2000]
                                        transcript.append(
                                            f"<i>{html.escape(self.t('agent_auto_read', url=url[:80]))}</i>"
                                        )

                                    # P1-9: авто-результат уходит в
                                    # tool-сообщение с явной пометкой
                                    # источника, а не в текст-conversation
                                    auto_parts.append(
                                        f"[auto web_read {url}]\n{text_read}"
                                    )

                                except Exception as exc:
                                    log_error(
                                        f"auto read {url}: {safe_error(exc)}"
                                    )
                        except Exception as exc:
                            log_error(f"auto web_read pipeline: {safe_error(exc)}")
                    # ↑↑↑ КОНЕЦ БЛОКА АВТО-ЧТЕНИЯ ↑↑↑

                    if auto_parts:
                        # P1-9: авто-чтение тоже видно модели — результат
                        # дописывается в то же tool-сообщение с явной
                        # пометкой источника
                        tool_content = (
                            tool_content + "\n\n" + "\n\n".join(auto_parts)
                        )[:4000]

                    step_calls.append({
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": tool_call_arguments_payload(
                                args, provider
                            ),
                        },
                    })
                    step_tool_msgs.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": tool_content,
                    })

                except Exception as exc:
                    err = f"{type(exc).__name__}: {exc}"
                    step_calls.append({
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": name,
                            "arguments": tool_call_arguments_payload(
                                args, provider
                            ),
                        },
                    })
                    step_tool_msgs.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "content": self.t("agent_tool_error", name=name, err=err),
                    })
                    transcript.append(
                        f"<span style='color:#cc3333'>{html.escape(err)}</span>"
                    )

            # P1-9: шаг уходит в единый список messages целиком — один
            # assistant с полным массивом tool_calls и по одному tool на
            # каждый вызов. Конкатенация результатов в user-текст больше
            # не нужна: провайдер видит структурированную историю.
            if step_calls:
                messages.append({
                    "role": "assistant",
                    "content": content or "",
                    "tool_calls": step_calls,
                })
                messages.extend(step_tool_msgs)
        else:
            transcript.append(
                f"<i>{html.escape(self.t('agent_step_limit'))}</i>"
            )

        return "<br>".join(transcript) if transcript else self.t("agent_empty")

    # ----------------------------- MCP UI ----------------------------------

    def _load_mcp_servers(self) -> None:
        try:
            raw = self._get_setting("mcp_servers")
        except Exception:
            raw = ""

        if raw:
            try:
                entries = json.loads(raw)
                for entry in entries:
                    if entry.get("name") == EMBEDDED_SERVER_NAME:
                        continue
                    self.plugin.mcp.add(entry["name"], entry["command"])
            except Exception as exc:
                log_error(f"failed to load MCP settings: {safe_error(exc)}")

        self.refresh_mcp()

    def save_mcp_servers(self) -> None:
        entries = [
            {"name": server.name, "command": server.command}
            for server in self.plugin.mcp.servers.values()
            if not self.plugin.mcp.is_embedded(server.name)
        ]
        self._set_setting("mcp_servers", json.dumps(entries, ensure_ascii=False))

    def selected_mcp_name(self) -> Optional[str]:
        rows = self.mcp_table.selectionModel().selectedRows()
        if not rows:
            return None
        item = self.mcp_table.item(rows[0].row(), 0)
        return item.text() if item else None

    def refresh_mcp(self) -> None:
        self.mcp_table.setRowCount(0)
        for server in self.plugin.mcp.servers.values():
            row = self.mcp_table.rowCount()
            self.mcp_table.insertRow(row)
            self.mcp_table.setItem(row, 0, QTableWidgetItem(server.name))
            self.mcp_table.setItem(
                row, 1,
                QTableWidgetItem(
                    self.t("mcp_running" if server.running else "mcp_stopped")
                ),
            )

    def add_mcp(self) -> None:
        try:
            self.plugin.mcp.add(
                self.mcp_name.text(),
                self.mcp_command.text(),
            )
            self.save_mcp_servers()
            self.refresh_mcp()
            self.mcp_name.clear()
            self.mcp_command.clear()
        except Exception as exc:
            self.operation_error(safe_error(exc))

    def start_mcp(self) -> None:
        name = self.selected_mcp_name()
        if not name:
            return
        try:
            self.plugin.mcp.start(name)
            self.refresh_mcp()
        except Exception as exc:
            self.operation_error(safe_error(exc))

    def stop_mcp(self) -> None:
        name = self.selected_mcp_name()
        if not name:
            return
        try:
            self.plugin.mcp.stop(name)
            self.refresh_mcp()
        except Exception as exc:
            self.operation_error(safe_error(exc))

    def list_mcp_tools(self) -> None:
        name = self.selected_mcp_name()
        if not name:
            return

        def render(result: Any) -> None:
            tools = result.get("tools") if isinstance(result, dict) else result
            lines: list = []
            if isinstance(tools, list):
                for t in tools:
                    if not isinstance(t, dict):
                        continue
                    schema = t.get("inputSchema") or {}
                    props = schema.get("properties") or {}
                    required = schema.get("required") or []
                    args = ", ".join(
                        f"{k}{'*' if k in required else ''}" for k in props
                    )
                    lines.append(f"▶ {t.get('name', '?')}({args})")
                    desc = str(t.get("description") or "").strip()
                    if desc:
                        lines.append(f"    {desc}")
                    lines.append("")
            text = "\n".join(lines).strip() or self.t("mcp_tools_none")
            self.mcp_tools_view.setPlainText(text)
            count = len(tools) if isinstance(tools, list) else "?"
            log_info(f"MCP tools '{name}': {count}")

        self.start_worker(
            lambda: self.plugin.mcp.tools_list(name),
            render,
        )

    def copy_mcp_config(self) -> None:
        """URL + токен внешнего MCP-сервера в буфер обмена."""
        cfg = {
            "url": f"http://127.0.0.1:{self.plugin.bridge.port}/mcp",
            "transport": "http-jsonrpc",
            "token": self.plugin.bridge.token,
        }
        QApplication.clipboard().setText(
            json.dumps(cfg, ensure_ascii=False, indent=2)
        )
        self.mcp_ext_status.setText(self.t("mcp_cfg_copied"))
        log_info("MCP external config copied to clipboard")

    # ----------------------------- patch UI --------------------------------

    def browse_xedit(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self, self.t("browse_xedit_title"), "",
            "Executable (*.exe);;All files (*)",
        )
        if path:
            self.xedit.setText(path)
            self._save_settings()

    # ----------------------------- shortcuts -------------------------------

    def _install_shortcuts(self) -> None:
        self.shortcut_send = QShortcut(
            QKeySequence("Ctrl+Return"),
            self.chat_input,
        )
        self.shortcut_send.activated.connect(self.send_message)

    def closeEvent(self, event) -> None:
        # P1-6: закрытие окна БОЛЬШЕ НЕ ОСТАНАВЛИВАЕТ СЕРВИСЫ. Bridge и
        # внешние MCP продолжают работать, пока плагин не выгружается: иначе
        # после первого закрытия окна локальный /mcp и настроенные внешние
        # MCP-серверы становились недоступны до перезапуска MO2 (watchdog не
        # перезапускал их — stop() снимал desired). Сервисы гасятся только
        # в _shutdown() (atexit/dispose) или явной кнопкой остановки.

        # таймеры: без них диалог «живёт» после закрытия и пишет в мёртвый UI
        for attr in ("_probe_timer", "_run_wait_timer", "_wait_timer",
                     "_log_flush_timer"):
            timer = getattr(self, attr, None)
            if timer is not None:
                try:
                    timer.stop()
                except Exception:
                    pass

        # Worker: инициируем отмену, но НЕ ждём — блокирующий wait(2000)
        # вешал GUI на 2 секунды. Диалог кэшируется в plugin.dialog и жив,
        # поэтому терминальный callback воркера попадёт в скрытый, но
        # валидный виджет; повторное открытие окна не мешает.
        if self.worker and self.worker.isRunning():
            try:
                self.worker.cancel()
            except Exception:
                pass

        # xEdit мог остаться запущенным после таймаута ожидания
        for attr in ("_probe_process", "_patch_process"):
            process = getattr(self, attr, None)
            if process is not None:
                try:
                    process.close()
                except Exception:
                    pass

        try:
            self._save_settings()
        except Exception as exc:
            log_error(f"closeEvent save: {safe_error(exc)}")

        # диалог кэшируется в plugin.dialog: не разрушаем его,
        # иначе повторное открытие даёт битый виджет
        event.accept()


class SetupWizard(QDialog):
    """Идея 16: мастер первичной настройки.

    Четыре шага: провайдер и URL -> проверка соединения и тест
    tool-calling -> режим работы (safe_mode / мутирующие инструменты) ->
    приватность и завершение. Сетевые проверки идут в потоке Worker
    (GUI не блокируется), результат — в строке статуса. Чистая часть
    «Завершить» вынесена в wizard_apply_values() и тестируется без Qt.
    """

    def __init__(self, dialog: "MainDialog"):
        super().__init__(dialog)
        self.dialog = dialog
        self._page = 0
        self._worker = None
        self._check_callbacks = None
        self.setWindowTitle(dialog.t("wizard_title"))
        self.resize(620, 540)
        self._build()
        self._show_page(0)

    # ----------------------------- build ---------------------------------

    def _build(self) -> None:
        root = QVBoxLayout(self)
        self.pages: list = []
        self.pages.append(self._page_provider())
        self.pages.append(self._page_connection())
        self.pages.append(self._page_mode())
        self.pages.append(self._page_privacy())

        nav = QHBoxLayout()
        self.back_btn = QPushButton(self.dialog.t("wizard_back"))
        self.next_btn = QPushButton(self.dialog.t("wizard_next"))
        self.back_btn.clicked.connect(self._prev)
        self.next_btn.clicked.connect(self._next)
        nav.addWidget(self.back_btn)
        nav.addStretch()
        nav.addWidget(self.next_btn)
        root.addLayout(nav)

    def _page_provider(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        hint = QLabel(self.dialog.t("wizard_provider_hint"))
        hint.setWordWrap(True)
        layout.addWidget(hint)

        form = QFormLayout()
        self.provider = QComboBox()
        self.provider.addItems(["ollama", "lmstudio", "openai"])
        current = str(self.dialog.settings.get("llm_provider", "ollama"))
        idx = self.provider.findText(current)
        if idx >= 0:
            self.provider.setCurrentIndex(idx)
        else:
            self.provider.addItem(current)
            self.provider.setCurrentIndex(self.provider.findText(current))

        self.url_edit = QLineEdit(str(self.dialog.settings.get("llm_url", "")))
        self.model_edit = QLineEdit(str(self.dialog.settings.get("llm_model", "")))
        self.key_edit = QLineEdit(str(self.dialog.settings.get("llm_api_key", "")))
        self.key_edit.setEchoMode(
            QLineEdit.EchoMode.Password if QT6 else QLineEdit.Password
        )

        form.addRow(self.dialog.t("provider"), self.provider)
        form.addRow(self.dialog.t("url"), self.url_edit)
        form.addRow(self.dialog.t("model"), self.model_edit)
        form.addRow(self.dialog.t("api_key"), self.key_edit)
        layout.addLayout(form)
        layout.addStretch()
        return page

    def _page_connection(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        hint = QLabel(self.dialog.t("wizard_check_hint"))
        hint.setWordWrap(True)
        layout.addWidget(hint)

        btns = QHBoxLayout()
        self.check_btn = QPushButton(self.dialog.t("wizard_check_conn"))
        self.toolcall_btn = QPushButton(self.dialog.t("wizard_toolcall_test"))
        self.check_btn.clicked.connect(self._check_connection)
        self.toolcall_btn.clicked.connect(self._toolcall_test)
        btns.addWidget(self.check_btn)
        btns.addWidget(self.toolcall_btn)
        btns.addStretch()
        layout.addLayout(btns)

        self.conn_status = QLabel(self.dialog.t("wizard_not_checked"))
        self.conn_status.setWordWrap(True)
        self.conn_status.setStyleSheet(
            "background: #1b2027; color: #8b95a5; padding: 6px; "
            "border-radius: 4px;"
        )
        layout.addWidget(self.conn_status)

        # список найденных моделей: выбор подставляет имя в model_edit
        self.model_combo = QComboBox()
        self.model_combo.setVisible(False)
        self.model_combo.currentTextChanged.connect(self._on_model_picked)
        layout.addWidget(self.model_combo)
        layout.addStretch()
        return page

    def _page_mode(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        hint = QLabel(self.dialog.t("wizard_mode_hint"))
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.safe_check = QCheckBox(self.dialog.t("wizard_safe_label"))
        self.safe_check.setChecked(self.dialog._as_bool(
            self.dialog.settings.get("safe_mode", False), False
        ))
        self.safe_check.setToolTip(self.dialog.t("tip_safe_mode"))
        self.write_check = QCheckBox(self.dialog.t("wizard_write_label"))
        self.write_check.setChecked(self.dialog._as_bool(
            self.dialog.settings.get("allow_write_tools", False), False
        ))
        self.write_check.setToolTip(self.dialog.t("tip_allow_write_tools"))
        layout.addWidget(self.safe_check)
        layout.addWidget(self.write_check)
        layout.addStretch()
        return page

    def _page_privacy(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        hint = QLabel(self.dialog.t("wizard_privacy_hint"))
        hint.setWordWrap(True)
        layout.addWidget(hint)
        text = QLabel(self.dialog.t("wizard_privacy_text"))
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(text)
        layout.addStretch()
        return page

    # ----------------------------- навигация ------------------------------

    def _show_page(self, index: int) -> None:
        self._page = max(0, min(index, len(self.pages) - 1))
        for i, page in enumerate(self.pages):
            page.setVisible(i == self._page)
        self.back_btn.setVisible(self._page > 0)
        last = self._page == len(self.pages) - 1
        self.next_btn.setText(
            self.dialog.t("wizard_finish") if last
            else self.dialog.t("wizard_next")
        )

    def _next(self) -> None:
        if self._page == len(self.pages) - 1:
            self._finish()
            return
        self._show_page(self._page + 1)

    def _prev(self) -> None:
        self._show_page(self._page - 1)

    # ----------------------------- проверки -------------------------------

    def _set_check_busy(self, busy: bool) -> None:
        for btn in (getattr(self, "check_btn", None),
                    getattr(self, "toolcall_btn", None)):
            if btn is not None:
                try:
                    btn.setEnabled(not busy)
                except Exception:
                    pass

    def _run_check(self, function, on_ok, on_err) -> None:
        if self._worker is not None and self._worker.isRunning():
            return
        self._check_callbacks = (on_ok, on_err)
        self._set_check_busy(True)
        self.conn_status.setText(self.dialog.t("wizard_checking"))
        self._worker = Worker(function)
        self._worker.finished.connect(self._on_check_finished)
        self._worker.error.connect(self._on_check_error)
        self._worker.start()

    def _on_check_finished(self, result) -> None:
        self._set_check_busy(False)
        callbacks = self._check_callbacks or (None, None)
        if callbacks[0] is not None:
            callbacks[0](result)

    def _on_check_error(self, message) -> None:
        self._set_check_busy(False)
        callbacks = self._check_callbacks or (None, None)
        if callbacks[1] is not None:
            callbacks[1](str(message))

    def _wizard_llm(self) -> LLMClient:
        settings = self.dialog.settings
        return LLMClient(
            self.provider.currentText(),
            self.url_edit.text().strip(),
            self.model_edit.text().strip()
            or str(settings.get("llm_model", "")),
            self.key_edit.text(),
            timeout=self.dialog._as_int(settings.get("llm_timeout"), 120),
            max_tokens=1024,
            lang=self.dialog._lang,
        )

    def _check_connection(self) -> None:
        provider = self.provider.currentText()
        url = self.url_edit.text().strip()
        key = self.key_edit.text()
        if not url:
            self.conn_status.setText(self.dialog.t("wizard_no_url"))
            return

        def fetch():
            return fetch_model_list(provider, url, key)

        def on_ok(models):
            models = models or []
            if models:
                self.model_combo.clear()
                self.model_combo.addItems(models)
                self.model_combo.setVisible(True)
                self.conn_status.setText(
                    self.dialog.t("wizard_conn_ok", count=len(models))
                )
            else:
                self.model_combo.setVisible(False)
                self.conn_status.setText(self.dialog.t("wizard_conn_ok_empty"))

        def on_err(message):
            self.model_combo.setVisible(False)
            self.conn_status.setText(
                self.dialog.t("wizard_conn_fail", err=str(message)[:120])
            )

        self._run_check(fetch, on_ok, on_err)

    def _toolcall_test(self) -> None:
        url = self.url_edit.text().strip()
        if not url:
            self.conn_status.setText(self.dialog.t("wizard_no_url"))
            return
        try:
            llm = self._wizard_llm()
        except Exception as exc:
            self.conn_status.setText(
                self.dialog.t("wizard_conn_fail", err=safe_error(exc))
            )
            return

        def run():
            return test_tool_calling(llm)

        def on_ok(result):
            if isinstance(result, dict) and result.get("ok"):
                self.conn_status.setText(self.dialog.t("wizard_toolcall_ok"))
            else:
                detail = ""
                if isinstance(result, dict):
                    detail = str(result.get("detail", ""))[:120]
                self.conn_status.setText(
                    self.dialog.t("wizard_toolcall_fail", detail=detail)
                )

        def on_err(message):
            self.conn_status.setText(
                self.dialog.t("wizard_conn_fail", err=str(message)[:120])
            )

        self._run_check(run, on_ok, on_err)

    def _on_model_picked(self, name: str) -> None:
        name = (name or "").strip()
        if name:
            self.model_edit.setText(name)

    # ----------------------------- завершение -----------------------------

    def _finish(self) -> None:
        values = wizard_apply_values(
            self.dialog.settings,
            self.provider.currentText(),
            self.url_edit.text(),
            self.model_edit.text(),
            self.key_edit.text(),
            self.safe_check.isChecked(),
            self.write_check.isChecked(),
        )
        # в настройки идут только известные ключи
        values = {k: v for k, v in values.items() if k in DEFAULTS}
        for key, value in values.items():
            self.dialog._set_setting(key, value)
        self.dialog.settings.update(values)
        self._sync_dialog_widgets()
        QMessageBox.information(self, self.dialog.t("wizard_title"),
                                self.dialog.t("wizard_saved"))
        self.accept()

    def _sync_dialog_widgets(self) -> None:
        """Отражаем значения мастера в виджетах основного диалога."""
        d = self.dialog
        widgets = getattr(d, "widgets", {}) or {}

        provider_widget = widgets.get("provider")
        if provider_widget is not None:
            try:
                idx = provider_widget.findText(
                    str(d.settings.get("llm_provider", ""))
                )
                if idx >= 0:
                    provider_widget.setCurrentIndex(idx)
            except Exception:
                pass

        for key, attr in (
            ("llm_url", "llm_url"),
            ("llm_model", "llm_model"),
            ("llm_api_key", "llm_key"),
        ):
            edit = getattr(d, attr, None)
            if edit is not None:
                try:
                    edit.setText(str(d.settings.get(key, "")))
                except Exception:
                    pass

        safe_check = getattr(d, "safe_mode_check", None)
        if safe_check is not None:
            try:
                safe_check.setChecked(bool(d.settings.get("safe_mode", False)))
            except Exception:
                pass

        write_check = getattr(d, "allow_write_check", None)
        if write_check is not None:
            try:
                write_check.setChecked(
                    bool(d.settings.get("allow_write_tools", False))
                )
            except Exception:
                pass

# ---------------------------------------------------------------------------
# MO2 plugin
# ---------------------------------------------------------------------------

if mobase:

    class MO2LLMAllInOnePlugin(mobase.IPluginTool):
        def __init__(self):
            super().__init__()
            self.organizer = None
            self.parent_widget = None
            # P1-8: диспетчер mobase-вызовов; GUI-получатель (MainDialog)
            # привязывается в attach_dialog_dispatcher при создании диалога.
            self.dispatcher = MainThreadDispatcher(
                debug=os.environ.get("MO2LLM_DEBUG_THREADS", "")
                .strip().lower() in ("1", "true", "yes", "on"))
            self.dialog: Optional[MainDialog] = None
            self.mcp = MCPClient()
            self.embedded_tools: Optional[EmbeddedMCPTools] = None
            self.mcp_server_obj: Optional[EmbeddedMCPServer] = None
            self.bridge = NexusBridge()
            self._disposed = False
            self._atexit_registered = False
            self._mcp_watchdog_stop = threading.Event()

        def ensure_started(self) -> None:
            """P1-6: идемпотентно поднимает сервисы (вызывается из execute()).
            Закрытие окна больше не гасит bridge/MCP, но bridge мог не стартовать
            при init() (порт занят), а desired-серверы — упасть после последнего
            прохода watchdog. Повторное открытие окна гарантированно восстанавливает:
            HTTP-мост, watchdog и внешние MCP-серверы с desired=True и
            running=False. Идемпотентно: живые сервисы не трогаются."""
            if getattr(self, "_disposed", False):
                return
            try:
                if self.bridge.server is None:
                    self.bridge.start()
            except Exception as exc:
                log_error(f"ensure bridge: {safe_error(exc)}")
            try:
                self._start_mcp_watchdog()
            except Exception as exc:
                log_error(f"ensure watchdog: {safe_error(exc)}")
            try:
                servers = list(getattr(self.mcp, "servers", {}).items())
            except Exception:
                servers = []
            for name, server in servers:
                try:
                    if self.mcp.is_embedded(name):
                        continue
                    if server.desired and not server.running:
                        log_info(f"ensure_started: restarting MCP '{name}'")
                        self.mcp.start(name)
                except Exception as exc:
                    log_error(f"ensure mcp '{name}': {safe_error(exc)}")

        def _ensure_started_safe(self) -> None:
            """Обёртка для фонового потока: ensure_started не должен ронять
            окно, а его ошибки — видны в логе."""
            try:
                self.ensure_started()
            except Exception as exc:
                log_error(f"ensure_started: {safe_error(exc)}")

        def _shutdown(self) -> None:
            """Единственный реальный cleanup-путь. MO2 НЕ вызывает dispose():
            метода нет ни в IPluginTool, ни в IPlugin/IPluginBase (probe5),
            shutdown() тоже нет. Поэтому ресурсы гасятся через atexit
            (регистрация в init()) и dispose() (совместимость). Идемпотентно
            через _disposed — повторные вызовы безопасны."""
            if getattr(self, "_disposed", False):
                return
            self._disposed = True
            try:
                self._mcp_watchdog_stop.set()
            except Exception:
                pass
            try:
                self.bridge.stop()
            except Exception as exc:
                log_error(f"bridge stop on shutdown: {safe_error(exc)}")
            try:
                for name in list(getattr(self.mcp, "servers", {}) or {}):
                    self.mcp.stop(name)
            except Exception as exc:
                log_error(f"mcp stop on shutdown: {safe_error(exc)}")
            close_log()

        def dispose(self) -> None:
            """Совместимость: гасит bridge, внешние MCP-процессы и файловый
            handler лога (на Windows он блокирует mo2_llm.log). Реально MO2
            dispose НЕ вызывает; фактический safety-net — atexit из init()."""
            self._shutdown()

        def _persist_bridge_token(self) -> None:
            """Хранит токен внешнего MCP-сервера в настройках плагина,
            чтобы клиенту не требовалась перенастройка после каждого
            перезапуска MO2. Если токен ещё не сохранён — сохраняет уже
            сгенерированный (NexusBridge.__init__)."""
            if self.organizer is None:
                return
            try:
                saved = self.organizer.pluginSetting(PLUGIN_NAME, "bridge_token")
            except Exception as exc:
                log_error(f"bridge_token read: {safe_error(exc)}")
                return
            if saved is not None and str(saved).strip():
                self.bridge.token = str(saved).strip()
                return
            try:
                self.organizer.setPluginSetting(
                    PLUGIN_NAME, "bridge_token", self.bridge.token
                )
                log_info("bridge_token persisted to plugin settings")
            except Exception as exc:
                log_error(f"bridge_token save: {safe_error(exc)}")

        def attach_dialog_dispatcher(self, dialog: "MainDialog") -> "MainThreadDispatcher":
            """P1-8: GUI-получателем диспетчера mobase-вызовов служит диалог."""
            self.dispatcher.attach_receiver(dialog)
            return self.dispatcher

        def init(self, organizer) -> bool:
            # P1-8: ставим защищённый прокси — все modList()/pluginList()/
            # getMod()/setState() идут через диспетчер, рабочие потоки
            # получают снимки плоских данных.
            self.organizer = GuardedOrganizer(self.dispatcher, organizer)
            self.embedded_tools = EmbeddedMCPTools(self)
            self.mcp_server_obj = EmbeddedMCPServer(self.embedded_tools)
            self.mcp.attach_embedded(self.mcp_server_obj)
            # внешний MCP-доступ: HTTP JSON-RPC на bridge (/mcp) с тем же токеном
            self.bridge.mcp_handler = self.mcp_server_obj.handle
            self._persist_bridge_token()
            try:
                self.bridge.start()
            except Exception as exc:
                log_error(f"Bridge start: {safe_error(exc)}")
            self._start_mcp_watchdog()
            # atexit — единственный надёжный хук выгрузки (MO2 не вызывает
            # dispose/shutdown — probe5). Один раз на экземпляр.
            if not getattr(self, "_atexit_registered", False):
                self._atexit_registered = True
                try:
                    atexit.register(self._shutdown)
                except Exception:
                    pass
            return True

        def _start_mcp_watchdog(self) -> None:
            """Фоновой поток: перезапуск внешних MCP-серверов, которые
            пользователь включил (desired=True), но которые упали
            (running=False). Ручной stop снимает desired — не трогает."""
            if getattr(self, "_mcp_watchdog_thread", None) is not None:
                return
            self._mcp_watchdog_thread = threading.Thread(
                target=self._mcp_watchdog_loop,
                daemon=True,
                name="mcp-watchdog",
            )
            self._mcp_watchdog_thread.start()

        def _mcp_watchdog_loop(self) -> None:
            while not self._mcp_watchdog_stop.wait(20.0):
                self._mcp_watchdog_pass()

        def _mcp_watchdog_pass(self) -> None:
            """Один проход watchdog: перезапуск Desired-серверов без процесса."""
            try:
                servers = list(getattr(self.mcp, "servers", {}).items())
            except Exception:
                return
            for name, server in servers:
                try:
                    if self.mcp.is_embedded(name):
                        continue
                    if not server.desired or server.running:
                        continue
                    log_info(f"MCP watchdog: restarting '{name}'")
                    self.mcp.start(name)
                except Exception as exc:
                    log_error(
                        f"MCP watchdog restart '{name}': {safe_error(exc)}"
                    )

        def name(self) -> str:
            return PLUGIN_NAME

        def author(self) -> str:
            return "AI Coder"

        def _lang(self) -> str:
            """Язык для подписей MO2: настройка плагина, иначе системная локаль."""
            value = None
            if self.organizer is not None:
                try:
                    value = self.organizer.pluginSetting(PLUGIN_NAME, "language")
                except Exception:
                    value = None
            return resolve_language(value or DEFAULTS["language"])

        def description(self) -> str:
            return t("plugin_description", self._lang())

        def version(self):
            # P2-5: единственный источник версии — VERSION (шапка, User-Agent,
            # MCP SERVER_VERSION и здесь не должны расходиться)
            parts = [int(p) for p in VERSION.split(".")[:3]]
            parts += [0] * (3 - len(parts))
            return mobase.VersionInfo(*parts)

        def settings(self):
            return [
                mobase.PluginSetting("language", "Interface language", DEFAULTS["language"]),
                mobase.PluginSetting("llm_provider", "LLM provider", DEFAULTS["llm_provider"]),
                mobase.PluginSetting("llm_url", "LLM base URL", DEFAULTS["llm_url"]),
                mobase.PluginSetting("llm_model", "LLM model", DEFAULTS["llm_model"]),
                mobase.PluginSetting("llm_api_key", "LLM API key", ""),
                mobase.PluginSetting("bridge_token", "Embedded MCP server token", ""),
                mobase.PluginSetting("llm_timeout", "LLM timeout", DEFAULTS["llm_timeout"]),
                mobase.PluginSetting("nexus_key", "Nexus API key", ""),
                mobase.PluginSetting("nexus_app", "Nexus application name", DEFAULTS["nexus_app"]),
                mobase.PluginSetting("system_prompt", "System prompt", DEFAULTS["system_prompt"]),
                mobase.PluginSetting("xedit_path", "xEdit path", ""),
                mobase.PluginSetting("patch_name", "Patch name", DEFAULTS["patch_name"]),
                mobase.PluginSetting("patch_esl", "Create as ESL", False),
                mobase.PluginSetting("mcp_servers", "MCP servers JSON", "[]"),
                mobase.PluginSetting("auto_tools", "Enable LLM auto tool calling", True),
                mobase.PluginSetting(
                    "allow_write_tools",
                    "Allow LLM to propose profile changes (each still needs confirmation)",
                    False,
                ),
                mobase.PluginSetting(
                    "safe_mode",
                    "Safe mode: refuse LLM profile changes",
                    False,
                ),
                mobase.PluginSetting(
                    "enrich_descriptions",
                    "Fetch mod descriptions from Nexus and web",
                    True,
                ),
                mobase.PluginSetting(
                    "llm_max_tokens",
                    "LLM max tokens",
                    DEFAULTS["llm_max_tokens"],
                ),
                mobase.PluginSetting(
                    "setup_done",
                    "First-run setup wizard completed",
                    False,
                ),
            ]

        def displayName(self) -> str:
            return t("plugin_display_name", self._lang())

        def tooltip(self) -> str:
            return t("plugin_tooltip", self._lang())

        def icon(self):
            return QIcon()

        def setParentWidget(self, widget) -> None:
            self.parent_widget = widget

        def execute(self) -> bool:
            if self.organizer is None:
                return False
            if self.dialog is None:
                self.dialog = MainDialog(self)
            else:
                # диалог кэшируется: язык мог поменяться между открытиями
                try:
                    lang = resolve_language(
                        self.organizer.pluginSetting(PLUGIN_NAME, "language")
                    )
                    if lang != self.dialog._lang:
                        self.dialog._lang = lang
                        self.dialog.settings["language"] = lang
                        self.dialog.retranslate_ui()
                except Exception as exc:
                    log_error(f"execute language sync: {safe_error(exc)}")
            # P1-6: гарантируем подъём сервисов, но не блокируем GUI —
            # перезапуск MCP-серверов может занять секунды (handshake,
            # таймауты). ensure_started идемпотентен и дёшев, когда всё живо.
            try:
                threading.Thread(
                    target=self._ensure_started_safe,
                    daemon=True,
                    name="services-ensure",
                ).start()
            except Exception as exc:
                log_error(f"execute ensure thread: {safe_error(exc)}")
            self.dialog.show()
            self.dialog.raise_()
            self.dialog.activateWindow()
            # Идея 16: первый запуск (setup_done не выставлен) — открываем
            # мастер настройки; повторное открытие не мешает, т.к. после
            # «Завершить» настройка становится True.
            try:
                if not self.dialog.settings.get("setup_done", False):
                    self.dialog.open_setup_wizard()
            except Exception as exc:
                log_error(f"execute setup wizard: {safe_error(exc)}")
            return True

        def display(self) -> None:
            """Вызывается MO2 при выборе инструмента из меню."""
            self.execute()

    def createPlugin() -> "mobase.IPluginTool":
        return MO2LLMAllInOnePlugin()

else:

    def createPlugin():
        raise RuntimeError(
            t("not_in_mo2", resolve_language(DEFAULTS["language"]))
        )

if __name__ == "__main__":
    print(f"{PLUGIN_NAME} {VERSION} — MO2 Python plugin (loaded by MO2 only)")
