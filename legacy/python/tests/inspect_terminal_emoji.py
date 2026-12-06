"""Isolated visual diagnostic for terminal glyph widths; no user settings."""
import base64
import os
from pathlib import Path
from test_vscode_integration import VSCodeIntegration

assert os.environ.get('WINV_ISOLATED') == '1'
t = VSCodeIntegration('test_vscode_terminal')
t.setUpClass()
try:
    t.setUp()
    t.set_focus(t.code_window)
    t.protocol('Page.bringToFront', {})
    t.code_shortcut('`', 'Backquote', 2, 192)
    t.spin(1.2)
    t.evaluate('document.querySelector(".xterm-helper-textarea").focus()')
    sample = '😀😁😂😃😄😅😆😉😊🙂🫠🫡🫢🫣🫤🫥🫨🫩'
    from history import Item
    t.open_picker('emoji')
    for value in sample:
        t.app.choose_choice(t.app.catalog.find('emoji', value))
        t.spin(.55)
    t.app.hide(restore=True)
    t.spin(.3)
    metrics = t.evaluate('(()=>{const t=document.querySelector(".xterm");const r=t.getBoundingClientRect(); return {x:r.x,y:r.y,width:r.width,height:r.height,scale:1};})()')
    shot = t.protocol('Page.captureScreenshot', {'format': 'png', 'clip': metrics})
    target = Path(os.environ['XDG_CONFIG_HOME']).parent / 'terminal-emoji.png'
    target.write_bytes(base64.b64decode(shot['result']['data']))
    print('Preview:', target)
    print('Canvas count:', t.evaluate('document.querySelectorAll(".xterm-screen canvas").length'))
    print(t.evaluate('JSON.stringify(Array.from(document.querySelectorAll(".xterm-rows > div")).slice(0,2).map(e=>({text:e.textContent,html:e.innerHTML})))'))
finally:
    t.tearDownClass()
