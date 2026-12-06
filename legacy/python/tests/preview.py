"""Create deterministic native previews only on the isolated test display."""
import os
from pathlib import Path
from test_x11_integration import ClipboardIntegration, Gdk

assert os.environ.get('WINV_ISOLATED') == '1'
test = ClipboardIntegration
test.setUpClass()
try:
    app = test.app
    app.history.add('text', 'Сәлем! Бұл — жергілікті алмасу буфері.'.encode())
    app.history.add('text', b'git status --short')
    for kind, value in (('emoji', '😀'), ('emoji', '👩‍💻'), ('symbol', '₸'), ('kaomoji', r'¯\_(ツ)_/¯')):
        app.history.remember_choice(kind, value)
    app.toggle()
    test.spin(.3)
    destination = Path(os.environ['XDG_CONFIG_HOME']).parent
    for kind in ('clipboard', 'emoji', 'kaomoji', 'symbol', 'recent'):
        app.set_tab(kind)
        test.spin(.25)
        window = app.window.get_window()
        shot = Gdk.pixbuf_get_from_window(window, 0, 0, window.get_width(), window.get_height())
        shot.savev(str(destination / (kind + '.png')), 'png', [], [])
        print(kind, window.get_width(), window.get_height())
finally:
    test.tearDownClass()
