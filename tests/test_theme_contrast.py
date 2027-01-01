"""Every built-in theme must clear WCAG AA on the pairs the desktop actually draws.

Only pairs that some widget really renders are asserted here. `colors.selected`,
for instance, is a button hover/press background rather than a text surface, so
it is checked through the ttk mapping that draws on it instead of against
`text_primary`.
"""

from __future__ import annotations

import unittest

from bookmark_organizer_pro.theme_runtime import BUILT_IN_THEMES
from bookmark_organizer_pro.ui.foundation import contrast_ratio, readable_text_on
from bookmark_organizer_pro.ui.style_manager import StyleManager

AA_TEXT = 4.5

# Surfaces that body/label text is drawn on.
TEXT_SURFACES = (
    "bg_primary", "bg_secondary", "bg_card", "bg_dark", "bg_tertiary", "bg_hover",
)
BODY_INK = ("text_primary", "text_secondary", "text_muted")
# Accent inks only ever appear on the two main panel surfaces.
ACCENT_INK = ("text_link", "status_success", "status_warning", "status_error", "status_info")
ACCENT_SURFACES = ("bg_primary", "bg_secondary")


class _RecordingStyle:
    """Captures ttk style calls so the mapping can be asserted without Tk."""

    def __init__(self):
        self.maps = {}
        self.configs = {}

    def configure(self, name, **kwargs):
        self.configs.setdefault(name, {}).update(kwargs)

    def map(self, name, **kwargs):
        self.maps.setdefault(name, {}).update(kwargs)

    def theme_use(self, *args, **kwargs):
        return "clam"

    def theme_names(self):
        return ("clam",)

    def lookup(self, *args, **kwargs):
        return ""

    def layout(self, *args, **kwargs):
        return []


def _style_for(colors) -> _RecordingStyle:
    recording = _RecordingStyle()
    manager = StyleManager.__new__(StyleManager)
    manager._initialized = True
    manager.root = None
    manager.style = recording
    manager._current_theme_colors = None
    manager._sv_ttk = None
    manager._sv_ttk_enabled = False
    manager._base_theme_name = ""
    manager._base_theme_error = ""
    manager.apply_theme(colors)
    return recording


