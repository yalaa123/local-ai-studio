"""Colour themes, fonts and the style sheet.

Each theme gives seven colours. The rest (borders, hover, disabled, scroll
bars) are mixed from those, so a new theme only needs a new row in THEMES.
"""
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPalette

# background, card, field, text, muted, accent, text on accent
THEMES = {
    "Current purple": ("#101216", "#181b21", "#21252d", "#e8eaf0", "#8d95a5", "#7c6cff", "#ffffff"),
    "Catppuccin Mocha": ("#11111b", "#1e1e2e", "#313244", "#cdd6f4", "#a6adc8", "#cba6f7", "#11111b"),
    "Tokyo Night": ("#16161e", "#1a1b26", "#292e42", "#c0caf5", "#737aa2", "#7aa2f7", "#16161e"),
    "Nord": ("#242933", "#2e3440", "#3b4252", "#eceff4", "#9aa5b8", "#88c0d0", "#242933"),
    "Dracula": ("#21222c", "#282a36", "#44475a", "#f8f8f2", "#9ea8c7", "#bd93f9", "#21222c"),
    "Gruvbox": ("#1d2021", "#282828", "#3c3836", "#ebdbb2", "#a89984", "#fe8019", "#1d2021"),
    "Rose Pine": ("#191724", "#1f1d2e", "#26233a", "#e0def4", "#908caa", "#ebbcba", "#191724"),
    "Catppuccin Latte (light)": ("#dce0e8", "#eff1f5", "#ccd0da", "#4c4f69", "#6c6f85", "#8839ef", "#ffffff"),
    # Live themes: the colours were picked to match each video below.
    "Deep Ocean (live)": ("#05090c", "#0b1418", "#12222a", "#d8eef0", "#86a3a8", "#4fd1c5", "#05090c"),
    "Hillside Cave (live)": ("#0b0a09", "#15130f", "#221e18", "#efe6da", "#a89a88", "#f4a261", "#1a1209"),
    "Jellyfish (live)": ("#030814", "#0a1428", "#12203d", "#dbe6ff", "#8b9cc4", "#7fb3ff", "#030814"),
    "Ember Soul (live)": ("#0d0a09", "#17110f", "#241a16", "#f0e4dc", "#a8958a", "#e0483c", "#ffffff"),
    "Ocean Planet (live)": ("#0a1418", "#10202a", "#18303c", "#e4f3f6", "#94b3bc", "#8fd3e0", "#0a1418"),
    "Rain Warrior (live)": ("#0b0e13", "#131820", "#1d2430", "#e2e7ef", "#93a0b3", "#d6403a", "#ffffff"),
    "Falling Petals (live)": ("#050505", "#0f0f0f", "#1a1a1a", "#ece6e4", "#9a908d", "#ff5a36", "#0f0505"),
    "Cherry Katana (live)": ("#050505", "#101010", "#1c1c1c", "#f2f2f2", "#9c9c9c", "#f4a7b9", "#1a0c10"),
}
DEFAULT = "Current purple"

# Videos for the live themes, from the AppThemes folder next to app.py.
# A live theme whose video is missing is left out of the list.
VIDEO_FOLDER = Path(__file__).resolve().parent.parent / "AppThemes"
VIDEOS = {
    "Deep Ocean (live)": "1668457720-1668457720-the-deep-ocean-live-wallpaper.mp4",
    "Hillside Cave (live)": "1671475256-1671475256-minecraft-hillside-ocean-cave.mp4",
    "Jellyfish (live)": "Relaxing Ocean JellyFish HD Live Wallpaper.mp4",
    "Ember Soul (live)": "SOARKswCv6-phantom-blade-zero-soul-live-wallpaper.mp4",
    "Ocean Planet (live)": "W2PMUBomgY-wallpaper.mp4",
    "Rain Warrior (live)": "mOdharDb6v-phantom-blade-zero-warrior-live-wallpaper.mp4",
    "Falling Petals (live)": "samurai-sword-with-falling-petals-live-wallpaper.mp4",
    "Cherry Katana (live)": "vV0buwFcEd-katana-among-cherry-blossoms-live-wallpaper.mp4",
}
# How see-through things are on a live theme (0 shows only the video, 1 hides it).
TINT_OPACITY = 0.35     # over the video itself, so text on the window stays readable
PANEL_OPACITY = 0.72    # cards
INPUT_OPACITY = 0.85    # text boxes and buttons


def video(name):
    """The video file for a live theme, or None.

    A smaller copy in AppThemes/1080p is used when there is one: it looks the
    same behind the window and costs far less to decode than 4K.
    """
    if name not in VIDEOS:
        return None
    for path in (VIDEO_FOLDER / "1080p" / VIDEOS[name], VIDEO_FOLDER / VIDEOS[name]):
        if path.is_file():
            return path
    return None


def available():
    """Theme names to offer: every colour theme, and live ones whose video exists."""
    return [name for name in THEMES if name not in VIDEOS or video(name)]


