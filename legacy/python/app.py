#!/usr/bin/python3
"""Win+V clipboard history for GNOME on X11. Runs outside GNOME Shell."""
import json
import logging
import os
from pathlib import Path
import time

import gi
gi.require_version('Gtk', '3.0')
gi.require_version('Gdk', '3.0')
gi.require_version('GdkX11', '3.0')
from gi.repository import Gdk, GdkPixbuf, GdkX11, Gio, GLib, Gtk, Pango

from history import History, Item, MAX_ITEM_BYTES
from x11 import X11, is_terminal, is_vscode
from version import VERSION

LOG = logging.getLogger('winv-clipboard')
PAGE_SIZE = 96
TABS = (
    ('recent', 'Жақында', 'Жақында қолданылғандар', 'document-open-recent-symbolic'),
    ('emoji', 'Эмодзи', 'Эмодзилер', 'face-smile-symbolic'),
    ('kaomoji', 'Каомодзи', 'Каомодзи', '(ツ)'),
    ('symbol', 'Символдар', 'Символдар', 'Ω'),
    ('clipboard', 'Буфер', 'Алмасу буферінің тарихы', 'edit-paste-symbolic'),
)


def image_from_bytes(data):
    loader = GdkPixbuf.PixbufLoader.new_with_type('png')
    loader.write(data)
    loader.close()
    return loader.get_pixbuf()


