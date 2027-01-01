import contextlib
import ctypes
from ctypes import wintypes
import inspect
import os
from pathlib import Path
import threading
import time
import types
from unittest import mock
import unittest

from PIL import Image
import pytest

from scripts import visual_regression_smoke as smoke


@pytest.fixture(autouse=True)
def _real_foreground_lock_untouched(monkeypatch):
    """The foreground lock is desktop-wide, and these tests only fake windows."""
    monkeypatch.setattr(smoke, "lock_foreground", lambda: None)
    monkeypatch.setattr(smoke, "unlock_foreground", lambda: None)


def test_visual_smoke_fails_on_background_thread_exception(
    tmp_path: Path,
    monkeypatch,
    capsys,
):
    def failing_desktop_smoke(_output_dir, _data_dir):
        def fail():
            raise RuntimeError("worker failed")

        worker = threading.Thread(target=fail, name="visual-worker")
        worker.start()
        worker.join()
        return []

    monkeypatch.setattr(smoke, "run_desktop_smoke", failing_desktop_smoke)

    result = smoke.main(
        [
            "--surface",
            "desktop",
            "--output",
            str(tmp_path / "captures"),
        ]
    )

    assert result == 1
    assert "visual-worker: RuntimeError: worker failed" in capsys.readouterr().err


def test_visual_smoke_surface_matrix_covers_required_desktop_and_extension_views():
    assert {
        "desktop-main-empty-dark",
        "desktop-main-list-dark",
        "desktop-search-error-dark",
        "desktop-main-list-light",
        "desktop-bookmark-editor-1280x720",
        "desktop-about-1280x720",
        "desktop-support-bundle-preview",
        "desktop-dependency-repair-1280x720",
        "desktop-assistant-settings",
        "desktop-import-progress",
        "desktop-import-center",
        "desktop-cleanup-review",
        "desktop-read-later-queue",
        "desktop-trash-workspace-1280x720",
        "desktop-dead-links-1280x720",
        "desktop-saved-searches",
        "desktop-smart-collections-1280x720",
        "desktop-highlight-review-1280x720",
        "desktop-archive-storage-1280x720",
        "desktop-snapshot-failures-sidebar",
        "desktop-export-dialog",
        "desktop-reader-view",
        "desktop-reader-highlight-deleted",
        "desktop-reader-orphaned-highlight",
        "desktop-graph-view",
    } <= set(smoke.DESKTOP_SURFACES)

    extension_names = {surface.name for surface in smoke.EXTENSION_SURFACES}
    assert {
        "extension-popup-dark",
        "extension-popup-light",
        "extension-options-light",
        "extension-sidepanel-recent-dark",
        "extension-sidepanel-add-light",
    } <= extension_names


def test_visual_smoke_rejects_blank_images(tmp_path: Path):
    blank = tmp_path / "blank.png"
    Image.new("RGB", (320, 240), "#111111").save(blank)

    try:
        smoke.assert_image_healthy(blank)
    except smoke.VisualSmokeError as exc:
        assert "blank" in str(exc)
    else:
        raise AssertionError("blank screenshot should fail visual smoke")


def test_capture_repaints_and_retries_while_the_window_reads_black(monkeypatch):
    drawn = Image.new("RGB", (320, 240), "#202830")
    for x in range(0, 320, 8):
        drawn.paste((x % 256, 200, 255 - x % 256), (x, 40, x + 6, 200))
    black = Image.new("RGB", (320, 240), "black")
    captures = [black, black, drawn]
    repaints = []
    monkeypatch.setattr(smoke, "_capture_background_window", lambda _window, _hwnd: captures.pop(0))
    monkeypatch.setattr(smoke, "_repaint_for_capture", lambda _window, hwnd: repaints.append(hwnd))

    assert smoke._capture_when_composed(None, 7) is drawn
    assert repaints == [7, 7]

    # A window that never draws is handed on blank, for the health check to fail.
    captures[:] = [black] * 5
    repaints.clear()
    assert smoke._blank_reason(smoke._capture_when_composed(None, 7)) == "low color range"
    assert len(repaints) == 4


def test_background_capture_position_is_outside_virtual_desktop():
    desktop = (-1920, 0, 3840, 1080)
    x, y = smoke._background_position(desktop, 1500, 950)
    assert x + 1500 < desktop[0]
    assert desktop[1] <= y <= desktop[1] + desktop[3]


def test_tk_capture_path_never_requests_foreground_activation():
    source = inspect.getsource(smoke.capture_tk_window)
    assert "focus_force" not in source
    assert ".lift(" not in source
    assert '"-topmost", True' not in source


def test_support_bundle_preview_requires_visible_save_controls():
    source = inspect.getsource(smoke.run_desktop_smoke)
    assert 'assert_named_controls_visible(support_preview, ("Save Bundle", "Cancel"))' in source


def test_windows_capture_resolves_top_level_hwnd_contract():
    source = inspect.getsource(smoke._get_toplevel_hwnd)
    assert "GetAncestor" in source
    assert "winfo_id" in source


