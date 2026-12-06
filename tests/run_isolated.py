"""Usage: /usr/bin/python3 tests/run_isolated.py /path/to/Xvfb"""
import os
import re
from pathlib import Path
import subprocess
import sys
import tempfile
import time

root = Path(tempfile.mkdtemp(prefix='winv-isolated-'))
for name in ('data', 'cache', 'config', 'runtime'):
    (root / name).mkdir(mode=0o700)
env = {key: value for key, value in os.environ.items() if not key.startswith('SNAP')}
env.update(GDK_SCALE='1', WINV_ISOLATED='1', GTK_USE_PORTAL='0', GTK_MODULES='',
           NO_AT_BRIDGE='1', GIO_USE_VFS='local', XDG_CURRENT_DESKTOP='WINV_TEST',
           XDG_DATA_HOME=str(root / 'data'), XDG_CACHE_HOME=str(root / 'cache'),
           XDG_CONFIG_HOME=str(root / 'config'), XDG_RUNTIME_DIR=str(root / 'runtime'),
           WINV_BIN_DIR=str(root / 'bin'))
# Xvfb chooses an available display and prints its number to the given FD.
read_fd, write_fd = os.pipe()
with open(root / 'xvfb.log', 'w') as log:
    server = subprocess.Popen([sys.argv[1], '-displayfd', str(write_fd), '-screen', '0',
        '1280x800x24', '-nolisten', 'tcp'], pass_fds=(write_fd,), stderr=log, stdout=log)
    os.close(write_fd)
    try:
        with os.fdopen(read_fd) as read:
            env['DISPLAY'] = ':' + read.readline().strip()
        test = sys.argv[2] if len(sys.argv) > 2 else 'tests/test_rust_runtime.py'
        result = subprocess.run(['dbus-run-session', '--', '/usr/bin/python3', test],
                                env=env, timeout=90, capture_output=True, text=True)
        # Portal diagnostics are kept in the artifact; show test results clearly.
        (root / 'test.log').write_text(result.stdout + result.stderr)
        print(result.stdout)
        match = re.search(r'^(?:test_\w+|setUpClass \()', result.stderr, re.MULTILINE)
        start = match.start() if match else -1
        print(result.stderr[start:] if start >= 0 else result.stderr)
        print('Isolated test artifacts:', root)
        raise SystemExit(result.returncode)
    finally:
        server.terminate()
        server.wait(timeout=5)