def rgba(color, alpha):
    c = QColor(color)
    return f"rgba({c.red()}, {c.green()}, {c.blue()}, {round(alpha * 255)})"


def mix(a, b, amount):
    """Blend colour a towards colour b; amount 0 gives a, 1 gives b."""
    a, b = QColor(a), QColor(b)
    channels = (round(x + (y - x) * amount) for x, y in
                ((a.red(), b.red()), (a.green(), b.green()), (a.blue(), b.blue())))
    return "#{:02x}{:02x}{:02x}".format(*channels)


def is_light(color):
    return QColor(color).lightnessF() > 0.5


def colors(name):
    """Every colour the app uses, for the named theme."""
    background, card, field, text, muted, accent, on_accent = THEMES.get(name, THEMES[DEFAULT])
    light = is_light(background)
    border = mix(field, text, 0.12)
    live = name in VIDEOS
    return {
        "LIVE": live,
        # Backgrounds that let the video through on live themes.
        "PANEL": rgba(card, PANEL_OPACITY) if live else card,
        "INPUT": rgba(field, INPUT_OPACITY) if live else field,
        "BACKGROUND": background, "CARD": card, "FIELD": field, "TEXT": text,
        "MUTED": muted, "ACCENT": accent, "ON_ACCENT": on_accent,
        "BORDER": border,
        "HOVER": mix(field, text, 0.06),
        "DISABLED": mix(muted, card, 0.45),
        "SCROLL_HOVER": mix(border, text, 0.25),
        # Towards the text colour: lighter on dark themes, darker on light ones.
        "ACCENT_HOVER": mix(accent, text, 0.2),
        "ACCENT_DISABLED": mix(accent, card, 0.6),
        "ON_ACCENT_DISABLED": mix(on_accent, card, 0.45),
        "GOOD": "#2e8a5e" if light else "#4cc38a",
        "BAD": "#c8423c" if light else "#f2706b",
        "LIGHT": light,
    }


# The active theme's colours, as module names (theme.MUTED and so on).
NAME = DEFAULT
globals().update(colors(DEFAULT))

STYLE = """
QToolTip {{ background: {FIELD}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px; }}

QLabel#title {{ font-size: 20pt; font-weight: 700; }}
QLabel#section {{ color: {MUTED}; font-size: 9pt; font-weight: 600; }}
QLabel#muted {{ color: {MUTED}; }}
QLabel#empty {{ color: {MUTED}; font-size: 13pt; }}

QFrame#card {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 12px; }}
QScrollArea {{ background: transparent; border: none; }}

QLineEdit, QPlainTextEdit, QComboBox {{
    background: {INPUT}; border: 1px solid {BORDER}; border-radius: 8px;
    padding: 6px 8px; selection-background-color: {ACCENT}; selection-color: {ON_ACCENT};
}}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus {{ border: 1px solid {ACCENT}; }}
/* The text box inside a number field must not get its own frame. */
QAbstractSpinBox QLineEdit, QAbstractSpinBox QLineEdit:focus {{
    background: transparent; border: none; border-radius: 0; padding: 0;
}}
/* A flat arrow: Fusion's own bevelled button looks wrong on light themes. */
QComboBox::drop-down {{ border: none; width: 22px; }}
QComboBox::down-arrow {{ image: url({ARROW}); width: 10px; height: 6px; }}
QComboBox::down-arrow:on {{ image: url({ARROW_ON}); }}
QComboBox QAbstractItemView {{
    background: {FIELD}; border: 1px solid {BORDER}; outline: none;
    selection-background-color: {ACCENT}; selection-color: {ON_ACCENT};
}}

QPushButton {{
    background: {INPUT}; border: 1px solid {BORDER}; border-radius: 8px; padding: 7px 14px;
}}
QPushButton:hover {{ background: {HOVER}; border-color: {ACCENT}; }}
QPushButton:pressed {{ background: {BORDER}; }}
QPushButton:disabled {{ color: {DISABLED}; background: {PANEL}; border-color: {BORDER}; }}

QPushButton#primary {{
    background: {ACCENT}; border: none; color: {ON_ACCENT}; font-size: 11pt; font-weight: 700;
    padding: 12px;
}}
QPushButton#primary:hover {{ background: {ACCENT_HOVER}; }}
QPushButton#primary:disabled {{ background: {ACCENT_DISABLED}; color: {ON_ACCENT_DISABLED}; }}
QPushButton#danger:hover {{ border-color: {BAD}; color: {BAD}; }}
QPushButton#flat {{
    background: transparent; border: none; color: {MUTED}; padding: 2px; text-align: left;
}}
QPushButton#flat:hover {{ color: {TEXT}; }}

QLabel#drop {{
    background: {INPUT}; border: 2px dashed {BORDER}; border-radius: 10px; color: {MUTED};
}}
QLabel#drop:hover {{ border-color: {ACCENT}; color: {TEXT}; }}

QProgressBar {{ background: {INPUT}; border: none; border-radius: 3px; max-height: 6px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 3px; }}

QListWidget#gallery {{ background: transparent; border: none; outline: none; }}
QListWidget#gallery::item {{
    background: {INPUT}; border: 2px solid transparent; border-radius: 10px; padding: 4px;
    color: {MUTED};
}}
QListWidget#gallery::item:hover {{ border-color: {BORDER}; }}
QListWidget#gallery::item:selected {{ border-color: {ACCENT}; color: {TEXT}; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle {{ background: {BORDER}; border-radius: 4px; margin: 1px; }}
QScrollBar::handle:vertical {{ min-height: 30px; }}
QScrollBar::handle:horizontal {{ min-width: 30px; }}
QScrollBar::handle:hover {{ background: {SCROLL_HOVER}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QSplitter::handle {{ background: transparent; width: 10px; }}

/* The x that appears over a result in Recent. Always dark and red on hover, so it
   shows up on any picture. */
QPushButton#deleteBadge {{
    background: rgba(0, 0, 0, 170); color: #ffffff; border: 1px solid rgba(255, 255, 255, 60);
    border-radius: 12px; padding: 0; font-size: 9pt; font-weight: 700;
}}
QPushButton#deleteBadge:hover {{ background: {BAD}; border-color: {BAD}; }}

/* The Create / Chat page switch in the top bar. */
QPushButton#tab {{
    background: transparent; border: 1px solid transparent; border-radius: 8px;
    color: {MUTED}; padding: 6px 14px; font-weight: 600;
}}
QPushButton#tab:hover {{ color: {TEXT}; background: {INPUT}; }}
QPushButton#tab:checked {{ color: {TEXT}; background: {INPUT}; border-color: {ACCENT}; }}

QTextBrowser#transcript {{
    background: {INPUT}; border: 1px solid {BORDER}; border-radius: 8px; padding: 8px 12px;
    selection-background-color: {ACCENT}; selection-color: {ON_ACCENT};
}}
QListWidget#chats {{ background: transparent; border: none; outline: none; }}
QListWidget#chats::item {{ color: {MUTED}; padding: 7px 8px; border-radius: 6px; }}
QListWidget#chats::item:hover {{ background: {INPUT}; color: {TEXT}; }}
QListWidget#chats::item:selected {{ background: {INPUT}; color: {TEXT}; border: 1px solid {ACCENT}; }}
"""