def test_desktop_gate_walks_the_tab_ring_not_just_single_controls():
    """R-149. The accessibility contract checks controls one at a time, which a
    control can pass while still being unreachable, because Tab follows a ring
    that does not cross between toplevels. Verified live against the real main
    window: a button parented onto a stray Toplevel is reported, and the
    unmodified window is fully reachable.

    There is deliberately no assertion about traversal order. A first attempt
    scored the ring against reading order across the whole window and flagged
    the real one, which runs search, toolbar, sidebar, content, right rail.
    That order is correct for a multi-pane window, so the check was measuring
    the wrong thing, and loosening it until it passed would have left a gate
    asserting nothing.
    """
    source = inspect.getsource(smoke.assert_keyboard_traversal_reaches_every_control)
    assert "winfo_toplevel()" in source
    assert "Tab never reaches" in source
    assert "a separate toplevel" in source

    ring = inspect.getsource(smoke._tab_ring)
    assert "tk_focusNext" in ring
    assert "did not return to its starting point" in ring

    picker = inspect.getsource(smoke.focusable_widgets)
    assert "_shown(widget, window)" in picker
    assert "winfo_ismapped" in inspect.getsource(smoke._shown)
    assert "takefocus" in picker

    desktop = inspect.getsource(smoke.verify_desktop_viewports)
    assert "assert_keyboard_traversal_reaches_every_control(root)" in desktop


def test_desktop_viewport_gate_covers_supported_sizes_and_themes():
    source = inspect.getsource(smoke.verify_desktop_viewports)
    assert smoke.DESKTOP_VIEWPORTS == (
        (1280, 720, 1.0),
        (1540, 980, 1.25),
        (1920, 1080, 1.0),
    )
    # The theme list is a module constant so the palette-contrast suite and the
    # smoke agree on what is covered; assert the coverage itself rather than
    # where the literal happens to live.
    assert smoke.DESKTOP_SMOKE_THEMES == (
        "github_dark",
        "github_light",
        "solarized_dark",
    )
    assert "DESKTOP_SMOKE_THEMES" in source

    # R-137: the nine themes outside the deep matrix are still rendered once
    # each, so a palette that only breaks layout in, say, Nord cannot ship
    # unseen. Together the two lists have to cover every built-in theme.
    from bookmark_organizer_pro.theme_runtime import BUILT_IN_THEMES

    covered = set(smoke.DESKTOP_SMOKE_THEMES) | set(smoke.theme_sweep_names())
    assert covered == set(BUILT_IN_THEMES)
    assert not set(smoke.DESKTOP_SMOKE_THEMES) & set(smoke.theme_sweep_names())
    assert smoke.THEME_SWEEP_VIEWPORT in smoke.DESKTOP_VIEWPORTS
    assert "theme_sweep_names()" in source
    viewport_source = inspect.getsource(smoke._verify_viewport)
    assert "assert_realized_viewport" in viewport_source
    assert "assert_actionable_controls_inside" in viewport_source
    assert "assert_no_horizontal_overflow" in viewport_source
    assert "right rail did not collapse" in source


def test_graph_view_uses_shared_geometry_and_full_viewport_matrix():
    root = Path(__file__).resolve().parents[1]
    graph_source = (root / "bookmark_organizer_pro" / "ui" / "graph_view.py").read_text(encoding="utf-8")
    smoke_source = inspect.getsource(smoke.verify_graph_viewports)

    assert "apply_screen_aware_geometry(self, 1120, 760)" in graph_source
    assert "DESKTOP_VIEWPORTS" in smoke_source
    assert '"github_dark"' in smoke_source
    assert '"github_light"' in smoke_source
    assert "_verify_viewport" in smoke_source


def test_visual_smoke_asserts_graph_dialog_geometry_and_label_collisions():
    root = Path(__file__).resolve().parents[1]
    graph_source = (root / "bookmark_organizer_pro/ui/graph_view.py").read_text(encoding="utf-8")
    smoke_source = inspect.getsource(smoke.run_desktop_smoke)
    graph_smoke_source = inspect.getsource(smoke.assert_graph_labels_visible)
    dialog_smoke_source = inspect.getsource(smoke.verify_dialog_viewports)

    assert "_on_canvas_configure" in graph_source
    assert "_graph_label_text" in graph_source
    assert "_GRAPH_LABEL_OFFSETS" in graph_source
    assert "assert_graph_labels_visible" in smoke_source
    assert "graph labels overlap" in graph_smoke_source
    assert "DESKTOP_VIEWPORTS" in dialog_smoke_source
    assert '"github_dark", "github_light"' in dialog_smoke_source


def test_visual_smoke_asserts_dialog_footers_theme_tokens_and_popup_helper():
    root = Path(__file__).resolve().parents[1]
    editor_source = (root / "bookmark_organizer_pro/ui/widget_bookmark_editor.py").read_text(encoding="utf-8")
    about_source = (root / "bookmark_organizer_pro/ui/about.py").read_text(encoding="utf-8")
    popup_source = (root / "browser-extension/popup.css").read_text(encoding="utf-8")
    smoke_source = inspect.getsource(smoke.run_desktop_smoke)
    browser_source = inspect.getsource(smoke.check_browser_layout)

    assert "self.btn_frame.pack(side=tk.BOTTOM" in editor_source
    assert "self.footer.pack(fill=tk.X, side=tk.BOTTOM)" in about_source
    assert "assert_widgets_do_not_overlap" in smoke_source
    assert "assert_combobox_uses_theme" in smoke_source
    assert "assert_widget_inside(about, about.footer" in smoke_source
    assert "-webkit-line-clamp" not in popup_source
    assert "helper text is still truncated" in browser_source


