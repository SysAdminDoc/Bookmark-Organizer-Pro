"""Shared frame, table style and wrapping buttons for the workspace dialogs."""

from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from typing import Sequence

from .foundation import FONTS
from .widget_runtime import apply_window_chrome, get_theme
from .window_geometry import WindowGeometry, apply_screen_aware_geometry
from .tk_interactions import accessible


def display_scale(window) -> float:
    """How much larger than 96 DPI this display draws, never less than 1."""
    try:
        return max(1.0, float(window.winfo_fpixels("1i")) / 96.0)
    except (TypeError, ValueError, tk.TclError):
        return 1.0


def prepare_workspace(window, parent, title: str, width: int, height: int,
                      *, min_width: int, min_height: int) -> WindowGeometry:
    """Size, theme and own a workspace window, and let Escape close it.

    Sizes are given for 96 DPI and grow with the display, because text and
    buttons do too. Neither the window nor its minimum ever exceeds the screen.
    """
    scale = display_scale(window)
    window.title(title)
    window.configure(bg=get_theme().bg_primary)
    geometry = apply_screen_aware_geometry(window, width, height)
    window.minsize(
        min(int(min_width * scale), geometry.width),
        min(int(min_height * scale), geometry.height),
    )
    window.transient(parent)
    apply_window_chrome(window)
    window.bind("<Escape>", lambda _event: window.destroy())
    return geometry


def workspace_header(window, title: str, intro: str) -> tk.Frame:
    """The heading block every workspace opens with."""
    theme = get_theme()
    header = tk.Frame(window, bg=theme.bg_dark)
    header.pack(fill=tk.X, pady=(0, 12))
    tk.Label(
        header, text=title, bg=theme.bg_dark, fg=theme.text_primary,
        font=FONTS.title(bold=True), anchor="w",
    ).pack(fill=tk.X, padx=22, pady=(16, 0))
    note = tk.Label(
        header, text=intro, bg=theme.bg_dark, fg=theme.text_secondary,
        font=FONTS.body(), justify=tk.LEFT, anchor="w",
    )
    note.pack(fill=tk.X, padx=22, pady=(5, 14))
    wrap_to_width(note)
    return header


def wrap_to_width(label, *, centered: bool = False, scrolled: bool = False):
    """Wrap a label at whatever width it is given, rather than a fixed one.

    The label must be stretched by its manager (``fill=tk.X`` or ``sticky="ew"``):
    one packed at its own width would keep shrinking its wrap. Returns the label.

    Pass ``scrolled`` for a label inside a scrolled canvas or a fixed-width rail.
    It then asks for one character of width, and its height still follows the
    wrapped lines. Otherwise its wrapped width feeds the width of the frame it
    wraps to, and where nothing pins that frame (a canvas packed away before
    its first layout) the two never settle.
    """
    if scrolled:
        label.configure(width=1)
    if centered:
        label.configure(anchor="center", justify=tk.CENTER)
    else:
        label.configure(anchor="w", justify=tk.LEFT)
    label.bind(
        "<Configure>",
        lambda event: label.configure(wraplength=max(120, event.width - _text_inset(label))),
    )
    return label


def _text_inset(widget) -> int:
    """Width a widget keeps beside its text: a small margin, and for a check
    or radio button its indicator, the gap after it and its borders."""
    inset = 4
    if widget.winfo_class() in ("Checkbutton", "Radiobutton"):
        try:
            linespace = tkfont.Font(font=widget.cget("font")).metrics("linespace")
            borders = sum(
                widget.winfo_pixels(widget.cget(option))
                for option in ("padx", "borderwidth", "highlightthickness")
            )
        except (tk.TclError, ValueError):
            linespace, borders = 20, 4
        inset += linespace + 2 * borders + 4
    return inset


def labelled_entry(form, row: int, label: str, variable, *, column: int = 0) -> ttk.Entry:
    """A label and its entry in a form grid. Entries share the width between them."""
    theme = get_theme()
    tk.Label(
        form, text=label, bg=theme.bg_primary, fg=theme.text_secondary,
        font=FONTS.small(), anchor="w",
    ).grid(row=row, column=2 * column, sticky="w", padx=(18 if column else 0, 10), pady=3)
    entry = accessible(ttk.Entry(form, textvariable=variable), label)
    entry.grid(row=row, column=2 * column + 1, sticky="ew", pady=3)
    form.grid_columnconfigure(2 * column + 1, weight=1)
    return entry


def workspace_checkbutton(parent, text: str, variable, command=None) -> tk.Checkbutton:
    """A themed on/off switch that shows when it has the keyboard."""
    theme = get_theme()
    return accessible(tk.Checkbutton(
        parent, text=text, variable=variable, command=command or "",
        bg=theme.bg_primary, fg=theme.text_primary, selectcolor=theme.bg_tertiary,
        activebackground=theme.bg_primary, activeforeground=theme.text_primary,
        font=FONTS.small(), anchor="w", highlightthickness=1,
        highlightbackground=theme.bg_primary, highlightcolor=theme.border_active,
    ))


