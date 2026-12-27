"""Black-box tests of the Rust executable. Never use the real desktop.
Python/GTK3 is an independent external clipboard owner and paste target only.
"""
import ctypes as C
import gi
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import unittest

gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, Gdk, GdkPixbuf, Gio, GLib
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from legacy.python.x11 import Event, X11

ROOT = Path(__file__).resolve().parents[1]
BIN = Path(os.environ.get('WINV_RUST_BINARY', ROOT / 'target/debug/winv-clipboard'))

@unittest.skipUnless(os.environ.get('WINV_ISOLATED') == '1', 'isolated Xvfb required')
class RustRuntime(unittest.TestCase):
    real_wm = False
    @classmethod
    def setUpClass(cls):
        result=subprocess.run([str(BIN),'--status'],capture_output=True,text=True,timeout=5)
        assert result.returncode==0,result.stderr
        assert json.loads(result.stdout)['running'] is False
        cls.wm = X11()
        lib=cls.wm.lib
        lib.XSelectInput.argtypes=[C.c_void_p,C.c_ulong,C.c_long]
        lib.XPending.argtypes=[C.c_void_p]
        lib.XNextEvent.argtypes=[C.c_void_p,C.POINTER(Event)]
        lib.XSetInputFocus.argtypes=[C.c_void_p,C.c_ulong,C.c_int,C.c_ulong]
        lib.XRaiseWindow.argtypes=[C.c_void_p,C.c_ulong]
        lib.XChangeProperty.argtypes=[C.c_void_p,C.c_ulong,C.c_ulong,C.c_ulong,C.c_int,C.c_int,C.c_void_p,C.c_int]
        if cls.real_wm:
            cls.wm_log=open(Path(os.environ['XDG_DATA_HOME'])/'window-manager.log','w')
            cls.wm_process=subprocess.Popen([os.environ['WINV_TEST_WM'],'--sm-disable'],
                stdout=cls.wm_log,stderr=cls.wm_log,
                env={**os.environ,'LD_LIBRARY_PATH':os.environ.get('WINV_TEST_WM_LIB',''),
                     'XDG_DATA_DIRS':os.environ.get('WINV_TEST_WM_DATA','/usr/share')})
            cls.spin(.5)
            assert cls.wm_process.poll() is None,'Test window manager exited'
        else:
            lib.XSelectInput(cls.wm.display,cls.wm.root,1<<19)
        lib.XFlush(cls.wm.display)
        cls.target=Gtk.Window(title='External GTK3 target')
        cls.target.set_wmclass('test-target','TestTarget')
        cls.target.set_default_size(500,120)
        cls.entry=Gtk.Entry();cls.target.add(cls.entry);cls.target.show_all();cls.entry.grab_focus()
        cls.clipboard=Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD)
        cls.spin(.1);cls.target_id=cls.target.get_window().get_xid();cls.set_focus(cls.target_id)
        cls.log_path=Path(os.environ['XDG_DATA_HOME'])/'rust.log'
        cls.log=cls.log_path.open('w')
        cls.service=subprocess.Popen([str(BIN),'--background'],stdout=cls.log,stderr=cls.log,env={**os.environ,'GSK_RENDERER':'cairo'})
        cls.spin(.7)
        if cls.service.poll() is not None:
            raise RuntimeError(cls.log_path.read_text())
        cls.db_path=Path(os.environ['XDG_DATA_HOME'])/'winv-clipboard/history.sqlite3'

    @classmethod
    def set_focus(cls,window):
        if cls.real_wm:
            cls.wm.activate(window)
            return
        value=C.c_ulong(window);lib=cls.wm.lib
        lib.XChangeProperty(cls.wm.display,cls.wm.root,cls.wm.atom('_NET_ACTIVE_WINDOW'),cls.wm.atom('WINDOW'),32,0,C.byref(value),1)
        lib.XRaiseWindow(cls.wm.display,window);lib.XSetInputFocus(cls.wm.display,window,1,0);lib.XFlush(cls.wm.display)

    @classmethod
    def spin(cls,duration):
        end=time.monotonic()+duration
        while time.monotonic()<end:
            while cls.wm.lib.XPending(cls.wm.display):
                event=Event();cls.wm.lib.XNextEvent(cls.wm.display,C.byref(event))
                if not cls.real_wm and event.client.type==33 and event.client.message_type==cls.wm.atom('_NET_ACTIVE_WINDOW'):
                    cls.set_focus(event.client.window)
                if hasattr(cls,'observed_events'):cls.observed_events.append(event.client.type)
            while Gtk.events_pending():Gtk.main_iteration_do(False)
            if hasattr(cls,'sample_hook'):cls.sample_hook()
            time.sleep(.005)

    def cli(self,*args):
        result=subprocess.run([str(BIN),*args],capture_output=True,text=True,timeout=5)
        self.assertEqual(result.returncode,0,result.stderr)
        return result.stdout
    def status(self):return json.loads(self.cli('--status'))
    def rows(self):
        with sqlite3.connect(self.db_path) as db:return db.execute('select id,kind,data,used from clips order by used desc').fetchall()
    def chord(self,*names):
        for name in names:self.wm.test.XTestFakeKeyEvent(self.wm.display,self.wm.keycode(name),True,0)
        for name in reversed(names):self.wm.test.XTestFakeKeyEvent(self.wm.display,self.wm.keycode(name),False,0)
        self.wm.lib.XFlush(self.wm.display);self.spin(.08)
    def type(self,text):
        for ch in text:self.chord('space' if ch==' ' else ch)
        self.spin(.2)
    def open(self,query=''):
        self.set_focus(self.target_id);self.entry.grab_focus();self.spin(.1)
        self.cli('--toggle');self.spin(.25)
        self.assertTrue(self.status()['visible']);self.panel=self.wm.active()
        self.assertNotEqual(self.panel,self.target_id)
        self.type(query)
    def setUp(self):
        if self.status()['visible']:self.cli('--toggle')
        self.spin(.12);self.set_focus(self.target_id);self.entry.grab_focus();self.entry.set_text('');self.spin(.08)
    @classmethod
    def tearDownClass(cls):
        subprocess.run([str(BIN),'--quit'],capture_output=True,timeout=5)
        cls.service.wait(timeout=5);cls.target.destroy();cls.log.close()
        print('Rust service log:',cls.log_path)
        if cls.real_wm:
            cls.wm_process.terminate();cls.wm_process.wait(timeout=5);cls.wm_log.close()

    def test_00_native_status_lazy_catalog(self):
        status=self.status();self.assertEqual(status['engine'],'rust');self.assertFalse(status['catalog_loaded'])
        self.assertEqual(len(status['tabs']),5)
    def test_01_older_item_not_primary_and_no_pollution(self):
        Gtk.Clipboard.get(Gdk.SELECTION_PRIMARY).set_text('30',-1)
        self.clipboard.set_text('older correct text',-1);self.spin(.25)
        self.clipboard.set_text('newest text',-1);self.spin(.25)
        before=self.rows();self.open('older')
        # GTK selection may normally update PRIMARY when focus returns; the
        # invariant is that paste reads CLIPBOARD even with PRIMARY="30".
        Gtk.Clipboard.get(Gdk.SELECTION_PRIMARY).set_text('30',-1)
        self.chord('Return');self.spin(.7)
        self.assertEqual(self.entry.get_text(),'older correct text')
        self.assertTrue(self.status()['visible']);self.assertEqual(self.wm.active(),self.panel)
        self.assertEqual(self.rows(),before)
        self.chord('Return');self.spin(.6)
        self.assertEqual(self.entry.get_text(),'older correct textolder correct text')
    def test_02_emoji_editor_unchanged_and_recents_separate(self):
        before=self.rows();self.open();self.chord('Control_L','Tab');self.chord('Control_L','Tab')
        self.assertEqual(self.status()['active_tab'],'emoji')
        self.type('melting face');self.chord('Return');self.spin(.65)
        self.assertEqual(self.entry.get_text(),'🫠');self.assertTrue(self.status()['visible'])
        self.chord('Return');self.spin(.65);self.assertEqual(self.entry.get_text(),'🫠🫠')
        self.assertEqual(self.rows(),before)
        with sqlite3.connect(self.db_path) as db:self.assertIn(('emoji','🫠'),db.execute('select kind,value from recent_choices').fetchall())
        # Explicit external re-copy of precisely the same emoji must be captured.
        self.clipboard.set_text('🫠',-1);self.spin(.3)
        self.assertEqual(self.rows()[0][2],'🫠'.encode())
    def test_03_focus_loss_and_escape_close(self):
        self.open();self.set_focus(self.target_id);self.spin(.25)
        self.assertFalse(self.status()['visible'])
        self.open();self.chord('Escape');self.spin(.2)
        self.assertFalse(self.status()['visible']);self.assertEqual(self.entry.get_text(),'')
    def test_04_external_image_capture(self):
        pix=GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB,True,8,12,12);pix.fill(0x4287ffff)
        self.clipboard.set_image(pix);self.spin(.4)
        self.assertEqual(self.rows()[0][1],'image');self.assertTrue(self.rows()[0][2].startswith(b'\x89PNG'))
    def test_05_exit_has_no_rust_panic(self):
        self.assertIsNone(self.service.poll())
        log=self.log_path.read_text()
        self.assertNotIn('panicked at',log);self.assertNotIn('CRITICAL',log)

    def test_06_real_mouse_selection(self):
        self.clipboard.set_text('mouse selection works',-1);self.spin(.25)
        before=self.rows();self.open('mouse selection')
        lib=self.wm.lib
        lib.XTranslateCoordinates.argtypes=[C.c_void_p,C.c_ulong,C.c_ulong,C.c_int,C.c_int,C.POINTER(C.c_int),C.POINTER(C.c_int),C.POINTER(C.c_ulong)]
        x,y,child=C.c_int(),C.c_int(),C.c_ulong()
        lib.XTranslateCoordinates(self.wm.display,self.panel,self.wm.root,50,174,C.byref(x),C.byref(y),C.byref(child))
        test=self.wm.test
        test.XTestFakeMotionEvent.argtypes=[C.c_void_p,C.c_int,C.c_int,C.c_int,C.c_ulong]
        test.XTestFakeButtonEvent.argtypes=[C.c_void_p,C.c_uint,C.c_int,C.c_ulong]
        test.XTestFakeMotionEvent(self.wm.display,-1,x.value,y.value,0)
        for pressed in (True,False):test.XTestFakeButtonEvent(self.wm.display,1,pressed,0)
        lib.XFlush(self.wm.display);self.spin(.7)
        self.assertEqual(self.entry.get_text(),'mouse selection works')
        self.assertTrue(self.status()['visible']);self.assertEqual(self.rows(),before)

    def test_07_first_arrow_enters_clipboard_results(self):
        self.clipboard.set_text('first arrow clipboard result',-1);self.spin(.25)
        before=self.rows()
        for key in ('Up','Down','Left','Right'):
            with self.subTest(key=key):
                self.entry.set_text('');self.open()
                self.chord(key);self.chord('Return');self.spin(.6)
                self.assertEqual(self.entry.get_text(),'first arrow clipboard result')
                self.assertTrue(self.status()['visible'])
                self.assertEqual(self.status()['active_tab'],'clipboard')
                self.chord('Escape');self.spin(.1)
        self.assertEqual(self.rows(),before)

    def test_08_clipboard_arrows_stay_on_items_and_restore_after_paste(self):
        for text in ('oldest','middle','newest'):
            self.clipboard.set_text('arrow navigation '+text,-1);self.spin(.2)
        before=self.rows();self.open('arrow navigation')
        for key in ('Down','Down','Left','Right'):self.chord(key)
        self.chord('Return');self.spin(.6)
        self.assertEqual(self.entry.get_text(),'arrow navigation middle')
        # The paste round-trip must restore the selected row, not the toolbar.
        for key in ('Up','Up','Left'):self.chord(key)
        self.chord('Return');self.spin(.6)
        self.assertEqual(self.entry.get_text(),'arrow navigation middlearrow navigation newest')
        for _ in range(5):self.chord('Down')
        self.chord('Return');self.spin(.6)
        self.assertEqual(self.entry.get_text(),'arrow navigation middlearrow navigation newestarrow navigation oldest')
        self.assertTrue(self.status()['visible']);self.assertEqual(self.rows(),before)

    def test_09_grid_arrows_enter_tiles_and_stay_at_edges(self):
        before=self.rows()
        for key in ('Up','Down','Left','Right'):
            with self.subTest(key=key):
                self.entry.set_text('');self.open();self.cli('--emoji');self.spin(.2)
                self.chord(key);self.chord('Return');self.spin(.6)
                self.assertEqual(self.entry.get_text(),'😀')
                self.assertEqual(self.status()['active_tab'],'emoji')
                self.chord('Escape');self.spin(.1)
        self.entry.set_text('');self.open();self.cli('--emoji');self.spin(.2)
        for key in ('Down','Up','Left','Right'):self.chord(key)
        self.chord('Return');self.spin(.6)
        self.assertEqual(self.entry.get_text(),'😃')
        self.chord('Left');self.chord('Down');self.chord('Return');self.spin(.6)
        lower_row=self.entry.get_text()[1:]
        self.assertTrue(lower_row);self.assertNotEqual(lower_row,'😀')
        self.chord('Up');self.chord('Return');self.spin(.6)
        self.assertEqual(self.entry.get_text(),'😃'+lower_row+'😀')
        self.assertTrue(self.status()['visible']);self.assertEqual(self.rows(),before)

    def test_10_arrows_from_toolbar_empty_results_and_search_editing(self):
        self.clipboard.set_text('arrow query',-1);self.spin(.25)
        self.open('arow query')
        self.chord('Home');self.chord('Right');self.chord('Right');self.type('r')
        self.chord('Down');self.chord('Return');self.spin(.6)
        self.assertEqual(self.entry.get_text(),'arrow query')
        self.chord('Escape');self.spin(.1);self.entry.set_text('');self.open()
        # Shift+Tab reaches a toolbar button; plain arrows should enter results.
        self.chord('Shift_L','Tab');self.chord('Right');self.chord('Return');self.spin(.6)
        self.assertEqual(self.entry.get_text(),'arrow query')
        self.assertEqual(self.status()['active_tab'],'clipboard')
        self.chord('Escape');self.spin(.1);self.entry.set_text('')
        self.open('no matching arrow results anywhere')
        for key in ('Up','Down','Left','Right'):self.chord(key)
        self.chord('Return');self.spin(.2)
        self.assertTrue(self.status()['visible']);self.assertEqual(self.entry.get_text(),'')

    def test_99_install_and_rollback_preserve_python_history(self):
        import shutil
        directory=self.db_path.parent
        for name in ('app.py','history.py','catalog.py','x11.py','version.py','vscode_config.py','vscode_helper.py'):
            shutil.copy2(ROOT/'legacy/python'/name,directory/name)
        shutil.copytree(ROOT/'data',directory/'data',dirs_exist_ok=True)
        launcher=Path(os.environ['WINV_BIN_DIR'])/'winv-clipboard'
        launcher.parent.mkdir(parents=True,exist_ok=True)
        old_launcher=b'#!/bin/sh\n# Previous Python launcher fixture\n'
        launcher.write_bytes(old_launcher);launcher.chmod(0o755)
        before=[row[:3] for row in self.rows()]
        result=subprocess.run([str(BIN),'--install'],capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertEqual(self.status()['engine'],'rust')
        bus=Gio.bus_get_sync(Gio.BusType.SESSION,None)
        pid=bus.call_sync('org.freedesktop.DBus','/org/freedesktop/DBus',
            'org.freedesktop.DBus','GetConnectionUnixProcessID',
            GLib.Variant('(s)',('org.sayat.WinVClipboard',)),
            GLib.VariantType.new('(u)'),Gio.DBusCallFlags.NONE,3000,None).unpack()[0]
        self.assertEqual(os.getsid(pid),pid,'Installed service must own a separate session')
        self.assertIn('native Rust',launcher.read_text())
        self.assertTrue((directory/'rust-migration.json').exists())
        self.assertCountEqual([row[:3] for row in self.rows()],before)
        self.assertFalse((Path(os.environ['XDG_CONFIG_HOME'])/'Code').exists())
        result=subprocess.run([str(BIN),'--rollback'],capture_output=True,text=True,timeout=15)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.spin(.5)
        self.assertEqual(launcher.read_bytes(),old_launcher)
        self.assertEqual(self.status()['version'],'0.2.2')
        self.assertCountEqual([row[:3] for row in self.rows()],before)

if __name__=='__main__':unittest.main(verbosity=2)