def test_root_minimum_allows_documented_laptop_viewport():
    root = Path(__file__).resolve().parents[1]
    app_source = (root / "bookmark_organizer_pro" / "app.py").read_text(encoding="utf-8")
    empty_state_source = (root / "bookmark_organizer_pro" / "ui" / "feedback.py").read_text(encoding="utf-8")
    assert "min(1180, max(320, self.root.winfo_screenwidth() - 48))" in app_source
    assert "min(680, max(280, self.root.winfo_screenheight() - 96))" in app_source
    assert 'self.bind("<Configure>", self._on_viewport_configure' in empty_state_source
    assert "int(event.height) < scaled_px(self, 680)" in empty_state_source


def test_primary_dialog_headers_share_design_token():
    root = Path(__file__).resolve().parents[1]
    for relative in (
        "bookmark_organizer_pro/ui/widget_bookmark_editor.py",
        "bookmark_organizer_pro/ui/widget_analytics.py",
        "bookmark_organizer_pro/ui/management_dialogs.py",
    ):
        source = (root / relative).read_text(encoding="utf-8")
        assert "height=scaled_px(header, DesignTokens.HEADER_HEIGHT)" in source


class TestThemeActivationIsChecked(unittest.TestCase):
    """R-156: a capture must not pass while the previous theme is on screen."""

    class _Manager:
        def __init__(self, *, applies=True, lands=True):
            self.applies = applies
            self.lands = lands
            self.current_theme = types.SimpleNamespace(name="github_dark")
            self.requested = []

        def set_theme(self, name):
            self.requested.append(name)
            if not self.applies:
                return False
            if self.lands:
                self.current_theme = types.SimpleNamespace(name=name)
            return True

    def test_a_manager_that_refuses_the_transition_fails_the_smoke(self):
        manager = self._Manager(applies=False)

        with self.assertRaises(smoke.VisualSmokeError) as raised:
            smoke._apply_theme(manager, "github_light")

        message = str(raised.exception)
        self.assertIn("github_light", message)
        self.assertIn("github_dark", message)

    def test_a_manager_that_reports_success_but_does_not_switch_fails(self):
        manager = self._Manager(lands=False)

        with self.assertRaises(smoke.VisualSmokeError) as raised:
            smoke._apply_theme(manager, "github_light")

        message = str(raised.exception)
        self.assertIn("github_light", message)
        self.assertIn("github_dark", message)

    def test_a_working_manager_passes(self):
        manager = self._Manager()

        smoke._apply_theme(manager, "github_light")

        self.assertEqual(["github_light"], manager.requested)
        self.assertEqual("github_light", manager.current_theme.name)

    def test_no_theme_transition_bypasses_the_guard(self):
        source = (
            Path(__file__).resolve().parents[1] / "scripts" / "visual_regression_smoke.py"
        ).read_text(encoding="utf-8")

        # The helper itself is the one place allowed to call set_theme.
        self.assertEqual(1, source.count("theme_manager.set_theme("))
        self.assertIn("def _apply_theme(theme_manager", source)


class _FakeUser32:
    """Records the Win32 calls the capture path makes.

    The offscreen contract is the thing under test, so it is exercised through
    a fake rather than by mapping a real window: a regression here is exactly
    what puts a window on the user's screen.
    """

    # Virtual desktop the fake reports: one 1920x1080 monitor at the origin.
    METRICS = {76: 0, 77: 0, 78: 1920, 79: 1080}

    def __init__(self, *, already_visible=False, cloak_works=True):
        self.already_visible = already_visible
        self.cloak_works = cloak_works
        self.cloaked = False
        self.set_window_pos_calls = []
        # Every placement with whether the window was cloaked at that moment.
        self.placements = []
        self.show_window_calls = []
        self.placed = None
        self._visible = already_visible

    # ── queries ──
    def GetSystemMetrics(self, index):
        return self.METRICS[index]

    def GetAncestor(self, hwnd, _flag):
        return hwnd

    def IsWindowVisible(self, _hwnd):
        return 1 if self._visible else 0

    def GetForegroundWindow(self):
        return 4242

    # The process that owns every window the fake reports.
    window_pid = 0

    def GetWindowThreadProcessId(self, _hwnd, pointer):
        pointer._obj.value = self.window_pid
        return 1

    def GetWindowLongW(self, _hwnd, _index):
        return 0

    def GetWindowRect(self, _hwnd, pointer):
        rect = pointer._obj
        left, top, width, height = self.placed
        rect.left, rect.top = left, top
        rect.right, rect.bottom = left + width, top + height
        return 1

    # ── mutations ──
    def SetWindowLongW(self, _hwnd, _index, _style):
        return 1

    def SetWindowPos(self, hwnd, insert_after, x, y, width, height, flags):
        self.set_window_pos_calls.append((hwnd, insert_after, x, y, width, height, flags))
        self.placed = (x, y, width, height)
        self.placements.append(((x, y, x + width, y + height), self.cloaked))
        return 1

    # ── dwmapi ──
    def DwmSetWindowAttribute(self, _hwnd, attribute, pointer, _size):
        if not self.cloak_works:
            return -2147024809  # E_INVALIDARG
        if attribute == 13:  # DWMWA_CLOAK
            self.cloaked = bool(pointer._obj.value)
        return 0

    def DwmGetWindowAttribute(self, _hwnd, attribute, pointer, _size):
        if attribute == 14:  # DWMWA_CLOAKED
            pointer._obj.value = 2 if self.cloaked else 0  # DWM_CLOAKED_APP
        return 0

    def ShowWindow(self, hwnd, command):
        self.show_window_calls.append((hwnd, command))
        self._visible = True
        return 1

    def RedrawWindow(self, *_args):
        return 1

    def UpdateWindow(self, _hwnd):
        return 1


