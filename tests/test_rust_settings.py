"""Settings through real GTK accessibility, XTest and an isolated Openbox WM."""
import ctypes as C
import gi
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest

os.environ.pop('NO_AT_BRIDGE',None)
os.environ['GTK_A11Y']='atspi'
gi.require_version('Atspi','2.0')
from gi.repository import Atspi
from test_rust_runtime import RustRuntime, BIN, Gdk

@unittest.skipUnless(os.environ.get('WINV_TEST_WM'),'set WINV_TEST_WM to Openbox')
class SettingsIntegration(RustRuntime):
    real_wm=True
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.defaults=json.loads(subprocess.check_output([str(BIN),'--status'],text=True))['preferences']
        cls.settings_path=Path(os.environ['XDG_CONFIG_HOME'])/'winv-clipboard/settings.json'

    def walk(self,node,depth=0):
        try:
            yield node
            if depth<15:
                for i in range(node.get_child_count()):
                    child=node.get_child_at_index(i)
                    if child is not None:yield from self.walk(child,depth+1)
        except Exception:return
    def find(self,text,role=None,timeout=3):
        end=time.monotonic()+timeout
        while True:
            for node in self.walk(Atspi.get_desktop(0)):
                try:
                    if (node.get_name()==text or node.get_description()==text) and (role is None or node.get_role_name()==role):return node
                except Exception:pass
            if time.monotonic()>end:self.fail('Accessible control not found: '+text)
            self.spin(.08)
    def action(self,text):
        node=self.find(text)
        action=node.get_action_iface()
        self.assertIsNotNone(action,text)
        self.assertTrue(action.do_action(0),text)
        # GtkButton's accessibility activation includes a short press animation
        # before clicked is emitted; wait for that action before the next one.
        self.spin(.4)
    def click_control(self,node):
        x,y,width,height=self.screen_rect(node)
        self.motion(x+width/2,y+height/2);self.button(True);self.button(False)
    def screen_rect(self,node):
        # GTK 4.14 exposes window-relative accessibility coordinates; its
        # screen-relative origin is 0,0. Translate through the real X11 client.
        rect=node.get_component_iface().get_extents(Atspi.CoordType.WINDOW)
        lib=self.wm.lib
        lib.XTranslateCoordinates.argtypes=[C.c_void_p,C.c_ulong,C.c_ulong,C.c_int,C.c_int,C.POINTER(C.c_int),C.POINTER(C.c_int),C.POINTER(C.c_ulong)]
        x,y,child=C.c_int(),C.c_int(),C.c_ulong()
        lib.XTranslateCoordinates(self.wm.display,self.wm.active(),self.wm.root,0,0,C.byref(x),C.byref(y),C.byref(child))
        return rect.x+x.value,rect.y+y.value,rect.width,rect.height
    def settings(self):
        self.cli('--settings');self.spin(.3)
        self.assertTrue(self.status()['settings_visible'])
        self.find('WinV Clipboard Settings','frame')
    def close_settings(self):
        self.action('Close');self.spin(.1)
        self.assertFalse(self.status()['settings_visible'])
    def record(self,chord):
        self.action('Change panel shortcut')
        self.find('Set keyboard shortcut','frame')
        self.chord(*chord);self.spin(.1)
        self.chord('Return');self.spin(.15)
        self.assertTrue(self.status()['settings_visible'])
    def restart(self):
        self.cli('--quit');self.service.wait(timeout=5)
        type(self).service=subprocess.Popen([str(BIN),'--background'],stdout=self.log,stderr=self.log,env={**os.environ,'GSK_RENDERER':'cairo'})
        self.spin(.7);self.assertIsNone(self.service.poll())
    def reset(self):
        self.settings();self.action('Reset defaults');self.action('Apply')
        self.assertEqual(self.status()['preferences'],self.defaults)
        self.close_settings()
    def setUp(self):
        # Discard a previous test's unsaved editor/recorder even if it failed.
        if self.status()['settings_visible']:self.restart()
        super().setUp()
        if self.status()['preferences']!=self.defaults or not self.settings_path.exists():self.reset()
    def motion(self,x,y):
        test=self.wm.test
        test.XTestFakeMotionEvent.argtypes=[C.c_void_p,C.c_int,C.c_int,C.c_int,C.c_ulong]
        test.XTestFakeMotionEvent(self.wm.display,-1,int(x),int(y),0)
        self.wm.lib.XFlush(self.wm.display);self.spin(.08)
    def button(self,pressed):
        test=self.wm.test;test.XTestFakeButtonEvent.argtypes=[C.c_void_p,C.c_uint,C.c_int,C.c_ulong]
        test.XTestFakeButtonEvent(self.wm.display,1,pressed,0)
        self.wm.lib.XFlush(self.wm.display);self.spin(.1)
    def drag_clipboard_first(self):
        grips=[node for node in self.walk(Atspi.get_desktop(0)) if node.get_name()=='Drag to reorder']
        self.assertEqual(len(grips),5)
        sx,sy,sw,sh=self.screen_rect(grips[4])
        tx,ty,_,_=self.screen_rect(grips[0])
        x,y=sx+sw/2,sy+sh/2
        tx,ty=tx+45,ty+1
        self.motion(x,y);self.button(True)
        for fraction in (.1,.3,.5,.75,1):self.motion(x+(tx-x)*fraction,y+(ty-y)*fraction)
        self.button(False);self.spin(.25)

    def test_00_direct_shortcuts_and_tab_switch(self):
        self.set_focus(self.target_id);self.spin(.1)
        self.chord('Super_L','period');self.spin(.25)
        self.assertEqual(self.status()['active_tab'],'emoji');self.assertTrue(self.status()['visible'])
        self.type('melting face');self.chord('Return');self.spin(.6)
        self.assertEqual(self.entry.get_text(),'🫠');self.assertTrue(self.status()['visible'])
        self.chord('Super_L','v');self.spin(.2);self.assertFalse(self.status()['visible'])
        self.chord('Super_L','v');self.spin(.25);self.assertEqual(self.status()['active_tab'],'clipboard')
        self.chord('Super_L','period');self.spin(.2);self.assertEqual(self.status()['active_tab'],'emoji')
        self.chord('Super_L','period');self.spin(.2);self.assertFalse(self.status()['visible'])

    def test_01_edit_order_visibility_default_shortcut_and_restart(self):
        self.settings();self.drag_clipboard_first()
        self.action('Move Emoji up');self.action('Move Emoji up')
        self.action('Show Symbols tab')
        combo=self.find('Default tab','combo box')
        self.click_control(combo);self.chord('Home');self.chord('Return')
        self.record(('Control_L','Alt_L','j'))
        self.action('Apply')
        status=self.status();preferences=status['preferences']
        self.assertEqual(status['tabs'],['emoji','clipboard','recent','kaomoji'])
        self.assertEqual(preferences['default_tab'],'emoji')
        self.assertEqual(preferences['panel_shortcut'],'<Control><Alt>j')
        self.assertEqual(self.settings_path.stat().st_mode&0o777,0o600)
        self.close_settings();self.set_focus(self.target_id);self.spin(.1)
        self.chord('Control_L','Alt_L','j');self.spin(.25);self.assertEqual(self.status()['active_tab'],'emoji')
        self.chord('Control_L','Tab');self.assertEqual(self.status()['active_tab'],'clipboard')
        self.chord('Escape');self.chord('Super_L','v');self.spin(.2);self.assertFalse(self.status()['visible'])
        result=subprocess.run([str(BIN),'--tab','symbol'],capture_output=True,text=True,timeout=5)
        self.assertNotEqual(result.returncode,0);self.assertIn('hidden',result.stderr)
        self.restart();self.assertEqual(self.status()['preferences'],preferences)
        self.set_focus(self.target_id);self.spin(.1);self.chord('Control_L','Alt_L','j');self.spin(.25)
        self.assertEqual(self.status()['active_tab'],'emoji');self.assertTrue(self.status()['visible'])
        self.chord('Escape');self.reset()

    def test_02_conflict_and_cancel_keep_working_shortcuts(self):
        lib=self.wm.lib
        lib.XGrabKey.argtypes=[C.c_void_p,C.c_int,C.c_uint,C.c_ulong,C.c_int,C.c_int,C.c_int]
        lib.XUngrabKey.argtypes=[C.c_void_p,C.c_int,C.c_uint,C.c_ulong]
        code=self.wm.keycode('F11')
        lib.XGrabKey(self.wm.display,code,64,self.wm.root,False,1,1);lib.XSync(self.wm.display,False)
        before=self.settings_path.read_bytes()
        try:
            self.settings();self.record(('Super_L','F11'));self.action('Apply')
            self.assertEqual(self.status()['preferences'],self.defaults)
            self.assertEqual(self.settings_path.read_bytes(),before)
            messages=[node.get_name() for node in self.walk(Atspi.get_desktop(0))]
            self.assertTrue(any('already in use' in message for message in messages))
            self.record(('Super_L','period'));self.action('Apply')
            self.assertEqual(self.status()['preferences'],self.defaults)
            self.assertEqual(self.settings_path.read_bytes(),before)
            self.action('Change panel shortcut');self.find('Set keyboard shortcut','frame')
            self.chord('Escape');self.spin(.2);self.close_settings()
        finally:
            lib.XUngrabKey(self.wm.display,code,64,self.wm.root);lib.XSync(self.wm.display,False)
        self.set_focus(self.target_id);self.spin(.1);self.chord('Super_L','period');self.spin(.2)
        self.assertTrue(self.status()['visible']);self.assertEqual(self.status()['active_tab'],'emoji')
        self.chord('Escape')

    def test_03_hidden_emoji_disables_binding_and_reset_restores_it(self):
        self.settings();self.action('Show Emoji tab');self.action('Apply');self.close_settings()
        self.assertNotIn('emoji',self.status()['tabs'])
        self.set_focus(self.target_id);self.spin(.1);self.chord('Super_L','period');self.spin(.2)
        self.assertFalse(self.status()['visible'])
        self.reset();self.set_focus(self.target_id);self.spin(.1);self.chord('Super_L','period');self.spin(.2)
        self.assertTrue(self.status()['visible']);self.assertEqual(self.status()['active_tab'],'emoji')
        self.chord('Escape')
        root=Gdk.get_default_root_window();self.settings()
        Gdk.pixbuf_get_from_window(root,0,0,root.get_width(),root.get_height()).savev(str(Path(os.environ['XDG_DATA_HOME'])/'settings.png'),'png',[],[])
        self.close_settings()
        self.assertNotIn('panicked at',self.log_path.read_text());self.assertNotIn('CRITICAL',self.log_path.read_text())

    def test_04_write_failure_restores_shortcuts(self):
        before=self.settings_path.read_bytes()
        self.settings_path.unlink();self.settings_path.mkdir()
        try:
            self.settings();self.record(('Control_L','Alt_L','j'));self.action('Apply')
            self.assertEqual(self.status()['preferences'],self.defaults)
            self.assertTrue(self.settings_path.is_dir())
            messages=[node.get_name() for node in self.walk(Atspi.get_desktop(0))]
            self.assertTrue(any('Could not save settings' in message for message in messages))
            self.close_settings();self.set_focus(self.target_id);self.spin(.1)
            self.chord('Super_L','period');self.spin(.2)
            self.assertTrue(self.status()['visible']);self.assertEqual(self.status()['active_tab'],'emoji')
            self.chord('Escape')
        finally:
            self.settings_path.rmdir();self.settings_path.write_bytes(before);self.settings_path.chmod(0o600)

if __name__=='__main__':
    suite=unittest.TestSuite(SettingsIntegration(name) for name in (
        'test_00_direct_shortcuts_and_tab_switch',
        'test_01_edit_order_visibility_default_shortcut_and_restart',
        'test_02_conflict_and_cancel_keep_working_shortcuts',
        'test_03_hidden_emoji_disables_binding_and_reset_restores_it',
        'test_04_write_failure_restores_shortcuts'))
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(not result.wasSuccessful())
