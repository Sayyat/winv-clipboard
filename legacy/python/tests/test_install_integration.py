"""Install, upgrade, rollback and uninstall inside an isolated XDG/D-Bus session."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import install
from history import History


@unittest.skipUnless(os.environ.get('WINV_ISOLATED') == '1', 'requires isolated XDG directories')
class InstallIntegration(unittest.TestCase):
    def test_install_upgrade_rollback_and_remove(self):
        fixture = Path(os.environ['XDG_CONFIG_HOME']).parent / 'source'
        fixture.mkdir()
        for name in install.RESOURCE_FILES + ('install.py',):
            shutil.copy2(install.SOURCE / name, fixture / name)
        shutil.copytree(install.SOURCE / 'data', fixture / 'data')
        shutil.copytree(install.SOURCE / 'code_helper', fixture / 'code_helper')

        def run(*args, success=True):
            result = subprocess.run(['/usr/bin/python3', str(fixture / 'install.py'), *args],
                                    capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
            return result

        try:
            run()
            self.assertTrue(install.service_running())
            self.assertTrue(install.AUTOSTART.exists())
            self.assertTrue(install.LAUNCHER.exists())
            self.assertFalse(install.KEYBINDINGS.exists(), 'Must not create a VS Code profile')
            for name in ('emoji.json', 'UNICODE-LICENSE.txt'):
                self.assertTrue((install.DEST / 'data' / name).exists())
            history = History(install.DEST)
            history.add('text', 'Жаңартуда сақталатын тарих'.encode())
            history.remember_choice('symbol', '₸')
            history.db.close()
            run()
            status = json.loads(install.app_command('--status', check=True).stdout)
            self.assertEqual(status['tabs'], ['recent', 'emoji', 'kaomoji', 'symbol', 'clipboard'])
            self.assertFalse(status['catalog_loaded'], 'Catalog should stay unloaded in the background')
            history = History(install.DEST)
            self.assertEqual(history.items()[0].text, 'Жаңартуда сақталатын тарих')
            self.assertEqual(history.recent_choices(), [('symbol', '₸')])
            history.db.close()
            # A failed new process must restore the previously running resources.
            (fixture / 'app.py').write_text('raise SystemExit(3)\n')
            run(success=False)
            deadline = time.monotonic() + 5
            while not install.service_running() and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertTrue(install.service_running(), 'Previous service was not restored')
            self.assertEqual(json.loads(install.app_command('--status', check=True).stdout)['version'], install.VERSION)
            run('--uninstall')
            self.assertFalse(install.service_running())
            self.assertFalse(install.AUTOSTART.exists())
            self.assertFalse(install.LAUNCHER.exists())
            self.assertTrue((install.DEST / 'history.sqlite3').exists())
        finally:
            install.stop_service()


if __name__ == '__main__':
    unittest.main(verbosity=2)