class _FakeWindow:
    """The narrow slice of a Tk window the capture path touches."""

    def __init__(self, hwnd=1001):
        self._hwnd = hwnd
        self.master = None
        self.updates = 0

    def winfo_id(self):
        return self._hwnd

    def update_idletasks(self):
        self.updates += 1

    def update(self):
        self.updates += 1

    def minsize(self):
        return (240, 180)

    def winfo_width(self):
        return 800

    def winfo_height(self):
        return 600

    def winfo_reqwidth(self):
        return 800

    def winfo_reqheight(self):
        return 600

    def attributes(self, *_args):
        return None


class TestCaptureStaysOffTheUsersScreen(unittest.TestCase):
    """R-202: a run must never put a window on the visible desktop."""

    @staticmethod
    def _patched(fake):
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(smoke.os, "name", "nt"))
        stack.enter_context(mock.patch.object(smoke, "_user32", return_value=fake))
        stack.enter_context(mock.patch.object(smoke, "_dwmapi", return_value=fake))
        return stack

    def _prepare(self, *, already_visible):
        fake = _FakeUser32(already_visible=already_visible)
        with self._patched(fake):
            hwnd = smoke._prepare_background_window(_FakeWindow())
        return fake, hwnd

    def _assert_never_seen(self, fake):
        desktop = (0, 0, 1920, 1080)
        for rect, cloaked in fake.placements:
            self.assertTrue(
                cloaked or smoke._rect_is_offscreen(rect, desktop),
                f"placed at {rect} on the visible desktop without being cloaked",
            )

    def test_a_window_reaches_the_desktop_only_once_it_is_cloaked(self):
        """Off the desktop, frame backgrounds never painted; seen, it interrupts."""
        fake, _hwnd = self._prepare(already_visible=False)

        self._assert_never_seen(fake)
        first_rect, first_cloaked = fake.placements[0]
        self.assertTrue(smoke._rect_is_offscreen(first_rect, (0, 0, 1920, 1080)))
        self.assertFalse(first_cloaked, "expected the uncloaked window to be parked first")
        last_rect, last_cloaked = fake.placements[-1]
        self.assertTrue(last_cloaked)
        self.assertFalse(
            smoke._rect_is_offscreen(last_rect, (0, 0, 1920, 1080)),
            "a window left off the desktop is captured without its backgrounds",
        )

    def test_a_window_that_is_already_visible_is_still_parked_first(self):
        """The defect: an early return left these on the user's screen."""
        fake, _hwnd = self._prepare(already_visible=True)

        self.assertTrue(fake.placements, "an already-visible window was never moved")
        self._assert_never_seen(fake)

    def test_a_frame_tk_creates_while_mapping_is_the_one_cloaked_and_moved(self):
        """A dialog whose owner was withdrawn has no top-level frame until it maps."""

        class _FrameAtMap(_FakeUser32):
            def __init__(self):
                super().__init__()
                self.mapped = False
                self.cloak_targets = []

            def GetAncestor(self, hwnd, _flag):
                return 3003 if self.mapped else hwnd

            def ShowWindow(self, hwnd, command):
                self.mapped = True
                return super().ShowWindow(hwnd, command)

            def DwmSetWindowAttribute(self, hwnd, attribute, pointer, size):
                self.cloak_targets.append(hwnd)
                if hwnd != 3003:
                    return -2147024890  # E_HANDLE: DWM cloaks top-level windows only
                return super().DwmSetWindowAttribute(hwnd, attribute, pointer, size)

        fake = _FrameAtMap()
        with self._patched(fake):
            hwnd = smoke._prepare_background_window(_FakeWindow())

        self.assertEqual(3003, hwnd)
        self.assertEqual([3003], fake.cloak_targets)
        self.assertEqual(3003, fake.set_window_pos_calls[-1][0])
        self._assert_never_seen(fake)

    def test_a_window_that_cannot_be_cloaked_stays_off_the_desktop(self):
        fake = _FakeUser32(cloak_works=False)
        with self._patched(fake):
            with self.assertRaises(smoke.VisualSmokeError) as raised:
                smoke._prepare_background_window(_FakeWindow())

        self.assertIn("could not cloak", str(raised.exception))
        self.assertTrue(fake.placements)
        for rect, _cloaked in fake.placements:
            self.assertTrue(smoke._rect_is_offscreen(rect, (0, 0, 1920, 1080)), rect)

    def test_a_top_level_window_windows_refuses_to_move_fails_the_run(self):
        """A failed move on a wrapped window used to be ignored, then shown."""

        class _RefusesToMove(_FakeUser32):
            def GetAncestor(self, _hwnd, _flag):
                return 2002  # Tk's wrapper, not the client handle

            def SetWindowPos(self, *args):
                super().SetWindowPos(*args)
                return 0

        fake = _RefusesToMove()
        with self._patched(fake):
            with self.assertRaises(smoke.VisualSmokeError) as raised:
                smoke._prepare_background_window(_FakeWindow())

        self.assertIn("could not move capture window 2002", str(raised.exception))
        self.assertEqual([], fake.show_window_calls, "a window that never moved was shown")

    @unittest.skipUnless(os.name == "nt", "Win32 only")
    def test_a_real_window_lands_where_the_capture_path_moves_it(self):
        """Untyped calls passed HWND_NOTOPMOST as a 32-bit int and the move failed.

        The window is created without WS_VISIBLE and never shown, so nothing
        appears on the screen of whoever runs the suite.
        """
        native = ctypes.WinDLL("user32", use_last_error=True)
        native.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        native.CreateWindowExW.restype = wintypes.HWND
        native.DestroyWindow.argtypes = [wintypes.HWND]
        hwnd = native.CreateWindowExW(
            0, "STATIC", "visual smoke probe", 0, 0, 0, 200, 100, None, None, None, None
        )
        self.assertTrue(hwnd, f"CreateWindowExW failed (error {ctypes.get_last_error()})")
        try:
            moved = smoke._user32().SetWindowPos(hwnd, -2, -5000, 40, 300, 200, 0x0010)
            self.assertTrue(moved, f"SetWindowPos failed (error {ctypes.get_last_error()})")
            self.assertEqual((-5000, 40, -4700, 240), smoke._window_rect(hwnd))
        finally:
            native.DestroyWindow(hwnd)

    @unittest.skipUnless(os.name == "nt", "Win32 only")
    def test_a_window_parked_off_the_desktop_is_captured_with_its_pixels(self):
        """A screen grab of an offscreen window returned one flat colour."""
        native = ctypes.WinDLL("user32", use_last_error=True)
        native.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        native.CreateWindowExW.restype = wintypes.HWND
        native.DestroyWindow.argtypes = [wintypes.HWND]
        native.PeekMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT,
        ]
        native.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]

        def colours_after_painting():
            # Tk pumps its own messages before every capture. This bare window
            # has nobody to do that, and until it paints and the compositor
            # catches up its surface is solid black.
            message = wintypes.MSG()
            for _ in range(30):
                while native.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                    native.DispatchMessageW(ctypes.byref(message))
                time.sleep(0.1)
                found = smoke._capture_background_window(None, hwnd).convert("RGB").getcolors(1 << 16) or []
                if len(found) > 1:
                    break
            return len(found)

        ws_ex_toolwindow_noactivate = 0x00000080 | 0x08000000
        ws_caption = 0x00C00000
        hwnd = native.CreateWindowExW(
            ws_ex_toolwindow_noactivate, "STATIC", "visual smoke probe", ws_caption,
            0, 0, 320, 200, None, None, None, None,
        )
        self.assertTrue(hwnd, f"CreateWindowExW failed (error {ctypes.get_last_error()})")
        user32 = smoke._user32()
        try:
            x, y = smoke._background_position(smoke._virtual_desktop_bounds(), 320, 200)
            self.assertTrue(user32.SetWindowPos(hwnd, -2, x, y, 320, 200, 0x0010))
            smoke._assert_window_unseen(hwnd)  # never shown anywhere a person can see
            user32.ShowWindow(hwnd, 4)  # SW_SHOWNOACTIVATE
            user32.UpdateWindow(hwnd)
            colours = colours_after_painting()
        finally:
            native.DestroyWindow(hwnd)

        self.assertGreater(colours, 1, "the capture is one flat colour")

    def test_the_window_is_shown_without_being_activated(self):
        fake, _hwnd = self._prepare(already_visible=False)

        self.assertIn(4, [command for _hwnd, command in fake.show_window_calls],
                      "expected SW_SHOWNOACTIVATE")
        swp_noactivate = 0x0010
        for call in fake.set_window_pos_calls:
            self.assertTrue(call[-1] & swp_noactivate, f"SetWindowPos activated: {call}")

    def test_an_uncloaked_window_left_on_the_desktop_fails_the_run(self):
        fake = _FakeUser32()
        fake.placed = (100, 100, 800, 600)  # squarely on the visible desktop
        with self._patched(fake):
            with self.assertRaises(smoke.VisualSmokeError) as raised:
                smoke._assert_window_unseen(1001)
            fake.cloaked = True
            smoke._assert_window_unseen(1001)  # the same spot, cloaked: nobody sees it

        self.assertIn("visible desktop", str(raised.exception))

    def test_no_capture_path_deiconifies_without_repositioning(self):
        source = (
            Path(__file__).resolve().parents[1] / "scripts" / "visual_regression_smoke.py"
        ).read_text(encoding="utf-8")

        # The only deiconify left is the non-Windows branch inside the helper,
        # where there is no virtual desktop to hide behind.
        self.assertEqual(1, source.count(".deiconify()"))
        helper = source.split("def _prepare_background_window")[1].split("\ndef ")[0]
        self.assertIn(".deiconify()", helper)

    def test_offscreen_geometry_covers_every_edge(self):
        bounds = (0, 0, 1920, 1080)

        self.assertTrue(smoke._rect_is_offscreen((-900, 0, -100, 600), bounds))
        self.assertTrue(smoke._rect_is_offscreen((1920, 0, 2720, 600), bounds))
        self.assertTrue(smoke._rect_is_offscreen((0, -700, 800, -100), bounds))
        self.assertFalse(smoke._rect_is_offscreen((0, 0, 800, 600), bounds))
        self.assertFalse(smoke._rect_is_offscreen((-100, 0, 100, 600), bounds))

    def test_a_run_that_stole_focus_fails(self):
        """A window from a process this run started (a browser) is still ours."""
        fake = _FakeUser32()
        fake.window_pid = 777
        parents = {777: smoke.os.getpid(), smoke.os.getpid(): 1}
        with mock.patch.object(smoke.os, "name", "nt"), \
             mock.patch.object(smoke, "_user32", return_value=fake), \
             mock.patch.object(smoke, "_process_parents", return_value=parents):
            smoke._assert_foreground_unchanged(4242)  # unchanged: fine
            with self.assertRaises(smoke.VisualSmokeError) as raised:
                smoke._assert_foreground_unchanged(9999)

        self.assertIn("foreground window", str(raised.exception))

    def test_the_user_switching_windows_mid_run_is_not_a_theft(self):
        fake = _FakeUser32()
        fake.window_pid = 555
        parents = {555: 2, 2: 0, smoke.os.getpid(): 1}
        with mock.patch.object(smoke.os, "name", "nt"), \
             mock.patch.object(smoke, "_user32", return_value=fake), \
             mock.patch.object(smoke, "_process_parents", return_value=parents):
            smoke._assert_foreground_unchanged(9999)

    def test_an_unmeasurable_window_is_refused_rather_than_assumed_offscreen(self):
        """A failed GetWindowRect leaves a zero rect, which reads as offscreen."""
        fake = _FakeUser32()
        fake.placed = (0, 0, 0, 0)

        def failing_rect(_hwnd, _pointer):
            return 0

        fake.GetWindowRect = failing_rect
        with self._patched(fake):
            with self.assertRaises(smoke.VisualSmokeError) as raised:
                smoke._assert_window_unseen(1001)

        self.assertIn("GetWindowRect failed", str(raised.exception))

    def test_a_degenerate_rectangle_is_refused(self):
        """An all-zero rect passes _rect_is_offscreen against a desktop at 0,0."""
        self.assertTrue(smoke._rect_is_offscreen((0, 0, 0, 0), (0, 0, 1920, 1080)))

        fake = _FakeUser32()
        fake.placed = (0, 0, 0, 0)
        with self._patched(fake):
            with self.assertRaises(smoke.VisualSmokeError) as raised:
                smoke._assert_window_unseen(1001)

        self.assertIn("degenerate", str(raised.exception))

    def test_a_non_windows_run_refuses_a_display_someone_may_be_using(self):
        window = _FakeWindow()
        with mock.patch.object(smoke.os, "name", "posix"), \
             mock.patch.dict(smoke.os.environ, {"DISPLAY": ":0"}, clear=True):
            with self.assertRaises(smoke.VisualSmokeError) as raised:
                smoke._prepare_background_window(window)

        self.assertIn("virtual display", str(raised.exception))

    def test_a_non_windows_run_proceeds_on_a_virtual_display(self):
        for environment in (
            {"DISPLAY": ":99"},
            {"DISPLAY": ":7", "XVFB_DISPLAY": ":7"},
            {"BOP_VISUAL_SMOKE_VIRTUAL_DISPLAY": "1"},
        ):
            window = _FakeWindow()
            window.deiconify = lambda: None
            with mock.patch.object(smoke.os, "name", "posix"), \
                 mock.patch.dict(smoke.os.environ, environment, clear=True), \
                 mock.patch.object(smoke, "_get_toplevel_hwnd", return_value=1001):
                self.assertEqual(1001, smoke._prepare_background_window(window))

    def test_the_focus_contract_is_checked_even_when_the_run_fails(self):
        """A run that stole focus and then failed still reports the theft."""
        source = inspect.getsource(smoke.main)
        finally_block = source.split("finally:", 1)[1]

        self.assertIn("_assert_foreground_unchanged(foreground_before)", finally_block)

    def test_a_dialog_is_prepared_once(self):
        source = Path(smoke.__file__).read_text(encoding="utf-8")

        self.assertNotIn(
            "_prepare_background_window(credential_dialog)\n"
            "        _prepare_background_window(credential_dialog)",
            source,
        )