class ClipboardApp(Gtk.Application):
    def __init__(self):
        super().__init__(application_id='org.sayat.WinVClipboard',
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.window = None
        self.target = 0
        self.target_class = ''
        self.capture_serial = 0
        self.pending = 0
        self.render_pending = 0
        self.own_content = None
        self.active_tab = 'clipboard'
        self.page_index = 0
        self._catalog = None
        self._changing_category = False
        self._paste_in_progress = False
        self._publishing_clipboard = False
        self._published_owner = 0

    @property
    def catalog(self):
        if self._catalog is None:
            from catalog import Catalog
            self._catalog = Catalog()
        return self._catalog

    def do_startup(self):
        Gtk.Application.do_startup(self)
        if not isinstance(Gdk.Display.get_default(), GdkX11.X11Display):
            raise RuntimeError('This version requires an X11 session')
        self.x11 = X11()
        directory = Path(os.environ.get('XDG_DATA_HOME', Path.home() / '.local/share')) / 'winv-clipboard'
        self.data_directory = directory
        self.history = History(directory)
        cache = Path(os.environ.get('XDG_CACHE_HOME', Path.home() / '.cache'))
        self.history.import_indicator(cache / 'clipboard-indicator@tudmotu.com/registry.txt')
        self.clipboard = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        self.clipboard.connect('owner-change', self.capture)
        self.capture()
        self.hold()

    def do_command_line(self, command_line):
        args = command_line.get_arguments()[1:]
        if '--quit' in args:
            if self.pending:
                GLib.source_remove(self.pending)
                self.pending = 0
            self.clipboard.store()
            self.quit()
        elif '--status' in args:
            command_line.print_literal(json.dumps({'running': True, 'version': VERSION, 'items': self.history.count(),
                'display': 'x11', 'tabs': [tab[0] for tab in TABS],
                'catalog_loaded': self._catalog is not None,
                'code_helper_ready': (self.data_directory / 'code-helper-ready').exists()}) + '\n')
        elif '--background' not in args:
            self.toggle()
        return 0

    def capture(self, *events):
        startup_snapshot = not events
        self.capture_serial += 1
        serial = self.capture_serial
        if self._publishing_clipboard or self.owns_clipboard():
            return

        def targets_ready(clipboard, targets, *_):
            if serial != self.capture_serial:
                return
            names = {target.name() for target in (targets or [])}
            # Respect the standard password-manager hint.
            if 'x-kde-passwordManagerHint' in names:
                def hint_ready(cb, selection, unused):
                    if serial == self.capture_serial and selection.get_data() != b'secret':
                        request(names)
                clipboard.request_contents(Gdk.Atom.intern('x-kde-passwordManagerHint', False), hint_ready, None)
            else:
                request(names)

        def save(kind, data):
            if serial != self.capture_serial or self.owns_clipboard():
                return
            try:
                # A clipboard manager can retain our last paste when this
                # process restarts. That initial snapshot is not a new copy.
                if startup_snapshot and Item.create(kind, data).id == self.history.last_published():
                    return
                item = self.history.add(kind, data)
                if item:
                    self.history.mark_published(None)
                    self.queue_render()
            except (ValueError, OSError):
                LOG.warning('Could not store clipboard item')

        def request(names):
            if names.intersection({'UTF8_STRING', 'TEXT', 'STRING', 'text/plain', 'text/plain;charset=utf-8'}):
                self.clipboard.request_text(lambda cb, text, unused:
                    save('text', text.encode('utf-8')) if text else None, None)
            elif any(name.startswith('image/') for name in names):
                def image_ready(cb, pixbuf, unused):
                    if serial != self.capture_serial or pixbuf is None:
                        return
                    if pixbuf.get_byte_length() > MAX_ITEM_BYTES * 4:
                        return
                    ok, data = pixbuf.save_to_bufferv('png', [], [])
                    if ok:
                        save('image', bytes(data))
                self.clipboard.request_image(image_ready, None)

        self.clipboard.request_targets(targets_ready, None)

    def owns_clipboard(self):
        return bool(self._published_owner and self.x11.clipboard_owner() == self._published_owner)

    def make_window(self):
        self.window = Gtk.ApplicationWindow(application=self, title='Таңбалар мен алмасу буфері · Win+V')
        self.window.set_wmclass('winv-clipboard', 'WinVClipboard')
        self.window.set_decorated(False)
        self.window.set_default_size(480, 580)
        self.window.set_resizable(False)
        self.window.set_skip_taskbar_hint(True)
        self.window.set_skip_pager_hint(True)
        self.window.set_keep_above(True)
        self.window.connect('delete-event', lambda *_: (self.hide(restore=True), True)[1])
        self.window.connect('key-press-event', self.on_key)
        self.window.connect('focus-out-event', self.on_focus_out)
        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        panel.set_border_width(14)
        self.window.add(panel)
        header = Gtk.Box(spacing=12)
        title = Gtk.Label(label='Таңбалар мен алмасу буфері', xalign=0)
        title.get_style_context().add_class('title')
        header.pack_start(title, True, True, 0)
        shortcut = Gtk.Label(label='Win + V')
        shortcut.get_style_context().add_class('dim-label')
        header.pack_end(shortcut, False, False, 0)
        panel.pack_start(header, False, False, 0)
        toolbar = Gtk.Box(homogeneous=True)
        toolbar.get_style_context().add_class('linked')
        self.tab_buttons = {}
        group = None
        for key, label, tooltip, icon in TABS:
            button = Gtk.RadioButton.new_from_widget(group)
            if group is None:
                group = button
            button.set_mode(False)
            button.set_tooltip_text(tooltip)
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            if icon.endswith('-symbolic'):
                box.pack_start(Gtk.Image.new_from_icon_name(icon, Gtk.IconSize.LARGE_TOOLBAR), False, False, 0)
            else:
                glyph = Gtk.Label(label=icon)
                glyph.get_style_context().add_class('tab-glyph')
                box.pack_start(glyph, False, False, 0)
            caption = Gtk.Label(label=label)
            caption.get_style_context().add_class('tab-caption')
            box.pack_start(caption, False, False, 0)
            button.add(box)
            toolbar.pack_start(button, True, True, 0)
            self.tab_buttons[key] = button
        panel.pack_start(toolbar, False, False, 0)
        self.search = Gtk.SearchEntry(placeholder_text='Іздеу…')
        self.search.connect('search-changed', self.filter_changed)
        self.search.connect('activate', self.activate_first)
        panel.pack_start(self.search, False, False, 0)
        self.category = Gtk.ComboBoxText()
        self.category.set_no_show_all(True)
        self.category.connect('changed', self.filter_changed)
        panel.pack_start(self.category, False, False, 0)
        self.pages = Gtk.Stack()
        self.pages.set_vexpand(True)
        panel.pack_start(self.pages, True, True, 0)
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.set_min_content_height(300)
        self.pages.add_named(scroll, 'clipboard')
        self.rows = Gtk.ListBox()
        self.rows.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.rows.set_activate_on_single_click(True)
        self.rows.connect('row-activated', lambda _, row: self.choose(row.item))
        empty = Gtk.Label(label='Көшірілген мәтіндер мен суреттер осында көрінеді.')
        empty.set_line_wrap(True)
        empty.set_max_width_chars(35)
        self.rows.set_placeholder(empty)
        empty.show()
        scroll.add(self.rows)
        picker = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.pages.add_named(picker, 'picker')
        self.grid_scroll = Gtk.ScrolledWindow()
        self.grid_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.grid_scroll.set_min_content_height(300)
        self.grid_scroll.set_no_show_all(True)
        picker.pack_start(self.grid_scroll, True, True, 0)
        self.grid = Gtk.FlowBox()
        self.grid.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.grid.set_activate_on_single_click(True)
        self.grid.set_homogeneous(True)
        self.grid.set_column_spacing(4)
        self.grid.set_row_spacing(4)
        self.grid.set_valign(Gtk.Align.START)
        self.grid.connect('child-activated', lambda _, child: self.choose_choice(child.choice))
        self.grid_scroll.add(self.grid)
        self.empty_picker = Gtk.Label()
        self.empty_picker.set_line_wrap(True)
        self.empty_picker.set_max_width_chars(38)
        self.empty_picker.set_justify(Gtk.Justification.CENTER)
        self.empty_picker.set_vexpand(True)
        self.empty_picker.set_no_show_all(True)
        self.empty_picker.get_style_context().add_class('dim-label')
        picker.pack_start(self.empty_picker, True, True, 0)
        self.pager = Gtk.Box(spacing=8)
        self.pager.set_no_show_all(True)
        self.previous_page = Gtk.Button.new_from_icon_name('go-previous-symbolic', Gtk.IconSize.BUTTON)
        self.previous_page.set_tooltip_text('Алдыңғы бет')
        self.previous_page.connect('clicked', lambda *_: self.change_page(-1))
        self.next_page = Gtk.Button.new_from_icon_name('go-next-symbolic', Gtk.IconSize.BUTTON)
        self.next_page.set_tooltip_text('Келесі бет')
        self.next_page.connect('clicked', lambda *_: self.change_page(1))
        self.page_label = Gtk.Label()
        self.page_label.get_style_context().add_class('dim-label')
        self.pager.pack_start(self.previous_page, False, False, 0)
        self.pager.pack_start(self.page_label, True, True, 0)
        self.pager.pack_end(self.next_page, False, False, 0)
        for widget in (self.previous_page, self.next_page, self.page_label):
            widget.show()
        panel.pack_start(self.pager, False, False, 0)
        hint = Gtk.Label(label='Enter → қою   ·   Esc → жабу   ·   Ctrl+Tab → қойынды', xalign=0)
        hint.get_style_context().add_class('dim-label')
        panel.pack_start(hint, False, False, 0)
        css = Gtk.CssProvider()
        css.load_from_data(b'.tab-caption { font-size: 11px; } .tab-glyph { font-size: 19px; } '
                           b'.picker-tile { border-radius: 6px; padding: 5px; } '
                           b'.picker-emoji { font-size: 23px; } .picker-symbol { font-size: 22px; } '
                           b'.picker-kaomoji { font-size: 15px; }')
        Gtk.StyleContext.add_provider_for_screen(self.window.get_screen(), css,
                                                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        for key, button in self.tab_buttons.items():
            button.connect('toggled', lambda button, tab=key: self.set_tab(tab) if button.get_active() else None)
        self.tab_buttons['clipboard'].set_active(True)

    def set_tab(self, tab):
        if tab not in self.tab_buttons:
            raise ValueError('Unknown tab')
        if not self.tab_buttons[tab].get_active():
            self.tab_buttons[tab].set_active(True)
            return
        self.active_tab = tab
        self.page_index = 0
        self._changing_category = True
        self.search.set_text('')
        self.category.remove_all()
        self.category.append('all', 'Барлық санаттар')
        if tab == 'recent':
            for key, label in (('emoji', 'Эмодзилер'), ('kaomoji', 'Каомодзи'), ('symbol', 'Символдар')):
                self.category.append(key, label)
        elif tab != 'clipboard':
            for category in self.catalog.categories(tab):
                self.category.append(category, category)
        self.category.set_active(0)
        self._changing_category = False
        self.pages.set_visible_child_name('clipboard' if tab == 'clipboard' else 'picker')
        self.category.set_visible(tab != 'clipboard')
        self.render()
        self.search.grab_focus()

    def filter_changed(self, *_):
        if not self._changing_category:
            self.page_index = 0
            self.render()

    def change_page(self, direction):
        self.page_index = max(0, self.page_index + direction)
        self.render()
        self.grid_scroll.get_vadjustment().set_value(0)

    def toggle(self):
        if self.window and self.window.get_visible():
            self.hide(restore=True)
            return
        if self.pending:
            GLib.source_remove(self.pending)
            self.pending = 0
        self.target = self.x11.active()
        self.target_class = self.x11.wm_class(self.target)
        if self.window is None:
            self.make_window()
        self.set_tab('clipboard')
        self.search.set_text('')
        self.render()
        display = Gdk.Display.get_default()
        _, x, y = display.get_default_seat().get_pointer().get_position()
        monitor = display.get_monitor_at_point(x, y)
        area = monitor.get_workarea()
        width, height = min(480, area.width), min(580, area.height)
        self.window.set_size_request(width, height)
        self.window.move(max(area.x, min(x + 12, area.x + area.width - width)),
                         max(area.y, min(y + 12, area.y + area.height - height)))
        self.window.show_all()
        self.window.present_with_time(Gtk.get_current_event_time())
        self.search.grab_focus()

    def hide(self, restore=False):
        if self.pending:
            GLib.source_remove(self.pending)
            self.pending = 0
        self._paste_in_progress = False
        if self.window:
            self.window.hide()
        if restore and self.target:
            self.x11.activate(self.target)

    def on_focus_out(self, *_):
        # Ignore delayed focus notifications once a new activation begins.
        GLib.idle_add(self.hide_if_unfocused)
        return False

    def hide_if_unfocused(self):
        if self._paste_in_progress:
            # The paste transaction temporarily lends focus to the target. Its
            # timer handles outside focus changes and returns focus to the panel.
            return False
        if self.window.get_visible() and not self.window.is_active() and not self.category.get_property('popup-shown'):
            self.hide()
        return False

    def on_key(self, _, event):
        if event.state & Gdk.ModifierType.CONTROL_MASK and event.keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
            keys = [tab[0] for tab in TABS]
            step = -1 if event.state & Gdk.ModifierType.SHIFT_MASK else 1
            self.set_tab(keys[(keys.index(self.active_tab) + step) % len(keys)])
            return True
        if event.keyval == Gdk.KEY_Escape:
            self.hide(restore=True)
            return True
        if event.keyval == Gdk.KEY_Down and self.search.has_focus():
            first = self.rows.get_row_at_index(0) if self.active_tab == 'clipboard' else self.grid.get_child_at_index(0)
            if first:
                if self.active_tab == 'clipboard':
                    self.rows.select_row(first)
                else:
                    self.grid.select_child(first)
                first.grab_focus()
                return True
        return False

    def activate_first(self, *_):
        if self.active_tab != 'clipboard':
            selected = self.grid.get_selected_children()
            child = selected[0] if selected else self.grid.get_child_at_index(0)
            if child:
                self.choose_choice(child.choice)
            return
        row = self.rows.get_selected_row() or self.rows.get_row_at_index(0)
        if row:
            self.choose(row.item)

    def queue_render(self):
        if self.window and self.window.get_visible() and self.active_tab == 'clipboard' and not self.render_pending:
            self.render_pending = GLib.idle_add(self.render)

    def render(self):
        self.render_pending = 0
        if self.window is None:
            return False
        if self.active_tab != 'clipboard':
            return self.render_picker()
        self.pager.hide()
        for child in self.rows.get_children():
            child.destroy()
        for item in self.history.items(self.search.get_text()):
            row = Gtk.ListBoxRow()
            row.item = item
            box = Gtk.Box(spacing=8)
            box.set_border_width(10)
            row.add(box)
            if item.kind == 'text':
                label = Gtk.Label(label=item.text[:600], xalign=0, yalign=0.5)
                label.set_line_wrap(True)
                label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
                label.set_lines(3)
                label.set_ellipsize(Pango.EllipsizeMode.END)
                label.set_max_width_chars(37)
                label.set_width_chars(28)
                box.pack_start(label, True, True, 0)
            else:
                try:
                    pixbuf = image_from_bytes(item.data)
                    scale = min(210 / pixbuf.get_width(), 90 / pixbuf.get_height(), 1)
                    thumb = pixbuf.scale_simple(max(1, int(pixbuf.get_width() * scale)),
                                               max(1, int(pixbuf.get_height() * scale)), GdkPixbuf.InterpType.BILINEAR)
                    box.pack_start(Gtk.Image.new_from_pixbuf(thumb), True, True, 0)
                except GLib.Error:
                    self.history.remove(item.id)
                    continue
            remove = Gtk.Button.new_from_icon_name('edit-delete-symbolic', Gtk.IconSize.MENU)
            remove.set_relief(Gtk.ReliefStyle.NONE)
            remove.set_tooltip_text('Тарихтан өшіру')
            remove.connect('clicked', lambda _, key=item.id: self.remove(key))
            box.pack_end(remove, False, False, 0)
            self.rows.add(row)
        self.rows.show_all()
        return False

    def render_picker(self):
        query = self.search.get_text()
        category = self.category.get_active_id()
        category = '' if category in (None, 'all') else category
        if self.active_tab == 'recent':
            choices = []
            for kind, text in self.history.recent_choices():
                choice = self.catalog.find(kind, text)
                if choice and (not category or choice.kind == category) and choice.matches(query):
                    choices.append(choice)
        else:
            choices = self.catalog.search(self.active_tab, query, category)
        total = len(choices)
        self.page_index = min(self.page_index, max(0, (total - 1) // PAGE_SIZE))
        start = self.page_index * PAGE_SIZE
        for child in self.grid.get_children():
            child.destroy()
        columns = 3 if self.active_tab in ('kaomoji', 'recent') else 8
        self.grid.set_min_children_per_line(columns)
        self.grid.set_max_children_per_line(columns)
        for choice in choices[start:start + PAGE_SIZE]:
            child = Gtk.FlowBoxChild()
            child.choice = choice
            child.set_can_focus(True)
            child.set_size_request(40, 44)
            child.set_tooltip_text(choice.text + '\n' + choice.name)
            child.get_style_context().add_class('picker-tile')
            label = Gtk.Label(label=choice.text)
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.set_max_width_chars(14 if columns == 3 else 2)
            label.get_style_context().add_class('picker-' + choice.kind)
            child.add(label)
            self.grid.add(child)
        self.grid.show_all()
        self.grid_scroll.set_visible(bool(total))
        self.empty_picker.set_visible(not total)
        self.empty_picker.set_text('Әзірге бос.\nЭмодзи, каомодзи немесе символ таңдаңыз.'
            if self.active_tab == 'recent' and not query and not category else 'Ештеңе табылмады.')
        self.pager.set_visible(bool(total))
        self.previous_page.set_sensitive(self.page_index > 0)
        self.next_page.set_sensitive(start + PAGE_SIZE < total)
        self.page_label.set_text(f'{start + 1}–{min(start + PAGE_SIZE, total)} / {total}' if total else '')
        return False

    def choose_choice(self, choice):
        self.history.remember_choice(choice.kind, choice.text)
        self.choose(Item.create('text', choice.text.encode('utf-8')), emoji=choice.kind == 'emoji')

    def remove(self, key):
        self.history.remove(key)
        self.render()

    def choose(self, item, emoji=None):
        if self.pending:
            GLib.source_remove(self.pending)
            self.pending = 0
        target, wm_class = self.target, self.target_class
        if emoji is None:
            emoji = (item.kind == 'text' and len(item.data) <= 128
                     and self.catalog.find('emoji', item.text) is not None)
        if emoji and is_terminal(wm_class):
            item = Item.create('text', item.data + b' ')
        code_emoji_gap = (emoji and is_vscode(wm_class)
                          and (self.data_directory / 'code-helper-ready').exists())
        # Publish CLIPBOARD and keep it selected, including for delayed readers.
        # PRIMARY is independent and deliberately stays untouched.
        # Publishing for paste is not a copy operation. Invalidate old capture
        # callbacks and identify our selection owner, rather than suppressing
        # matching text that the user may later copy from another application.
        self.capture_serial += 1
        self._publishing_clipboard = True
        try:
            if item.kind == 'text':
                self.clipboard.set_text(item.text, -1)
            else:
                self.own_content = image_from_bytes(item.data)
                self.clipboard.set_image(self.own_content)
            Gdk.Display.get_default().sync()
            owner = Gdk.selection_owner_get_for_display(Gdk.Display.get_default(), Gdk.SELECTION_CLIPBOARD)
            self._published_owner = (owner.get_xid() if owner and owner.get_window_type() != Gdk.WindowType.FOREIGN else 0)
            self.history.mark_published(item.id)
        finally:
            self._publishing_clipboard = False
        if not target:
            return
        panel = self.window.get_window().get_xid()
        focus_widget = self.window.get_focus()
        self._paste_in_progress = True
        self.x11.activate(target)
        transaction = {'phase': 'waiting', 'ready': time.monotonic() + .15,
                       'deadline': time.monotonic() + 1.5}

        def finish(close=False):
            self.pending = 0
            self._paste_in_progress = False
            if close:
                self.hide()
            return False

        def paste_and_refocus():
            if not self.window.get_visible():
                return finish()
            active = self.x11.active()
            now = time.monotonic()
            # Never take focus back from a third window chosen by the user.
            if active not in (0, target, panel):
                return finish(close=True)
            if now >= transaction['deadline']:
                LOG.warning('Paste skipped or panel focus not restored before timeout')
                return finish(close=active != panel)
            if now < transaction['ready']:
                return True
            if transaction['phase'] == 'waiting':
                if active != target or not self.x11.focus_is_within(target) or self.x11.modifiers_held():
                    return True
                if code_emoji_gap:
                    self.x11.paste_code_emoji()
                else:
                    self.x11.paste(wm_class)
                self.x11.lib.XSync(self.x11.display, False)
                # Give the target application time to handle its paste shortcut
                # before returning focus, while keeping the panel mapped.
                transaction.update(phase='delivered', ready=now + .12, deadline=now + 1)
            elif transaction['phase'] == 'delivered':
                if active == target:
                    self.x11.activate(panel)
                transaction.update(phase='refocusing', ready=now, deadline=now + 1)
            elif active == panel and self.x11.focus_is_within(panel):
                if focus_widget and focus_widget.get_visible() and focus_widget.get_toplevel() == self.window:
                    focus_widget.grab_focus()
                return finish()
            return True

        # Selecting does not hide/unmap the panel. Only the controlled focus
        # transfer for paste is exempt from the usual close-on-focus-loss rule.
        self.pending = GLib.timeout_add(25, paste_and_refocus)


if __name__ == '__main__':
    import sys
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    if sys.platform != 'linux' or os.environ.get('XDG_SESSION_TYPE') == 'wayland':
        sys.exit('This release requires Linux/X11. Wayland and macOS backends are not implemented.')
    raise SystemExit(ClipboardApp().run(sys.argv))
