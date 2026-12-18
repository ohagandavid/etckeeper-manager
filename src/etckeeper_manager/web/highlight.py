"""Type-aware syntax highlighting for tracked file contents."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import cast

from markupsafe import Markup, escape
from pygments import highlight as pygments_highlight
from pygments.formatters import HtmlFormatter
from pygments.lexer import Lexer
from pygments.lexers import (
    BashLexer,
    IniLexer,
    PythonLexer,
    TextLexer,
    get_lexer_by_name,
    get_lexer_for_filename,
    guess_lexer,
)
from pygments.util import ClassNotFound

_FORMATTER = HtmlFormatter(nowrap=True)
MAX_HIGHLIGHT_CHARS = 100_000
_GUESS_SAMPLE_CHARS = 4096
_PYTHON_INTERPRETER_RE = re.compile(r"^python\d*(\.\d+)?$")

_CONFIG_SUFFIXES = frozenset(
    {
        ".cfg",
        ".cnf",
        ".conf",
        ".ini",
        ".properties",
        ".toml",
    }
)
_CONFIG_NAMES = frozenset(
    {
        "fstab",
        "hostname",
        "hosts",
        "resolv.conf",
        "sudoers",
    }
)
_CONFIG_NAME_SUFFIX = "_config"
_SCRIPT_LEXERS = {
    "bash": BashLexer,
    "dash": BashLexer,
    "ksh": BashLexer,
    "sh": BashLexer,
    "zsh": BashLexer,
    "python": PythonLexer,
    "python3": PythonLexer,
}


@dataclass(frozen=True)
class HighlightResult:
    """Rendered file preview plus display metadata for its detected language."""

    html: Markup
    language: str
    language_slug: str


def _is_config_path(path: Path) -> bool:
    name = path.name.lower()
    if name in _CONFIG_NAMES or name.endswith(_CONFIG_NAME_SUFFIX):
        return True
    return path.suffix.lower() in _CONFIG_SUFFIXES


def _lexer_from_shebang(content: str) -> Lexer | None:
    first_line = content.split("\n", 1)[0].rstrip("\r")
    if not first_line.startswith("#!"):
        return None
    tokens = first_line[2:].strip().split()
    if not tokens:
        return None
    interpreter = Path(tokens[0]).name
    if interpreter == "env":
        rest = tokens[1:]
        while rest and rest[0].startswith("-"):
            rest.pop(0)
        if not rest:
            return None
        interpreter = Path(rest[0]).name
    if _PYTHON_INTERPRETER_RE.match(interpreter):
        return cast(Lexer, PythonLexer(stripnl=False, ensurenl=False))
    lexer_cls = _SCRIPT_LEXERS.get(interpreter)
    if lexer_cls is not None:
        return cast(Lexer, lexer_cls(stripnl=False, ensurenl=False))
    try:
        lexer: Lexer = get_lexer_by_name(interpreter, stripnl=False, ensurenl=False)
    except ClassNotFound:
        return None
    return lexer


def _select_lexer(path_text: str, content: str) -> Lexer:
    path = Path(path_text)
    sample = content[:_GUESS_SAMPLE_CHARS]
    try:
        by_name: Lexer = get_lexer_for_filename(
            path.name, sample, stripnl=False, ensurenl=False
        )
        return by_name
    except ClassNotFound:
        pass
    shebang_lexer = _lexer_from_shebang(sample)
    if shebang_lexer is not None:
        return shebang_lexer
    if _is_config_path(path):
        return cast(Lexer, IniLexer(stripnl=False, ensurenl=False))
    try:
        guessed: Lexer = guess_lexer(sample, stripnl=False, ensurenl=False)
    except ClassNotFound:
        return cast(Lexer, TextLexer(stripnl=False, ensurenl=False))
    # Only trust a content guess when it is confident about a recognizable
    # configuration/text language; avoid mislabeling arbitrary plain text.
    if guessed.name in {"INI", "Bash", "Python", "JSON", "YAML", "XML"}:
        return guessed
    return cast(Lexer, TextLexer(stripnl=False, ensurenl=False))


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "plain-text"


def highlight_file(path: str, content: str) -> HighlightResult:
    """Return HTML-safe highlighted markup and language metadata for a file."""
    lexer = _select_lexer(path, content)
    if isinstance(lexer, TextLexer):
        language = "Plain text"
        language_slug = "plain-text"
    else:
        language = lexer.name
        language_slug = _slugify(lexer.aliases[0] if lexer.aliases else lexer.name)
    if isinstance(lexer, TextLexer) or len(content) > MAX_HIGHLIGHT_CHARS:
        rendered = str(escape(content))
    else:
        rendered = pygments_highlight(content, lexer, _FORMATTER)
    return HighlightResult(
        html=Markup(rendered),
        language=language,
        language_slug=language_slug,
    )
