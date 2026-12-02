"""
Font discovery and registration for the PDF renderer.

ReportLab's built-in fonts (Helvetica, Times, Courier) only cover Latin-1. They
cannot draw arrows, math symbols or most punctuation variants, which would show
up as black squares in the PDF. So we look for real TrueType fonts on the
machine, in this order:

    1. $NOTES_FONT_DIR and app/notes/assets/fonts/   (drop your own .ttf files here)
    2. Windows:  C:\\Windows\\Fonts      (Segoe UI / Georgia / Consolas ...)
    3. Linux:    /usr/share/fonts       (DejaVu / Liberation)
    4. macOS:    /Library/Fonts, /System/Library/Fonts

and fall back to the built-in fonts only if nothing is found. Whatever font is
used, `FontSet.clean()` replaces characters it cannot draw (-> becomes "->",
emoji are dropped, anything else becomes "?"), so the output is always readable.

Limitation: ReportLab does not do complex text shaping, so scripts such as
Devanagari, Arabic or Thai will not render correctly. The prompts therefore ask
for Roman-letter output (e.g. Hinglish). See Build_PDF.md for the alternative.
"""

import logging
import os
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Callable

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

logger = logging.getLogger("devdocs.notes.fonts")

# (regular, bold, italic, bold-italic) file names, best choice first.
_CANDIDATES: dict[str, list[tuple[str, str, str, str]]] = {
    "sans": [
        ("segoeui.ttf", "segoeuib.ttf", "segoeuii.ttf", "segoeuiz.ttf"),
        ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"),
        ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf", "DejaVuSans-Oblique.ttf", "DejaVuSans-BoldOblique.ttf"),
        ("LiberationSans-Regular.ttf", "LiberationSans-Bold.ttf", "LiberationSans-Italic.ttf", "LiberationSans-BoldItalic.ttf"),
    ],
    "serif": [
        ("georgia.ttf", "georgiab.ttf", "georgiai.ttf", "georgiaz.ttf"),
        ("times.ttf", "timesbd.ttf", "timesi.ttf", "timesbi.ttf"),
        ("DejaVuSerif.ttf", "DejaVuSerif-Bold.ttf", "DejaVuSerif-Italic.ttf", "DejaVuSerif-BoldItalic.ttf"),
        ("LiberationSerif-Regular.ttf", "LiberationSerif-Bold.ttf", "LiberationSerif-Italic.ttf", "LiberationSerif-BoldItalic.ttf"),
    ],
    "mono": [
        ("consola.ttf", "consolab.ttf", "consolai.ttf", "consolaz.ttf"),
        ("cour.ttf", "courbd.ttf", "couri.ttf", "courbi.ttf"),
        ("DejaVuSansMono.ttf", "DejaVuSansMono-Bold.ttf", "DejaVuSansMono-Oblique.ttf", "DejaVuSansMono-BoldOblique.ttf"),
        ("LiberationMono-Regular.ttf", "LiberationMono-Bold.ttf", "LiberationMono-Italic.ttf", "LiberationMono-BoldItalic.ttf"),
    ],
}

# Built-in PDF fonts: (regular, bold, italic)
_BUILTIN = {
    "sans": ("Helvetica", "Helvetica-Bold", "Helvetica-Oblique"),
    "serif": ("Times-Roman", "Times-Bold", "Times-Italic"),
    "mono": ("Courier", "Courier-Bold", "Courier-Oblique"),
}

# Replacements for characters the chosen font cannot draw.
_SUBSTITUTIONS = {
    "\u2192": "->", "\u2190": "<-", "\u2194": "<->", "\u21d2": "=>", "\u21d0": "<=",
    "\u2191": "^", "\u2193": "v",
    "\u2022": "-", "\u25cf": "*", "\u25aa": "-", "\u25b8": ">", "\u25b6": ">",
    "\u2713": "ok", "\u2714": "ok", "\u2717": "x", "\u2718": "x",
    "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
    "\u2013": "-", "\u2014": "-", "\u2026": "...", "\u2212": "-",
    "\u00d7": "x", "\u2248": "~", "\u2264": "<=", "\u2265": ">=", "\u2260": "!=",
}


# ---------------------------------------------------------------------------
# Discovery
# ---------------------------------------------------------------------------

def _font_roots() -> list[Path]:
    roots: list[Path] = []

    env_dir = os.getenv("NOTES_FONT_DIR")
    if env_dir:
        roots.append(Path(env_dir))
    roots.append(Path(__file__).resolve().parent / "assets" / "fonts")

    windir = os.getenv("WINDIR") or os.getenv("SystemRoot")
    if windir:
        roots.append(Path(windir) / "Fonts")
    local = os.getenv("LOCALAPPDATA")
    if local:
        roots.append(Path(local) / "Microsoft" / "Windows" / "Fonts")

    home = Path.home()
    roots += [
        Path("/usr/share/fonts"),
        Path("/usr/local/share/fonts"),
        home / ".fonts",
        home / ".local" / "share" / "fonts",
        Path("/Library/Fonts"),
        Path("/System/Library/Fonts"),
        home / "Library" / "Fonts",
    ]
    return [root for root in roots if root.is_dir()]


