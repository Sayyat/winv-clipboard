"""Exercise a separate, clean VS Code instance on the isolated display."""
import ctypes as C
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

import websocket
from test_rust_runtime import RustRuntime, Gtk
from legacy.python.vscode_config import with_terminal_paste, with_terminal_emoji_gap
from tools.build_code_helper import build_vsix


class RustVSCode(RustRuntime):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.profile = Path(os.environ['XDG_CONFIG_HOME']) / 'test-code'
        user = cls.profile / 'User'
        user.mkdir(parents=True)
        (user / 'keybindings.json').write_text(with_terminal_emoji_gap(with_terminal_paste('[]')))
        (user / 'settings.json').write_text(json.dumps({
            'workbench.startupEditor': 'none', 'security.workspace.trust.enabled': False,
            'telemetry.telemetryLevel': 'off', 'update.mode': 'none',
            'editor.accessibilitySupport': 'on', 'editor.experimentalEditContextEnabled': False,
            'terminal.integrated.gpuAcceleration': os.environ.get('WINV_TEST_GPU', 'off'),
            'terminal.integrated.shellIntegration.enabled': False,
            'terminal.integrated.profiles.linux': {'Clean bash': {'path': '/bin/bash', 'args': ['--noprofile', '--norc']}},
            'terminal.integrated.defaultProfile.linux': 'Clean bash',
        }))
        (cls.profile / 'scratch.txt').write_text('')
        cls.code_log = open(cls.profile / 'code.log', 'w')
        code_env = dict(os.environ)
        code_env.pop('ELECTRON_RUN_AS_NODE', None)
        render_flags = (['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader']
                        if os.environ.get('WINV_TEST_GPU') == 'on' else ['--disable-gpu'])
        cls.code = subprocess.Popen(['/snap/code/current/usr/share/code/code',
            '--user-data-dir=' + str(cls.profile), '--extensions-dir=' + str(cls.profile / 'extensions'),
            *render_flags, '--no-sandbox', '--password-store=basic', '--skip-welcome',
            '--skip-release-notes', '--remote-debugging-port=0', '--new-window', str(cls.profile / 'scratch.txt')],
            stdout=cls.code_log, stderr=cls.code_log, env=code_env)
        deadline = time.monotonic() + 35
        cls.ws = None
        while time.monotonic() < deadline:
            cls.spin(.2)
            portfile = cls.profile / 'DevToolsActivePort'
            if not portfile.exists():
                continue
            port = portfile.read_text().splitlines()[0]
            try:
                with urllib.request.urlopen('http://127.0.0.1:' + port + '/json/list', timeout=1) as response:
                    pages = json.load(response)
                page = next((p for p in pages if 'workbench.html' in p.get('url', '')), None)
                if page:
                    cls.ws = websocket.create_connection(page['webSocketDebuggerUrl'],
                                                         suppress_origin=True, timeout=5)
                    cls.cdp_id = 0
                    if cls.evaluate('!!document.querySelector(".monaco-workbench")'):
                        break
                    cls.ws.close()
                    cls.ws = None
            except (OSError, ValueError, websocket.WebSocketException):
                continue
        if cls.ws is None:
            raise RuntimeError('Isolated VS Code did not initialize; see ' + str(cls.profile / 'code.log'))
        # Install into an already running window: this must work without reload.
        vsix = build_vsix(Path(__file__).resolve().parents[1] / 'code_helper', cls.profile / 'helper.vsix')
        cli_env = dict(code_env)
        cli_env['ELECTRON_RUN_AS_NODE'] = '1'
        cli_env.pop('VSCODE_IPC_HOOK_CLI', None)
        result = subprocess.run(['/snap/code/current/usr/share/code/code',
            '/snap/code/current/usr/share/code/resources/app/out/cli.js',
            '--user-data-dir=' + str(cls.profile), '--extensions-dir=' + str(cls.profile / 'extensions'),
            '--install-extension', str(vsix), '--force'], env=cli_env,
            capture_output=True, text=True, timeout=30)
        if result.returncode:
            raise RuntimeError(result.stdout + result.stderr)
        (Path(os.environ['XDG_DATA_HOME']) / 'winv-clipboard/code-helper-ready').touch()
        lib = cls.wm.lib
        lib.XQueryTree.argtypes = [C.c_void_p, C.c_ulong, C.POINTER(C.c_ulong),
                                  C.POINTER(C.c_ulong), C.POINTER(C.c_void_p), C.POINTER(C.c_uint)]
        root, parent, children, count = C.c_ulong(), C.c_ulong(), C.c_void_p(), C.c_uint()
        lib.XQueryTree(cls.wm.display, cls.wm.root, C.byref(root), C.byref(parent), C.byref(children), C.byref(count))
        ids = list(C.cast(children, C.POINTER(C.c_ulong))[:count.value])
        lib.XFree(children)
        lib.XGetGeometry.argtypes = [C.c_void_p, C.c_ulong, C.POINTER(C.c_ulong),
            C.POINTER(C.c_int), C.POINTER(C.c_int), C.POINTER(C.c_uint),
            C.POINTER(C.c_uint), C.POINTER(C.c_uint), C.POINTER(C.c_uint)]
        def area(window):
            root, x, y = C.c_ulong(), C.c_int(), C.c_int()
            width, height, border, depth = C.c_uint(), C.c_uint(), C.c_uint(), C.c_uint()
            lib.XGetGeometry(cls.wm.display, window, C.byref(root), C.byref(x), C.byref(y),
                C.byref(width), C.byref(height), C.byref(border), C.byref(depth))
            return width.value * height.value
        cls.code_window = max((window for window in ids if 'code' in cls.wm.wm_class(window).casefold()), key=area)
        cls.spin(1)

    @classmethod
    def protocol(cls, method, params):
        cls.cdp_id += 1
        cls.ws.send(json.dumps({'id': cls.cdp_id, 'method': method, 'params': params}))
        while True:
            result = json.loads(cls.ws.recv())
            if result.get('id') == cls.cdp_id:
                return result

    @classmethod
    def evaluate(cls, expression):
        result = cls.protocol('Runtime.evaluate', {'expression': expression,
            'returnByValue': True, 'awaitPromise': True})
        if 'exceptionDetails' in result.get('result', {}):
            raise AssertionError(result['result']['exceptionDetails'])
        return result.get('result', {}).get('result', {}).get('value')

    def code_shortcut(self, key, code, modifiers, vk):
        for kind in ('keyDown', 'keyUp'):
            self.protocol('Input.dispatchKeyEvent', {'type': kind, 'key': key,
                'code': code, 'modifiers': modifiers, 'windowsVirtualKeyCode': vk})
        self.spin(.5)

    @classmethod
    def tearDownClass(cls):
        if cls.ws:
            cls.ws.close()
        cls.code.terminate()
        try:
            cls.code.wait(timeout=5)
        except subprocess.TimeoutExpired:
            cls.code.kill()
            cls.code.wait()
        cls.code_log.close()
        super().tearDownClass()


    def open_code(self, query, emoji=False):
        self.set_focus(self.code_window)
        self.spin(.15)
        self.cli('--toggle')
        self.spin(.25)
        self.assertTrue(self.status()['visible'])
        self.panel=self.wm.active()
        if emoji:
            self.chord('Control_L','Tab')
            self.chord('Control_L','Tab')
        self.type(query)

    def focus_editor(self):
        self.set_focus(self.code_window)
        self.protocol('Page.bringToFront', {})
        self.spin(.3)
        point=self.evaluate('(()=>{const r=document.querySelector(".part.editor .monaco-editor").getBoundingClientRect();return {x:r.x+100,y:r.y+45};})()')
        for kind in ('mousePressed','mouseReleased'):
            self.protocol('Input.dispatchMouseEvent',{'type':kind,**point,'button':'left','clickCount':1})
        self.spin(.15)

    def editor(self):
        return self.evaluate('document.querySelector(".part.editor .monaco-editor .view-lines").textContent').replace('\u00a0',' ')

    def test_editor_text_and_emoji(self):
        self.focus_editor()
        self.clipboard.set_text('native rust correct text',-1)
        self.spin(.25)
        before=self.rows()
        self.open_code('native rust')
        self.chord('Return');self.spin(.7)
        self.assertIn('native rust correct text',self.editor())
        self.assertEqual(self.rows(),before)
        self.assertTrue(self.status()['visible'])
        self.cli('--toggle');self.spin(.15)
        self.focus_editor();self.code_shortcut('End','End',2,35)
        before_editor=self.editor();before=self.rows()
        self.open_code('melting face',emoji=True)
        self.chord('Return');self.spin(.7)
        self.assertEqual(self.editor(),before_editor+'🫠')
        self.assertEqual(self.rows(),before)

    def test_terminal_repeated_emoji_and_find_field(self):
        self.focus_editor()
        self.code_shortcut('`','Backquote',2,192);self.spin(1.5)
        self.assertTrue(self.evaluate('!!document.querySelector(".xterm-helper-textarea")'))
        self.evaluate('document.querySelector(".xterm-helper-textarea").focus()')
        before=self.rows()
        self.open_code('melting face',emoji=True)
        for _ in range(2):
            self.chord('Return');self.spin(.7)
            self.assertTrue(self.status()['visible'])
        end=time.monotonic()+3
        while True:
            content=self.evaluate('Array.from(document.querySelectorAll(".xterm-accessibility-tree")).map(e=>e.innerText).join("\\n")')
            if '🫠 🫠 ' in content or time.monotonic()>=end:break
            self.spin(.1)
        self.assertIn('🫠 🫠 ',content)
        self.assertEqual(self.rows(),before)
        self.cli('--toggle');self.spin(.15)
        self.focus_editor();self.code_shortcut('f','KeyF',2,70)
        self.evaluate('window.winvFindInput=document.activeElement;window.winvFindInput.value=""')
        editor=self.editor()
        self.open_code('melting face',emoji=True)
        self.chord('Return');self.spin(.7)
        self.assertEqual(self.evaluate('window.winvFindInput.value'),'🫠')
        self.assertEqual(self.editor(),editor)

if __name__=='__main__':
    import unittest
    suite=unittest.TestSuite(RustVSCode(name) for name in
        ('test_editor_text_and_emoji','test_terminal_repeated_emoji_and_find_field'))
    result=unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(not result.wasSuccessful())