class _UnmappedDialog:
    """A dialog Tk hasn't mapped: 1x1 until its owner comes back, then its own size."""

    def __init__(self, owner, *, maps_with_owner=True):
        self.master = owner
        self.owner = owner
        self.maps_with_owner = maps_with_owner
        self.geometry_calls = []

    def title(self):
        return "Dialog"

    def winfo_toplevel(self):
        return self

    def update_idletasks(self):
        pass

    def update(self):
        pass

    def geometry(self, value):
        self.geometry_calls.append(value)

    def _mapped(self):
        return self.maps_with_owner and self.owner.prepared

    def winfo_ismapped(self):
        return self._mapped()

    def winfo_width(self):
        return 700 if self._mapped() else 1

    def winfo_height(self):
        return 500 if self._mapped() else 1


class TestPseudoLocaleChecksUseTheDialogsOwnSize(unittest.TestCase):
    """A dialog checked at 1x1 failed every layout check for the wrong reason."""

    def _read(self, dialog):
        owner = dialog.owner

        def prepare(window):
            window.prepared = True
            return 1

        with mock.patch.object(smoke.os, "name", "nt"), \
                mock.patch.object(smoke, "_virtual_desktop_bounds", return_value=(0, 0, 1920, 1080)), \
                mock.patch.object(smoke, "_prepare_background_window", side_effect=prepare):
            owner.prepared = False
            return smoke._own_dialog_size(dialog)

    def test_a_dialog_whose_owner_is_withdrawn_reports_the_size_it_asked_for(self):
        owner = types.SimpleNamespace(winfo_toplevel=lambda: owner)
        dialog = _UnmappedDialog(owner)

        self.assertEqual(self._read(dialog), (700, 500))
        # Parked by position alone, so Tk keeps the size the dialog asked for.
        self.assertEqual(dialog.geometry_calls, [f"+{-smoke._PARK_DISTANCE}+0"])

    def test_a_dialog_that_never_maps_fails_instead_of_checking_at_1x1(self):
        owner = types.SimpleNamespace(winfo_toplevel=lambda: owner)
        dialog = _UnmappedDialog(owner, maps_with_owner=False)

        with self.assertRaises(smoke.VisualSmokeError):
            self._read(dialog)


