"""Real EWMH stacking and native title drag, on an isolated display only."""
import ctypes as C
import os
from pathlib import Path
import sys
import unittest
from test_rust_runtime import RustRuntime, Gdk

@unittest.skipUnless(os.environ.get('WINV_TEST_WM'), 'set WINV_TEST_WM to Openbox')
class WindowManager(RustRuntime):
    real_wm = True

    def property32(self, window, name):
        actual,count,left=C.c_ulong(),C.c_ulong(),C.c_ulong()
        fmt,data=C.c_int(),C.c_void_p()
        self.wm.lib.XGetWindowProperty(self.wm.display,window,self.wm.atom(name),0,1024,False,0,
            C.byref(actual),C.byref(fmt),C.byref(count),C.byref(left),C.byref(data))
        try:return list(C.cast(data,C.POINTER(C.c_ulong))[:count.value]) if data else []
        finally:
            if data:self.wm.lib.XFree(data)

    def position(self):
        lib=self.wm.lib
        lib.XTranslateCoordinates.argtypes=[C.c_void_p,C.c_ulong,C.c_ulong,C.c_int,C.c_int,C.POINTER(C.c_int),C.POINTER(C.c_int),C.POINTER(C.c_ulong)]
        x,y,child=C.c_int(),C.c_int(),C.c_ulong()
        lib.XTranslateCoordinates(self.wm.display,self.panel,self.wm.root,0,0,C.byref(x),C.byref(y),C.byref(child))
        return x.value,y.value

    def test_panel_stays_above_target_without_unmapping(self):
        self.clipboard.set_text('stable panel payload',-1);self.spin(.25)
        before=self.rows();self.open('stable panel')
        self.assertIn(self.wm.atom('_NET_WM_STATE_ABOVE'),self.property32(self.panel,'_NET_WM_STATE'))
        self.wm.lib.XSelectInput(self.wm.display,self.panel,1<<17)
        self.wm.lib.XFlush(self.wm.display)
        self.spin(.1)
        initial=self.position()
        type(self).observed_events=[]
        violations=[]
        def sample():
            stack=self.property32(self.wm.root,'_NET_CLIENT_LIST_STACKING')
            if self.panel in stack and self.target_id in stack and stack.index(self.panel)<stack.index(self.target_id):
                violations.append(stack)
        type(self).sample_hook=staticmethod(sample)
        try:
            for _ in range(3):
                self.chord('Return');self.spin(.6)
                self.assertTrue(self.status()['visible'])
                self.assertEqual(self.wm.active(),self.panel)
            self.assertEqual(self.entry.get_text(),'stable panel payload'*3)
            self.assertEqual(self.rows(),before)
            self.assertEqual(self.position(),initial)
            self.assertFalse(violations,'The target covered the panel during paste')
            self.assertNotIn(18,self.observed_events,'Panel unmapped during paste')
            self.assertNotIn(19,self.observed_events,'Panel remapped during paste')
        finally:
            del type(self).sample_hook
            del type(self).observed_events

    def test_native_title_drag_and_reopen_remember_position(self):
        self.open()
        x,y=self.position()
        test=self.wm.test
        test.XTestFakeMotionEvent.argtypes=[C.c_void_p,C.c_int,C.c_int,C.c_int,C.c_ulong]
        test.XTestFakeButtonEvent.argtypes=[C.c_void_p,C.c_uint,C.c_int,C.c_ulong]
        def motion(px,py):
            test.XTestFakeMotionEvent(self.wm.display,-1,px,py,0)
            self.wm.lib.XFlush(self.wm.display);self.spin(.1)
        motion(x+80,y+26)
        test.XTestFakeButtonEvent(self.wm.display,1,True,0);self.wm.lib.XFlush(self.wm.display);self.spin(.1)
        for offset in (15,40,80,120):motion(x+80-offset,y+26+offset//3)
        test.XTestFakeButtonEvent(self.wm.display,1,False,0);self.wm.lib.XFlush(self.wm.display);self.spin(.25)
        moved=self.position()
        self.assertNotEqual(moved,(x,y),'The native title handle did not move the panel')
        self.assertTrue(self.status()['visible'])
        root=Gdk.get_default_root_window()
        Gdk.pixbuf_get_from_window(root,0,0,root.get_width(),root.get_height()).savev(
            str(Path(os.environ['XDG_DATA_HOME'])/'moved-panel.png'),'png',[],[])
        self.chord('Escape');self.spin(.15)
        self.open()
        self.assertEqual(self.position(),moved)
        self.set_focus(self.target_id);self.spin(.2)
        self.assertFalse(self.status()['visible'])

if __name__=='__main__':
    suite=unittest.TestSuite(WindowManager(name) for name in (
        'test_panel_stays_above_target_without_unmapping',
        'test_native_title_drag_and_reopen_remember_position',
        'test_07_first_arrow_enters_clipboard_results',
        'test_08_clipboard_arrows_stay_on_items_and_restore_after_paste',
        'test_09_grid_arrows_enter_tiles_and_stay_at_edges',
        'test_10_arrows_from_toolbar_empty_results_and_search_editing'))
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(not result.wasSuccessful())
