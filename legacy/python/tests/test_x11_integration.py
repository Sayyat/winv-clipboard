"""Run only on an isolated Xvfb display, never on the user's desktop."""
import ctypes as C
import os
import subprocess
from pathlib import Path
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import ClipboardApp, Gdk, GdkPixbuf, Gtk, PAGE_SIZE, TABS
from x11 import Event, X11


@unittest.skipUnless(os.environ.get('WINV_ISOLATED') == '1', 'requires an isolated Xvfb session')
class ClipboardIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.callback_errors = []
        cls.old_excepthook = sys.excepthook
        sys.excepthook = lambda kind, value, tb: cls.callback_errors.append(str(value))
        # Minimal EWMH focus manager. No root redirect, no desktop components.
        cls.wm = X11()
        lib = cls.wm.lib
        lib.XSelectInput.argtypes = [C.c_void_p, C.c_ulong, C.c_long]
        lib.XPending.argtypes = [C.c_void_p]
        lib.XNextEvent.argtypes = [C.c_void_p, C.POINTER(Event)]
        lib.XSetInputFocus.argtypes = [C.c_void_p, C.c_ulong, C.c_int, C.c_ulong]
        lib.XRaiseWindow.argtypes = [C.c_void_p, C.c_ulong]
        lib.XChangeProperty.argtypes = [C.c_void_p, C.c_ulong, C.c_ulong, C.c_ulong,
                                       C.c_int, C.c_int, C.c_void_p, C.c_int]
        lib.XSelectInput(cls.wm.display, cls.wm.root, 1 << 19)
        lib.XFlush(cls.wm.display)
        cls.app = ClipboardApp()
        cls.app.register(None)
        cls.target = Gtk.Window(title='Isolated paste target')
        cls.target.set_wmclass('test-target', 'TestTarget')
        cls.target.set_default_size(500, 150)
        cls.target.move(20, 20)
        cls.entry = Gtk.Entry()
        cls.target.add(cls.entry)
        cls.target.show_all()
        cls.entry.grab_focus()
        cls.spin(.15)
        cls.target_id = cls.target.get_window().get_xid()
        cls.set_focus(cls.target_id)
        cls.spin(.15)

    @classmethod
    def set_focus(cls, window):
        lib = cls.wm.lib
        value = C.c_ulong(window)
        lib.XChangeProperty(cls.wm.display, cls.wm.root, cls.wm.atom('_NET_ACTIVE_WINDOW'),
                            cls.wm.atom('WINDOW'), 32, 0, C.byref(value), 1)
        lib.XRaiseWindow(cls.wm.display, window)
        lib.XSetInputFocus(cls.wm.display, window, 1, 0)
        lib.XFlush(cls.wm.display)

    @classmethod
    def spin(cls, duration):
        deadline = time.monotonic() + duration
        while time.monotonic() < deadline:
            while cls.wm.lib.XPending(cls.wm.display):
                event = Event()
                cls.wm.lib.XNextEvent(cls.wm.display, C.byref(event))
                if event.client.type == 33 and event.client.message_type == cls.wm.atom('_NET_ACTIVE_WINDOW'):
                    cls.set_focus(event.client.window)
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            time.sleep(.005)

    @classmethod
    def tearDownClass(cls):
        cls.target.destroy()
        if cls.app.window:
            cls.app.window.destroy()
        cls.app.quit()
        sys.excepthook = cls.old_excepthook

    def setUp(self):
        self.app.hide()
        self.set_focus(self.target_id)
        self.entry.grab_focus()
        self.entry.set_text('')
        self.spin(.1)

    def tearDown(self):
        self.assertEqual(self.callback_errors, [], 'Exception in a GTK callback')

    def test_00_clipboard_changes_are_recorded(self):
        self.app.clipboard.set_text('background capture Сәлем', -1)
        self.spin(.3)
        self.assertEqual(self.app.history.items()[0].text, 'background capture Сәлем')

    def key(self, name, pressed):
        self.wm.test.XTestFakeKeyEvent(self.wm.display, self.wm.keycode(name), pressed, 0)
        self.wm.lib.XFlush(self.wm.display)

    def chord(self, *names):
        for name in names:
            self.key(name, True)
        for name in reversed(names):
            self.key(name, False)
        self.spin(.1)

    def open_with(self, item):
        self.app.hide()
        self.app.toggle()
        self.spin(.2)
        self.set_focus(self.app.window.get_window().get_xid())
        self.app.search.set_text(item.text if item.kind == 'text' else '')
        self.spin(.25)

    def test_01_click_older_text_uses_clipboard_instead_of_primary(self):
        primary = Gtk.Clipboard.get(Gdk.SELECTION_PRIMARY)
        primary.set_text('30', -1)
        older = self.app.history.add('text', 'Ескі мәтін — дұрыс таңдау'.encode())
        self.app.clipboard.set_text('newest clipboard item', -1)
        self.spin(.2)
        self.open_with(older)
        row = self.app.rows.get_row_at_index(0)
        self.assertEqual(row.item.id, older.id)
        # Real mouse click, including GTK row activation and focus return.
        wx, wy = self.app.window.get_position()
        allocation = row.get_allocation()
        rx, ry = row.translate_coordinates(self.app.window, 25, allocation.height // 2)
        test = self.wm.test
        test.XTestFakeMotionEvent.argtypes = [C.c_void_p, C.c_int, C.c_int, C.c_int, C.c_ulong]
        test.XTestFakeButtonEvent.argtypes = [C.c_void_p, C.c_uint, C.c_int, C.c_ulong]
        test.XTestFakeMotionEvent(self.wm.display, -1, wx + rx, wy + ry, 0)
        for state in (True, False):
            test.XTestFakeButtonEvent(self.wm.display, 1, state, 0)
        self.wm.lib.XFlush(self.wm.display)
        self.spin(.7)
        self.assertEqual(self.entry.get_text(), older.text)
        self.assertEqual(self.app.clipboard.wait_for_text(), older.text)
        self.assertEqual(primary.wait_for_text(), '30')
        self.assertTrue(self.app.window.get_visible())
        self.assertEqual(self.app.x11.active(), self.app.window.get_window().get_xid())

    def test_02_enter_activates_and_pastes(self):
        item = self.app.history.add('text', b'keyboard choice')
        self.open_with(item)
        self.app.search.grab_focus()
        self.chord('Return')
        self.spin(.5)
        self.assertEqual(self.entry.get_text(), item.text)

    def test_03_escape_does_not_paste(self):
        item = self.app.history.add('text', b'cancel me')
        self.open_with(item)
        self.chord('Escape')
        self.spin(.4)
        self.assertFalse(self.app.window.get_visible())
        self.assertEqual(self.entry.get_text(), '')
        self.assertEqual(self.app.x11.active(), self.target_id)

    def test_04_waits_for_super_release(self):
        item = self.app.history.add('text', b'wait for modifier')
        self.open_with(item)
        self.key('Super_L', True)
        try:
            self.app.choose(item)
            self.spin(.3)
            self.assertEqual(self.entry.get_text(), '')
        finally:
            self.key('Super_L', False)
        self.spin(.5)
        self.assertEqual(self.entry.get_text(), item.text)

    def test_05_image_remains_in_clipboard(self):
        pixbuf = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, True, 8, 12, 9)
        pixbuf.fill(0x386ffaff)
        ok, data = pixbuf.save_to_bufferv('png', [], [])
        self.assertTrue(ok)
        item = self.app.history.add('image', bytes(data))
        self.open_with(item)
        self.app.choose(item)
        self.spin(.6)
        received = self.app.clipboard.wait_for_image()
        self.assertEqual((received.get_width(), received.get_height()), (12, 9))
        self.assertEqual(self.app.history.items()[0].kind, 'image')

    def test_06_focus_change_never_pastes_into_other_window(self):
        item = self.app.history.add('text', b'must not reach another window')
        self.open_with(item)
        self.app.choose(item)
        self.spin(.05)
        other = Gtk.Window(title='Other isolated window')
        other_entry = Gtk.Entry()
        other.add(other_entry)
        other.show_all()
        self.spin(.05)
        self.set_focus(other.get_window().get_xid())
        other_entry.grab_focus()
        self.spin(1.7)
        self.assertEqual(other_entry.get_text(), '')
        self.assertEqual(self.entry.get_text(), '')
        other.destroy()

    def open_picker(self, kind, query=''):
        self.app.hide()
        self.app.toggle()
        self.spin(.15)
        self.set_focus(self.app.window.get_window().get_xid())
        self.app.set_tab(kind)
        self.app.search.set_text(query)
        self.spin(.25)

    def test_07_emoji_click_preserves_zwj_and_recent(self):
        self.open_picker('emoji', '👩‍💻')
        child = next(child for child in self.app.grid.get_children() if child.choice.text == '👩‍💻')
        wx, wy = self.app.window.get_position()
        rx, ry = child.translate_coordinates(self.app.window, 20, 20)
        self.wm.test.XTestFakeMotionEvent(self.wm.display, -1, wx + rx, wy + ry, 0)
        for state in (True, False):
            self.wm.test.XTestFakeButtonEvent(self.wm.display, 1, state, 0)
        self.wm.lib.XFlush(self.wm.display)
        self.spin(.6)
        self.assertEqual(self.entry.get_text(), '👩‍💻')
        self.assertEqual(self.app.clipboard.wait_for_text(), '👩‍💻')
        self.assertEqual(self.app.history.recent_choices()[0], ('emoji', '👩‍💻'))

    def test_08_kaomoji_enter_pastes_complete_text(self):
        value = r'¯\_(ツ)_/¯'
        self.open_picker('kaomoji', value)
        self.app.search.grab_focus()
        self.chord('Return')
        self.spin(.5)
        self.assertEqual(self.entry.get_text(), value)

    def test_09_symbol_search_and_recent_are_separate_from_copies(self):
        self.open_picker('symbol', '₸')
        self.app.search.grab_focus()
        self.chord('Return')
        self.spin(.5)
        self.assertEqual(self.entry.get_text(), '₸')
        self.app.clipboard.set_text('clipboard item is not a recent symbol', -1)
        self.spin(.2)
        self.set_focus(self.target_id)
        self.open_picker('recent')
        self.assertEqual(self.app.grid.get_child_at_index(0).choice.text, '₸')
        self.assertNotIn('clipboard item is not a recent symbol',
                         [child.choice.text for child in self.app.grid.get_children()])

    def test_10_paging_and_keyboard_tabs_keep_widget_count_bounded(self):
        self.open_picker('emoji')
        self.assertEqual(len(self.app.grid.get_children()), PAGE_SIZE)
        first = self.app.grid.get_child_at_index(0).choice.text
        self.app.change_page(1)
        self.assertEqual(len(self.app.grid.get_children()), PAGE_SIZE)
        self.assertNotEqual(self.app.grid.get_child_at_index(0).choice.text, first)
        self.app.set_tab('recent')
        self.chord('Control_L', 'Tab')
        self.assertEqual(self.app.active_tab, 'emoji')
        self.chord('Control_L', 'Shift_L', 'Tab')
        self.assertEqual(self.app.active_tab, 'recent')
        self.assertEqual(len(self.app.tab_buttons), 5)
        self.app.hide()
        self.set_focus(self.target_id)
        self.app.toggle()
        self.spin(.15)
        self.assertEqual(self.app.active_tab, 'clipboard')

    def test_11_category_popup_and_empty_search(self):
        self.open_picker('emoji')
        category = self.app.catalog.categories('emoji')[-1]
        self.app.category.set_active_id(category)
        self.spin(.15)
        self.assertTrue(all(child.choice.category == category for child in self.app.grid.get_children()))
        self.app.search.set_text('no-result-for-this-query-xyz')
        self.spin(.2)
        self.assertEqual(len(self.app.grid.get_children()), 0)
        self.assertTrue(self.app.empty_picker.get_visible())
        self.assertFalse(self.app.pager.get_visible())

    def test_12_multiple_emoji_clicks_keep_panel_open_and_original_target(self):
        self.open_picker('emoji')
        panel = self.app.window.get_window().get_xid()
        expected = ''
        for value in ('😀', '😁'):
            child = next(child for child in self.app.grid.get_children() if child.choice.text == value)
            wx, wy = self.app.window.get_position()
            rx, ry = child.translate_coordinates(self.app.window, 20, 20)
            self.wm.test.XTestFakeMotionEvent(self.wm.display, -1, wx + rx, wy + ry, 0)
            for pressed in (True, False):
                self.wm.test.XTestFakeButtonEvent(self.wm.display, 1, pressed, 0)
            self.wm.lib.XFlush(self.wm.display)
            self.spin(.6)
            expected += value
            self.assertEqual(self.entry.get_text(), expected)
            self.assertTrue(self.app.window.get_visible())
            self.assertEqual(self.app.x11.active(), panel)
            self.assertEqual(self.app.target, self.target_id)
            self.assertEqual(self.app.active_tab, 'emoji')

    def test_13_outside_focus_after_paste_closes_panel(self):
        item = self.app.history.add('text', b'keep open until outside focus')
        self.open_with(item)
        self.app.choose(item)
        self.spin(.6)
        self.assertTrue(self.app.window.get_visible())
        self.assertEqual(self.entry.get_text(), item.text)
        self.set_focus(self.target_id)
        self.spin(.2)
        self.assertFalse(self.app.window.get_visible())
        self.assertFalse(self.app._paste_in_progress)

    def test_14_dismiss_cancels_pending_paste_and_refocus(self):
        item = self.app.history.add('text', b'must not paste after dismissal')
        self.open_with(item)
        self.app.choose(item)
        self.spin(.05)
        self.app.hide(restore=True)
        self.spin(.5)
        self.assertEqual(self.entry.get_text(), '')
        self.assertFalse(self.app.window.get_visible())
        self.assertEqual(self.app.x11.active(), self.target_id)

    def test_15_active_window_metadata_without_input_focus_does_not_paste(self):
        item = self.app.history.add('text', b'never paste into the search field')
        self.open_with(item)
        panel = self.app.window.get_window().get_xid()
        original = self.app.x11.activate
        def metadata_only(window):
            value = C.c_ulong(window)
            self.wm.lib.XChangeProperty(self.wm.display, self.wm.root, self.wm.atom('_NET_ACTIVE_WINDOW'),
                self.wm.atom('WINDOW'), 32, 0, C.byref(value), 1)
            self.wm.lib.XFlush(self.wm.display)
        self.app.x11.activate = metadata_only
        try:
            self.app.choose(item)
            self.spin(.35)
            self.assertEqual(self.app.x11.active(), self.target_id)
            self.assertTrue(self.app.x11.focus_is_within(panel))
            self.assertEqual(self.entry.get_text(), '')
            self.assertEqual(self.app.search.get_text(), item.text)
        finally:
            self.app.x11.activate = original
            self.app.hide(restore=True)

    def test_16_picker_choices_never_enter_clipboard_history(self):
        before = [(item.id, item.data) for item in self.app.history.items()]
        for kind, text in (('emoji', '🥳'), ('kaomoji', r'¯\_(ツ)_/¯'), ('symbol', '₸')):
            self.open_picker(kind, text)
            self.app.choose_choice(self.app.catalog.find(kind, text))
            self.spin(.5)
            self.assertEqual([(item.id, item.data) for item in self.app.history.items()], before)
            self.assertEqual(self.app.clipboard.wait_for_text(), text)

    def test_17_selecting_history_neither_reorders_nor_readds_removed_items(self):
        item = self.app.history.add('text', b'old history item')
        self.app.history.add('text', b'new history item')
        before = [entry.id for entry in self.app.history.items()]
        self.open_with(item)
        self.app.choose(item)
        self.spin(.5)
        self.assertEqual([entry.id for entry in self.app.history.items()], before)
        self.app.history.remove(item.id)
        self.app.choose(item)
        self.spin(.5)
        self.assertNotIn(item.id, [entry.id for entry in self.app.history.items()])

    def test_18_external_copy_of_same_emoji_is_still_captured(self):
        value = '🐼'
        self.open_picker('emoji', value)
        self.app.choose_choice(self.app.catalog.find('emoji', value))
        self.spin(.5)
        before = self.app.history.count()
        script = ('import gi,sys; gi.require_version("Gtk","3.0"); '
                  'from gi.repository import Gtk,Gdk; '
                  'Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(sys.argv[1],-1); Gtk.main()')
        other = subprocess.Popen(['/usr/bin/python3', '-c', script, value],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            self.spin(.6)
            self.assertEqual(self.app.history.count(), before + 1)
            self.assertEqual(self.app.history.items()[0].text, value)
        finally:
            other.terminate()
            other.wait(timeout=3)

    def test_19_startup_snapshot_of_retained_picker_content_is_not_a_copy(self):
        value = '🤖'
        self.open_picker('emoji', value)
        self.app.choose_choice(self.app.catalog.find('emoji', value))
        self.spin(.5)
        before = self.app.history.count()
        owner = self.app._published_owner
        try:
            self.app._published_owner = 0
            self.app.capture()
            self.spin(.3)
            self.assertEqual(self.app.history.count(), before)
        finally:
            self.app._published_owner = owner

    def test_20_standalone_terminal_padding_is_emoji_only_and_not_history(self):
        before = self.app.history.count()
        for kind, value, expected in (('emoji', '🫠', '🫠 '), ('symbol', '₸', '₸')):
            self.open_picker(kind, value)
            self.app.target_class = 'gnome-terminal-server Gnome-terminal'
            self.app.choose_choice(self.app.catalog.find(kind, value))
            self.spin(.5)
            self.assertEqual(self.app.clipboard.wait_for_text(), expected)
            self.assertEqual(self.app.history.count(), before)


if __name__ == '__main__':
    unittest.main(verbosity=2)