class _Box:
    """A laid-out widget: 8 px per character, filling what its container gives it."""

    def __init__(self, master, width, *, text="", inset=0, kind="Frame"):
        self.master = master
        self.text = text
        self.inset = inset
        self.kind = kind
        self.width = width
        self.children = []
        self.tk = self
        if master is not None:
            master.children.append(self)

    def keys(self):
        return ("text", "font") if self.text else ()

    def cget(self, option):
        return {"text": self.text, "font": "TkDefaultFont"}[option]

    def call(self, *args):
        assert args[:2] == ("font", "measure")
        return len(args[-1]) * 8

    def configure(self, *, width):
        self.width = width

    def winfo_width(self):
        return self.master.winfo_width() - self.inset if self.text else self.width

    winfo_reqwidth = winfo_width

    def winfo_height(self):
        return 20

    winfo_reqheight = winfo_height

    def winfo_rootx(self):
        return self.inset

    def winfo_rooty(self):
        return 0

    def winfo_ismapped(self):
        return True

    def winfo_manager(self):
        return "pack"

    def winfo_class(self):
        return self.kind

    def winfo_name(self):
        return self.kind.lower()

    def winfo_children(self):
        return list(self.children)

    def update_idletasks(self):
        """Nothing is pending: every size above is worked out when it's read."""

    update = update_idletasks