def arrow(color):
    """A small down arrow in the given colour, as a file the style sheet can use."""
    path = Path(tempfile.gettempdir()) / f"aistudio_arrow_{color.lstrip('#')}.svg"
    if not path.exists():
        path.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="6" viewBox="0 0 10 6">'
            f'<path d="M1 1l4 4 4-4" fill="none" stroke="{color}" stroke-width="1.6" '
            'stroke-linecap="round" stroke-linejoin="round"/></svg>', encoding="utf-8")
    return path.as_posix()


def style_sheet(name):
    c = colors(name)
    return STYLE.format(ARROW=arrow(c["MUTED"]), ARROW_ON=arrow(c["ACCENT"]), **c)


def pill(color):
    """Style for the connection badge."""
    return (f"color: {color}; background: {PANEL}; border: 1px solid {BORDER};"
            "border-radius: 12px; padding: 4px 12px;")


def apply(app, name=DEFAULT):
    """Switch the whole app to the named theme. Safe to call again later."""
    global NAME
    if name not in THEMES:
        name = DEFAULT
    NAME = name
    c = colors(name)
    globals().update(c)

    app.setStyle("Fusion")
    # Qt 6.8+ also colours the Windows title bar to match.
    if hasattr(app.styleHints(), "setColorScheme"):
        app.styleHints().setColorScheme(
            Qt.ColorScheme.Light if c["LIGHT"] else Qt.ColorScheme.Dark)
    font = QFont("Segoe UI")
    font.setPointSize(10)
    app.setFont(font)

    palette = QPalette()
    roles = QPalette.ColorRole
    for role, color in (
        (roles.Window, c["BACKGROUND"]), (roles.WindowText, c["TEXT"]),
        (roles.Base, c["FIELD"]), (roles.AlternateBase, c["CARD"]),
        (roles.Text, c["TEXT"]), (roles.Button, c["FIELD"]),
        (roles.ButtonText, c["TEXT"]), (roles.BrightText, c["TEXT"]),
        (roles.Highlight, c["ACCENT"]), (roles.HighlightedText, c["ON_ACCENT"]),
        (roles.ToolTipBase, c["FIELD"]), (roles.ToolTipText, c["TEXT"]),
        (roles.PlaceholderText, c["MUTED"]), (roles.Link, c["ACCENT"]),
        # Fusion draws check boxes and spin arrows with these.
        (roles.Light, c["HOVER"]), (roles.Midlight, c["BORDER"]),
        (roles.Mid, c["BORDER"]), (roles.Dark, c["BACKGROUND"]),
        (roles.Shadow, c["BACKGROUND"]),
    ):
        palette.setColor(role, QColor(color))
    for role in (roles.WindowText, roles.Text, roles.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(c["DISABLED"]))
    app.setPalette(palette)
    app.setStyleSheet(style_sheet(name))
