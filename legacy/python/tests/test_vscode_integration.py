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
from test_x11_integration import ClipboardIntegration, Gtk
from vscode_config import with_terminal_paste, with_terminal_emoji_gap
from vscode_helper import build_vsix


class VSCodeIntegration(ClipboardIntegration):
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
        (cls.app.data_directory / 'code-helper-ready').touch()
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

    def test_vscode_editor(self):
        self.set_focus(self.code_window)
        self.spin(.2)
        self.protocol('Page.bringToFront', {})
        self.spin(.7)
        (self.profile/'editor-dom.txt').write_text(self.evaluate('document.body.innerText'))
        point = self.evaluate('(()=>{const r=document.querySelector(".part.editor .monaco-editor").getBoundingClientRect();return {x:r.x+100,y:r.y+45};})()')
        for kind in ('mousePressed', 'mouseReleased'):
            self.protocol('Input.dispatchMouseEvent', {'type': kind, **point, 'button': 'left', 'clickCount': 1})
        self.spin(.2)
        item = self.app.history.add('text', 'winv editor correct choice · ₸ → 🙂'.encode())
        self.open_with(item)
        self.app.choose(item)
        self.spin(.7)
        diagnostic = self.evaluate('JSON.stringify({focus:document.activeElement?.outerHTML?.slice(0,400), lines:document.querySelector(".part.editor .monaco-editor .view-lines")?.textContent, input:document.querySelector(".part.editor .monaco-editor textarea")?.value, body:document.body.innerText})')
        (self.profile/'editor-after.json').write_text(diagnostic)
        content = self.evaluate('document.querySelector(".part.editor .monaco-editor .view-lines")?.textContent || ""')
        self.assertIn(item.text, content.replace('\u00a0', ' '))
        self.assertEqual(self.app.clipboard.wait_for_text(), item.text)
        self.assertTrue(self.app.window.get_visible())
        self.assertEqual(self.app.x11.active(), self.app.window.get_window().get_xid())

    def test_vscode_terminal(self):
        self.set_focus(self.code_window)
        self.spin(.2)
        self.protocol('Page.bringToFront', {})
        self.code_shortcut('`', 'Backquote', 2, 192)
        self.spin(1.5)
        self.assertTrue(self.evaluate('!!document.querySelector(".xterm-helper-textarea")'))
        self.evaluate('document.querySelector(".xterm-helper-textarea").focus()')
        primary = Gtk.Clipboard.get(__import__('app').Gdk.SELECTION_PRIMARY)
        primary.set_text('30', -1)
        item = self.app.history.add('text', r'winv terminal correct choice · ¯\_(ツ)_/¯'.encode())
        self.open_with(item)
        self.app.choose(item)
        self.spin(.9)
        content = self.evaluate('Array.from(document.querySelectorAll(".xterm-accessibility-tree")).map(e=>e.innerText).join("\\n")')
        self.assertIn(item.text, content)
        self.assertNotIn('30', content)
        self.assertEqual(self.app.clipboard.wait_for_text(), item.text)
        self.assertTrue(self.app.window.get_visible())
        self.assertEqual(self.app.x11.active(), self.app.window.get_window().get_xid())

    def test_vscode_emoji_gap_applies_only_to_terminal(self):
        self.set_focus(self.code_window)
        self.protocol('Page.bringToFront', {})
        self.spin(.2)
        point = self.evaluate('(()=>{const r=document.querySelector(".part.editor .monaco-editor").getBoundingClientRect();return {x:r.x+100,y:r.y+45};})()')
        for kind in ('mousePressed', 'mouseReleased'):
            self.protocol('Input.dispatchMouseEvent', {'type': kind, **point, 'button': 'left', 'clickCount': 1})
        self.code_shortcut('End', 'End', 2, 35)
        get_editor = 'document.querySelector(".part.editor .monaco-editor .view-lines").textContent'
        before = self.evaluate(get_editor).replace('\u00a0', ' ')
        count = self.app.history.count()
        self.open_picker('emoji', '🫠')
        self.app.choose_choice(self.app.catalog.find('emoji', '🫠'))
        self.spin(.7)
        self.assertEqual(self.evaluate(get_editor).replace('\u00a0', ' '), before + '🫠')
        self.app.hide()
        self.set_focus(self.code_window)
        self.code_shortcut('`', 'Backquote', 2, 192)
        self.open_picker('emoji', '🫠')
        for _ in range(2):
            self.app.choose_choice(self.app.catalog.find('emoji', '🫠'))
            self.spin(.65)
            self.assertTrue(self.app.window.get_visible())
        (self.profile/'terminal-spacing-after.json').write_text(self.evaluate('JSON.stringify({focus:document.activeElement?.outerHTML?.slice(0,300),editor:document.querySelector(".part.editor .monaco-editor .view-lines").textContent,terminal:Array.from(document.querySelectorAll(".xterm-accessibility-tree")).map(e=>e.innerText).join("\\n")})'))
        deadline = time.monotonic() + 3
        while True:
            content = self.evaluate('Array.from(document.querySelectorAll(".xterm-accessibility-tree")).map(e=>e.innerText).join("\\n")')
            if '🫠 🫠 ' in content or time.monotonic() >= deadline:
                break
            self.spin(.1)
        self.assertIn('🫠 🫠 ', content)
        self.assertEqual(self.app.clipboard.wait_for_text(), '🫠')
        self.assertEqual(self.app.history.count(), count)
        self.assertTrue(self.app.window.get_visible())

    def test_vscode_find_input_keeps_emoji_unmodified(self):
        self.set_focus(self.code_window)
        self.protocol('Page.bringToFront', {})
        self.spin(.15)
        point = self.evaluate('(()=>{const r=document.querySelector(".part.editor .monaco-editor").getBoundingClientRect();return {x:r.x+100,y:r.y+45};})()')
        for kind in ('mousePressed', 'mouseReleased'):
            self.protocol('Input.dispatchMouseEvent', {'type': kind, **point, 'button': 'left', 'clickCount': 1})
        self.code_shortcut('f', 'KeyF', 2, 70)
        self.assertIn(self.evaluate('document.activeElement.tagName'), ('INPUT', 'TEXTAREA'))
        self.assertTrue(self.evaluate('!document.activeElement.readOnly && document.activeElement.getBoundingClientRect().width>0'))
        self.evaluate('window.winvFindInput=document.activeElement; window.winvFindInput.value=""')
        editor = self.evaluate('document.querySelector(".part.editor .monaco-editor .view-lines").textContent')
        self.open_picker('emoji', '🙂')
        self.app.choose_choice(self.app.catalog.find('emoji', '🙂'))
        self.spin(.7)
        self.assertEqual(self.evaluate('window.winvFindInput.value'), '🙂')
        self.assertEqual(self.evaluate('document.querySelector(".part.editor .monaco-editor .view-lines").textContent'), editor)


if __name__ == '__main__':
    import unittest
    suite = unittest.TestSuite(VSCodeIntegration(name) for name in
                              ('test_vscode_editor', 'test_vscode_terminal', 'test_vscode_emoji_gap_applies_only_to_terminal',
                               'test_vscode_find_input_keeps_emoji_unmodified'))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(not result.wasSuccessful())