def test_expanded_text_gate_fails_once_a_container_is_too_narrow(monkeypatch):
    from bookmark_organizer_pro.i18n import pseudo_localize

    window = _Box(None, 1280)
    container = _Box(window, 600)
    button = _Box(container, 0, text=pseudo_localize("Save bookmark"), kind="Button")
    # Library data is shortened on purpose, so its length isn't a layout fault.
    _Box(container, 0, text="A very long bookmark title " * 9, kind="Label")

    smoke.assert_expanded_text_fits(window)
    smoke.assert_gate_sees_overflow(window, container)
    assert container.width < len(button.text) * 8
    with unittest.TestCase().assertRaisesRegex(smoke.VisualSmokeError, "Button:button.*text needs"):
        smoke.assert_expanded_text_fits(window)

    container.width = 600
    container.inset = 1000
    with unittest.TestCase().assertRaisesRegex(smoke.VisualSmokeError, "outside its container"):
        smoke.assert_expanded_text_fits(window)

    # A gate that lets everything through is reported rather than trusted.
    monkeypatch.setattr(smoke, "assert_expanded_text_fits", lambda _window: None)
    with unittest.TestCase().assertRaisesRegex(smoke.VisualSmokeError, "the gate passed it"):
        smoke.assert_gate_sees_overflow(window, container)


class _Placed:
    """A widget at a fixed spot whose own map flag outlives its container's."""

    def __init__(self, master, x, width, *, mapped=True, takefocus=""):
        self.master = master
        self.x = x
        self.width = width
        self.mapped = mapped
        self.takefocus = takefocus
        self.children = []
        if master is not None:
            master.children.append(self)

    def keys(self):
        return ("takefocus",) if self.takefocus else ()

    def cget(self, option):
        return self.takefocus

    def winfo_rootx(self):
        return self.x

    def winfo_rooty(self):
        return 0

    def winfo_width(self):
        return self.width

    winfo_reqwidth = winfo_width

    def winfo_height(self):
        return 40

    def winfo_ismapped(self):
        return self.mapped

    def winfo_manager(self):
        return "pack" if self.mapped else ""

    def winfo_class(self):
        return "Frame"

    def winfo_name(self):
        return "placed"

    def winfo_children(self):
        return list(self.children)

    def update_idletasks(self):
        """Nothing is pending."""


