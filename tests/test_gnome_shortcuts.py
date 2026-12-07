"""GNOME registration, conflicts and upgrades using a private keyfile backend.
No GNOME Shell is started and the user's dconf database is never accessed.
"""
import os
os.environ['XDG_CURRENT_DESKTOP']='GNOME'
os.environ['GSETTINGS_BACKEND']='keyfile'
import json
from pathlib import Path
import subprocess
import time
import unittest
from gi.repository import Gio,GLib
from test_rust_runtime import BIN

PANEL='/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/winv-clipboard/'
EMOJI='/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/winv-clipboard-emoji/'
FOREIGN='/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/another-app/'

@unittest.skipUnless(os.environ.get('WINV_ISOLATED')=='1','isolated session required')
class GnomeShortcuts(unittest.TestCase):
    def test_register_conflict_upgrade_and_restore(self):
        config=Path(os.environ['XDG_CONFIG_HOME'])/'winv-clipboard/settings.json'
        config.parent.mkdir(mode=0o700)
        preferences={'tabs':[{'tab':tab,'visible':True} for tab in ['clipboard','recent','emoji','kaomoji','symbol']],
            'default_tab':'symbol','panel_shortcut':'<Control><Alt>j','emoji_shortcut':'<Control><Alt>k'}
        config.write_text(json.dumps(preferences));config.chmod(0o600)
        media=Gio.Settings.new('org.gnome.settings-daemon.plugins.media-keys')
        def binding(path):return Gio.Settings.new_with_path('org.gnome.settings-daemon.plugins.media-keys.custom-keybinding',path)
        foreign=binding(FOREIGN);foreign.set_string('name','Existing application');foreign.set_string('command','existing-app');foreign.set_string('binding','<Super>period')
        media.set_strv('custom-keybindings',[FOREIGN]);Gio.Settings.sync()
        log_path=Path(os.environ['XDG_DATA_HOME'])/'gnome-service.log'
        log=log_path.open('w');service=None
        def cli(*args):
            result=subprocess.run([str(BIN),*args],capture_output=True,text=True,timeout=15)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr);return result.stdout
        def status():return json.loads(cli('--status'))
        def start():
            nonlocal service
            service=subprocess.Popen([str(BIN),'--background'],stdout=log,stderr=log)
            time.sleep(.6);self.assertIsNone(service.poll(),log_path.read_text())
        def stop():
            cli('--quit')
            if service is not None:service.wait(timeout=5)
            time.sleep(.15)
        def refresh():
            # Reloading Settings instances plus iterating dispatches keyfile changes.
            context=GLib.MainContext.default()
            for _ in range(15):
                while context.pending():context.iteration(False)
                time.sleep(.01)
        try:
            start();self.assertEqual(status()['shortcut_backend'],'gnome');self.assertIsNone(status()['settings_warning'])
            self.assertEqual(status()['preferences'],preferences)
            refresh();self.assertEqual(binding(PANEL).get_string('binding'),'<Control><Alt>j')
            self.assertEqual(binding(EMOJI).get_string('binding'),'<Control><Alt>k')
            self.assertIn('--emoji',binding(EMOJI).get_string('command'))
            self.assertIn(FOREIGN,media.get_strv('custom-keybindings'))
            stop()
            foreign.set_string('binding','<Control><Alt>j');Gio.Settings.sync()
            start();self.assertIn('Existing application',status()['settings_warning'])
            refresh();self.assertEqual(foreign.get_string('binding'),'<Control><Alt>j')
            self.assertEqual(binding(PANEL).get_string('binding'),'<Control><Alt>j')
            stop();foreign.set_string('binding','<Super>period');Gio.Settings.sync();start()
            self.assertIsNone(status()['settings_warning'])
            original_paths=list(media.get_strv('custom-keybindings'))
            original_panel={k:binding(PANEL).get_string(k) for k in ['name','binding','command']}
            original_emoji={k:binding(EMOJI).get_string(k) for k in ['name','binding','command']}
            # Upgrade must keep the user's configured bindings and default tab.
            cli('--install');refresh()
            self.assertEqual(status()['preferences'],preferences)
            self.assertEqual(binding(PANEL).get_string('binding'),'<Control><Alt>j')
            self.assertEqual(binding(EMOJI).get_string('binding'),'<Control><Alt>k')
            self.assertEqual(config.read_text(),json.dumps(preferences))
            # A modified managed shortcut must be restored by migration rollback.
            binding(PANEL).set_string('binding','<Control><Alt>x')
            binding(EMOJI).set_string('binding','<Control><Alt>y');Gio.Settings.sync()
            cli('--rollback');refresh()
            self.assertFalse(status()['running'])
            self.assertEqual(list(media.get_strv('custom-keybindings')),original_paths)
            self.assertEqual({k:binding(PANEL).get_string(k) for k in original_panel},original_panel)
            self.assertEqual({k:binding(EMOJI).get_string(k) for k in original_emoji},original_emoji)
            self.assertEqual(foreign.get_string('command'),'existing-app')
            self.assertNotIn('panicked at',log_path.read_text());self.assertNotIn('CRITICAL',log_path.read_text())
        finally:
            cli('--quit')
            if service is not None:service.wait(timeout=5)
            log.close()

if __name__=='__main__':unittest.main(verbosity=2)