def workspace_table(parent, style_name: str, columns: Sequence[tuple[str, str, int, bool]],
                    *, name: str, selectmode: str = "extended", height: int = 6) -> ttk.Treeview:
    """A themed, scrollable table. Columns are (id, heading, width, stretches).

    ``name`` is what a screen reader calls the table.
    """
    theme = get_theme()
    style = ttk.Style(parent)
    table_style = f"{style_name}.Treeview"
    # A fixed row height clips the text once the display scales past 125%.
    line_height = int(tkfont.Font(root=parent, font=FONTS.body()).metrics("linespace"))
    style.configure(
        table_style, background=theme.bg_secondary, fieldbackground=theme.bg_secondary,
        foreground=theme.text_primary, rowheight=line_height + 12, borderwidth=0,
        font=FONTS.body(),
    )
    style.configure(
        f"{table_style}.Heading", background=theme.bg_tertiary, foreground=theme.text_primary,
        font=FONTS.small(bold=True), relief=tk.FLAT,
    )
    style.map(
        table_style, background=[("selected", theme.selection)],
        foreground=[("selected", theme.text_primary)],
    )
    frame = tk.Frame(
        parent, bg=theme.bg_secondary, highlightthickness=1,
        highlightbackground=theme.border_muted,
    )
    frame.pack(fill=tk.BOTH, expand=True)
    tree = accessible(ttk.Treeview(
        frame, columns=tuple(column[0] for column in columns), show="headings",
        selectmode=selectmode, style=table_style, height=height,
    ), name)
    for column, label, width, stretch in columns:
        tree.heading(column, text=label)
        tree.column(column, width=width, minwidth=min(width, 80), stretch=stretch)
    scrollbar = ttk.Scrollbar(frame, orient=tk.VERTICAL, command=tree.yview)
    tree.configure(yscrollcommand=scrollbar.set)
    scrollbar.pack(side=tk.RIGHT, fill=tk.Y)
    tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    return tree


def flow_columns(widths: Sequence[int], available_width: int, *, gap: int = 6) -> int:
    """How many equal columns of buttons fit in a row of this width."""
    if not widths:
        return 1
    widest = max(1, max(int(width) for width in widths))
    fitting = (max(0, int(available_width)) + gap) // (widest + gap)
    return max(1, min(len(widths), fitting))


def flow_buttons(frame, buttons: Sequence, available_width: int, *, gap: int = 6) -> None:
    """Lay buttons out in as many rows as the frame's width needs.

    A single row runs off the window on a scaled display or in a language with
    longer words, and the controls past the edge cannot be reached at all.
    """
    layout = {"columns": 0}

    def arrange(width: int) -> None:
        columns = flow_columns([button.winfo_reqwidth() for button in buttons], width, gap=gap)
        if columns == layout["columns"]:
            return
        for column in range(max(columns, layout["columns"])):
            frame.grid_columnconfigure(
                column, weight=1 if column < columns else 0,
                uniform="flow" if column < columns else "",
            )
        layout["columns"] = columns
        for index, button in enumerate(buttons):
            row, column = divmod(index, columns)
            button.grid(
                row=row, column=column, sticky="ew",
                padx=(0, gap if column < columns - 1 else 0), pady=(0, gap),
            )

    arrange(available_width)
    frame.bind("<Configure>", lambda event: arrange(event.width))


def wrap_lines(widths: Sequence[int], available_width: int, *, gap: int = 6) -> list[int]:
    """How many controls go on each line when they keep their own widths.

    A control that is wider than the room by itself still gets a line of its own.
    """
    lines: list[int] = []
    used = 0
    for width in widths:
        if lines and used + gap + width <= available_width:
            lines[-1] += 1
            used += gap + width
        else:
            lines.append(1)
            used = width
    return lines


def flow_wrap(frame, widgets: Sequence, available_width: int, *, gap: int = 6,
              line_gap: int | None = None) -> None:
    """Lay controls out left to right at their own widths, like words in a line.

    Unlike ``flow_buttons`` the columns are not shared, so one long control
    doesn't push every other one onto a line of its own. ``line_gap`` spaces
    the lines (``gap`` by default).
    """
    line_gap = gap if line_gap is None else line_gap
    layout = {"lines": None, "frames": []}

    def arrange(width: int) -> None:
        lines = wrap_lines([widget.winfo_reqwidth() for widget in widgets], width, gap=gap)
        if lines == layout["lines"]:
            return
        layout["lines"] = lines
        for line_frame in layout["frames"]:
            for widget in line_frame.pack_slaves():
                widget.pack_forget()
            line_frame.destroy()
        layout["frames"] = []
        remaining = list(widgets)
        for count in lines:
            line_frame = tk.Frame(frame, bg=frame.cget("bg"))
            line_frame.pack(fill=tk.X, pady=(0, line_gap))
            layout["frames"].append(line_frame)
            for index, widget in enumerate(remaining[:count]):
                widget.pack(in_=line_frame, side=tk.LEFT, padx=(0 if index == 0 else gap, 0))
                widget.lift(line_frame)
            remaining = remaining[count:]

    arrange(available_width)
    frame.bind("<Configure>", lambda event: arrange(event.width))


__all__ = [
    "display_scale", "flow_buttons", "flow_columns", "flow_wrap", "labelled_entry",
    "prepare_workspace", "workspace_checkbutton", "workspace_header", "workspace_table",
    "wrap_lines", "wrap_to_width",
]