def test_viewport_gates_skip_controls_inside_a_container_packed_away():
    window = _Placed(None, 0, 1280)
    # The right rail at a laptop width: packed away, while its button keeps
    # its own map flag and the spot where the rail was last drawn.
    rail = _Placed(window, 1249, 420, mapped=False)
    _Placed(_Placed(rail, 1266, 374), 1266, 374, takefocus="1")

    smoke.assert_actionable_controls_inside(window)
    smoke.assert_no_horizontal_overflow(window)

    rail.mapped = True
    with unittest.TestCase().assertRaisesRegex(
        smoke.VisualSmokeError, r"clipped in a 1280x40 window: .*inside .* x=1249, width=420"
    ):
        smoke.assert_actionable_controls_inside(window)
    with unittest.TestCase().assertRaisesRegex(smoke.VisualSmokeError, "horizontal overflow"):
        smoke.assert_no_horizontal_overflow(window)


def test_pseudo_locale_phase_opens_every_modal_dialog():
    import ast

    from bookmark_organizer_pro.app import FinalBookmarkOrganizerApp
    from scripts import pseudo_locale_surfaces as catalog
    from tests.test_accessibility_contracts import (
        MODAL_SOURCE_DIRS,
        _modal_targets,
        _scope_parents,
    )

    package = Path(__file__).resolve().parents[1] / "bookmark_organizer_pro"
    modals = set()
    for directory in MODAL_SOURCE_DIRS:
        for source in sorted((package / directory).rglob("*.py")):
            tree = ast.parse(source.read_text(encoding="utf-8"))
            parents = _scope_parents(tree)
            for scope, _receiver in _modal_targets(tree):
                names = [getattr(parents[scope], "name", ""), scope.name]
                builder = ".".join(name for name in names if name not in {"", "__init__"})
                modals.add(f"{source.relative_to(package).as_posix()}:{builder}")
    assert modals <= {surface.built_by for surface in catalog.SURFACES}

    # Each entry has to call its builder in a way the builder accepts.
    app = mock.create_autospec(FinalBookmarkOrganizerApp, instance=True)
    app.bookmark_manager = app.category_manager = app.command_stack = mock.Mock()
    fixtures = catalog.SurfaceFixtures(**{
        name: mock.Mock() for name in catalog.SurfaceFixtures.__dataclass_fields__
    } | {"app": app, "bookmarks": [types.SimpleNamespace(url="https://example.com", title="One")]})
    dialogs = {
        name: mock.create_autospec(value) for name, value in vars(catalog).items()
        if isinstance(value, type) and name.endswith(("Dialog", "Modal", "Picker", "Window"))
    }
    with mock.patch.multiple(catalog, DeadLinkScanner=mock.Mock(), **dialogs):
        for surface in catalog.SURFACES:
            surface.open(fixtures)
            owner, _dot, method = surface.built_by.split(":")[1].partition(".")
            if owner in dialogs:
                called = getattr(dialogs[owner].return_value, method) if method else dialogs[owner]
                assert called.called, surface.name
    for surface in catalog.SURFACES:
        method = surface.built_by.rpartition(".")[2]
        if surface.built_by.startswith("app_mixins/") and method.startswith("_"):
            assert getattr(app, method).called, surface.name


def test_pseudo_locale_phase_reports_every_failure_and_restores_the_language(monkeypatch, tmp_path):
    from bookmark_organizer_pro import i18n
    from scripts import pseudo_locale_surfaces as catalog

    language = i18n.active_language()
    root = mock.Mock()
    rendered = []
    windows = []

    def render(_window, _output_dir, name):
        rendered.append((i18n.active_language(), name))
        if name.endswith(("-about", "-rtl-themes")):
            raise smoke.VisualSmokeError("too wide")
        return name

    def surface(name):
        return catalog.Surface(name, "", lambda _fixtures: windows.append(name))

    monkeypatch.setattr(catalog, "SURFACES", (surface("about"), surface("trash")))
    monkeypatch.setattr(catalog, "RTL_SURFACES", (surface("themes"),))
    monkeypatch.setattr(smoke, "_open_windows", lambda _root: list(windows))
    monkeypatch.setattr(smoke, "destroy_window", windows.remove)
    monkeypatch.setattr(smoke, "_prove_overflow_gate", lambda _root: None)
    monkeypatch.setattr(smoke, "_render_expanded", render)

    with unittest.TestCase().assertRaises(smoke.VisualSmokeError) as raised:
        smoke.verify_pseudo_locale(types.SimpleNamespace(root=root, app=mock.Mock()), tmp_path)

    assert rendered == [
        ("qps-ploc", "desktop-pseudo-main"),
        ("qps-ploc", "desktop-pseudo-about"),
        ("qps-ploc", "desktop-pseudo-trash"),
        ("qps-plocm", "desktop-pseudo-rtl-main"),
        ("qps-plocm", "desktop-pseudo-rtl-themes"),
    ]
    assert str(raised.exception).splitlines()[1:] == [
        "desktop-pseudo-about: too wide", "desktop-pseudo-rtl-themes: too wide",
    ]
    assert (windows, i18n.active_language()) == ([], language)