@lru_cache(maxsize=1)
def _font_index() -> dict[str, Path]:
    """lower-case file name -> path. Earlier roots win."""
    index: dict[str, Path] = {}
    for root in _font_roots():
        for dirpath, _dirs, files in os.walk(root):
            for name in files:
                if name.lower().endswith(".ttf"):
                    index.setdefault(name.lower(), Path(dirpath) / name)
    return index


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Family:
    regular: str
    bold: str
    italic: str
    supports: Callable[[str], bool]


def _register_family(role: str) -> _Family:
    index = _font_index()
    label = f"Notes{role.capitalize()}"

    for files in _CANDIDATES[role]:
        paths = [index.get(name.lower()) for name in files]
        if not (paths[0] and paths[1]):
            continue

        try:
            regular = TTFont(label, str(paths[0]))
            bold = TTFont(f"{label}-Bold", str(paths[1]))
            italic = TTFont(f"{label}-Italic", str(paths[2])) if paths[2] else None
            bold_italic = TTFont(f"{label}-BoldItalic", str(paths[3])) if paths[3] else None
        except Exception:
            logger.warning("Could not load font %s; trying the next candidate.", paths[0], exc_info=True)
            continue

        pdfmetrics.registerFont(regular)
        pdfmetrics.registerFont(bold)
        italic_name = bold_italic_name = None
        if italic:
            pdfmetrics.registerFont(italic)
            italic_name = f"{label}-Italic"
        if bold_italic:
            pdfmetrics.registerFont(bold_italic)
            bold_italic_name = f"{label}-BoldItalic"

        pdfmetrics.registerFontFamily(
            label,
            normal=label,
            bold=f"{label}-Bold",
            italic=italic_name or label,
            boldItalic=bold_italic_name or f"{label}-Bold",
        )

        covered = set(regular.face.charToGlyph.keys())
        logger.info("Notes %s font: %s", role, paths[0].name)
        return _Family(
            regular=label,
            bold=f"{label}-Bold",
            italic=italic_name or label,
            supports=lambda ch, covered=covered: ord(ch) in covered,
        )

    regular, bold, italic = _BUILTIN[role]
    logger.warning(
        "No TrueType font found for the %s role; using built-in %s (Latin-1 only). "
        "Set NOTES_FONT_DIR or drop .ttf files into app/notes/assets/fonts/.",
        role, regular,
    )

    def latin1(ch: str) -> bool:
        try:
            ch.encode("cp1252")
            return True
        except UnicodeEncodeError:
            return False

    return _Family(regular=regular, bold=bold, italic=italic, supports=latin1)


@dataclass(frozen=True)
class FontSet:
    sans: str
    sans_bold: str
    serif: str
    serif_bold: str
    serif_italic: str
    mono: str
    mono_bold: str
    _supports: dict

    def clean(self, text: str, role: str = "serif") -> str:
        """Make `text` safe to draw with the font of `role` (sans / serif / mono)."""
        supports = self._supports[role]
        out: list[str] = []

        for ch in text or "":
            if ch == "\n":
                out.append(ch)
                continue
            if ch == "\t":
                out.append("    ")
                continue

            category = unicodedata.category(ch)
            if category not in ("Cc", "Cf") and supports(ch):
                out.append(ch)
            elif ch in _SUBSTITUTIONS:
                out.append(_SUBSTITUTIONS[ch])
            elif category == "Zs":
                out.append(" ")
            elif category in ("Cc", "Cf", "Mn", "Me", "So", "Sk"):
                continue          # control chars, combining marks, emoji, symbols
            else:
                out.append("?")

        return "".join(out)

    def char_width(self, role: str, size: float) -> float:
        """Width of one character of a monospaced font."""
        font = {"mono": self.mono, "sans": self.sans, "serif": self.serif}[role]
        return pdfmetrics.stringWidth("M", font, size)


@lru_cache(maxsize=1)
def load_fonts() -> FontSet:
    sans = _register_family("sans")
    serif = _register_family("serif")
    mono = _register_family("mono")
    return FontSet(
        sans=sans.regular,
        sans_bold=sans.bold,
        serif=serif.regular,
        serif_bold=serif.bold,
        serif_italic=serif.italic,
        mono=mono.regular,
        mono_bold=mono.bold,
        _supports={"sans": sans.supports, "serif": serif.supports, "mono": mono.supports},
    )