class TestThemeContrast(unittest.TestCase):
    def test_body_text_clears_aa_on_every_surface_it_is_drawn_on(self):
        for key, info in BUILT_IN_THEMES.items():
            colors = info.colors
            for ink in BODY_INK:
                for surface in TEXT_SURFACES:
                    with self.subTest(theme=key, ink=ink, surface=surface):
                        ratio = contrast_ratio(getattr(colors, ink), getattr(colors, surface))
                        self.assertGreaterEqual(
                            ratio, AA_TEXT,
                            f"{key}: {ink} {getattr(colors, ink)} on {surface} "
                            f"{getattr(colors, surface)} is {ratio:.2f}",
                        )

    def test_accent_and_status_text_clears_aa_on_panel_surfaces(self):
        for key, info in BUILT_IN_THEMES.items():
            colors = info.colors
            for ink in ACCENT_INK:
                for surface in ACCENT_SURFACES:
                    with self.subTest(theme=key, ink=ink, surface=surface):
                        ratio = contrast_ratio(getattr(colors, ink), getattr(colors, surface))
                        self.assertGreaterEqual(
                            ratio, AA_TEXT,
                            f"{key}: {ink} {getattr(colors, ink)} on {surface} "
                            f"{getattr(colors, surface)} is {ratio:.2f}",
                        )

    def test_menu_selection_keeps_its_label_readable(self):
        """Menus set activebackground=selection with activeforeground=text_primary."""
        for key, info in BUILT_IN_THEMES.items():
            colors = info.colors
            with self.subTest(theme=key):
                ratio = contrast_ratio(colors.text_primary, colors.selection)
                self.assertGreaterEqual(
                    ratio, AA_TEXT,
                    f"{key}: text_primary on selection is {ratio:.2f}",
                )

    def test_buttons_recompute_their_ink_for_hover_and_press(self):
        """A ttk button swaps its background when hovered or pressed. Leaving
        the resting ink in place drops the label under AA on most themes, so
        the foreground must be mapped for those states too."""
        for key, info in BUILT_IN_THEMES.items():
            colors = info.colors
            recorded = _style_for(colors).maps
            for style, surface in (
                ("Primary.TButton", colors.selected),
                ("Danger.TButton", colors.status_error),
            ):
                foreground = dict(recorded.get(style, {}).get("foreground", []))
                for state in ("pressed", "active"):
                    with self.subTest(theme=key, style=style, state=state):
                        self.assertIn(
                            state, foreground,
                            f"{key}: {style} must map its foreground for {state}",
                        )
                        ratio = contrast_ratio(foreground[state], surface)
                        self.assertGreaterEqual(
                            ratio, AA_TEXT,
                            f"{key}: {style} {state} ink {foreground[state]} on "
                            f"{surface} is {ratio:.2f}",
                        )

    def test_the_three_ink_levels_stay_visually_distinct(self):
        """Contrast can always be won by bleaching every ink to one shade.
        That trades an accessibility failure for an unreadable hierarchy, so
        the ramp is asserted alongside the floor."""
        minimum_step = 1.12
        for key, info in BUILT_IN_THEMES.items():
            colors = info.colors
            primary, secondary, muted = (
                colors.text_primary, colors.text_secondary, colors.text_muted,
            )
            with self.subTest(theme=key):
                self.assertGreaterEqual(
                    contrast_ratio(primary, secondary), minimum_step,
                    f"{key}: text_primary {primary} and text_secondary {secondary} "
                    "are the same shade",
                )
                self.assertGreaterEqual(
                    contrast_ratio(secondary, muted), minimum_step,
                    f"{key}: text_secondary {secondary} and text_muted {muted} "
                    "are the same shade",
                )

    def test_readable_text_on_picks_the_higher_contrast_ink(self):
        for key, info in BUILT_IN_THEMES.items():
            for token in ("accent_primary", "selected", "accent_error", "accent_success"):
                background = getattr(info.colors, token)
                with self.subTest(theme=key, token=token):
                    self.assertGreaterEqual(
                        contrast_ratio(readable_text_on(background), background), AA_TEXT,
                        f"{key}: no readable ink for {token} {background}",
                    )

    def test_selected_library_rows_keep_muted_text_and_their_markers_visible(self):
        """ui/bookmark_list.py draws the site line in text_muted on the selection fill,
        and marks the row with an accent_primary bar and a border_active focus ring."""
        for key, info in BUILT_IN_THEMES.items():
            colors = info.colors
            with self.subTest(theme=key):
                self.assertGreaterEqual(
                    contrast_ratio(colors.text_muted, colors.selection), AA_TEXT,
                    f"{key}: text_muted on selection")
                for marker in ("accent_primary", "border_active"):
                    self.assertGreaterEqual(
                        contrast_ratio(getattr(colors, marker), colors.selection), 3.0,
                        f"{key}: {marker} on selection")

    def test_status_text_reads_on_normal_and_selected_rows_in_every_theme(self):
        from bookmark_organizer_pro.app_mixins.bookmarks import _status_color

        statuses = (
            "● Needs review", "● Finished", "● Read", "● In progress", "● Read later", "● Unread",
        )
        for key, info in BUILT_IN_THEMES.items():
            colors = info.colors
            for status in statuses:
                ink = _status_color(status, colors)
                for surface in ("bg_primary", "selection"):
                    with self.subTest(theme=key, status=status, row=surface):
                        self.assertGreaterEqual(
                            contrast_ratio(ink, getattr(colors, surface)), AA_TEXT,
                            f"{key}: {status} {ink} on {surface}",
                        )

    def test_light_popup_button_subtle_text_and_focus_ring_meet_their_minimums(self):
        import re
        from pathlib import Path

        css = (Path(__file__).resolve().parents[1] / "browser-extension" / "popup.css").read_text(
            encoding="utf-8"
        )
        light_block = css.split("@media (prefers-color-scheme: light)", 1)[1].split("}", 1)[0]
        light = dict(re.findall(r"--([a-z0-9-]+):\s*(#[0-9a-fA-F]{6})\s*;", light_block))
        surfaces = ("bg", "panel", "surface", "surface-2", "hover", "selected")
        self.assertGreaterEqual(contrast_ratio(light["accent-ink"], light["accent-strong"]), AA_TEXT)
        for surface in surfaces:
            with self.subTest(surface=surface):
                self.assertGreaterEqual(contrast_ratio(light["subtle"], light[surface]), AA_TEXT)
                self.assertGreaterEqual(contrast_ratio(light["focus"], light[surface]), 3.0)


if __name__ == "__main__":
    unittest.main()
