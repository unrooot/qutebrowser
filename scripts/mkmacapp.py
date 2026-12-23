#!/usr/bin/env python3

# SPDX-FileCopyrightText: unrooot
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Build a macOS qutebrowser.app which runs this checkout from its virtualenv.

Run this with the virtualenv's Python. Code changes are picked up by restarting
qutebrowser; the app only needs to be rebuilt if the virtualenv moves or switches to a
different Python version.
"""

import argparse
import ast
import pathlib
import plistlib
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from typing import Any

REPO = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import qutebrowser

LAUNCHER = r"""
#include <Python.h>

int main(int argc, char **argv)
{
    PyConfig config;
    PyConfig_InitPythonConfig(&config);
    config.parse_argv = 0;
    config.safe_path = 1;

    PyStatus status = PyConfig_SetBytesString(
        &config, &config.program_name, VENV_PYTHON);
    if (!PyStatus_Exception(status))
        status = PyConfig_SetBytesArgv(&config, argc, argv);
    if (!PyStatus_Exception(status))
        status = PyConfig_SetBytesString(
            &config, &config.run_command,
            "import sys; from qutebrowser.qutebrowser import main; sys.exit(main())");
    if (!PyStatus_Exception(status))
        status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status))
        Py_ExitStatusException(status);
    return Py_RunMain();
}
"""


def spec_info_plist() -> dict[str, Any]:
    """Get the Info.plist entries used for release builds."""
    spec = REPO / 'misc' / 'qutebrowser.spec'
    for node in ast.parse(spec.read_text(encoding='utf-8')).body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.targets[0], ast.Name)
            and node.targets[0].id == 'INFO_PLIST_UPDATES'
        ):
            code = compile(ast.Expression(node.value), str(spec), 'eval')
            return eval(  # pylint: disable=eval-used
                code, {'qutebrowser': qutebrowser})
    raise ValueError(f"No INFO_PLIST_UPDATES in {spec}")


def compile_launcher(output: pathlib.Path) -> None:
    """Compile an executable embedding Python.

    Python needs to run inside the app's own process, rather than being spawned or
    exec'd: Otherwise macOS sees the browser as an unrelated "Python" app, and can't
    activate, quit or reopen it, or send it links.
    """
    library = (pathlib.Path(sysconfig.get_config_var('PYTHONFRAMEWORKPREFIX'))
               / sysconfig.get_config_var('LDLIBRARY'))
    subprocess.run(
        [
            'clang', '-x', 'c', '-', '-x', 'none', str(library),
            '-I', sysconfig.get_path('include'),
            f'-DVENV_PYTHON="{sys.executable}"',
            '-Wall', '-Werror', '-O2', '-o', str(output),
        ],
        input=LAUNCHER, text=True, check=True)


def build(app: pathlib.Path, bundle_id: str) -> None:
    """Build and sign the app bundle at the given path."""
    contents = app / 'Contents'
    macos = contents / 'MacOS'
    resources = contents / 'Resources'
    macos.mkdir(parents=True)
    resources.mkdir()

    # quitter.py relies on this name to :restart via the launcher.
    compile_launcher(macos / 'qutebrowser')
    shutil.copy(REPO / 'qutebrowser' / 'icons' / 'qutebrowser.icns', resources)

    info = {
        'CFBundleExecutable': 'qutebrowser',
        'CFBundleIconFile': 'qutebrowser.icns',
        'CFBundleIdentifier': bundle_id,
        'CFBundleInfoDictionaryVersion': '6.0',
        'CFBundleName': 'qutebrowser',
        'CFBundlePackageType': 'APPL',
        **spec_info_plist(),
    }
    with (contents / 'Info.plist').open('wb') as f:
        plistlib.dump(info, f)

    subprocess.run(['codesign', '--force', '--sign', '-', str(app)], check=True)


def install(app: pathlib.Path, dest: pathlib.Path) -> None:
    """Move the app to its destination, keeping what was there as a backup."""
    if dest.exists():
        running = subprocess.run(
            ['pgrep', '-f', f'^{dest}/Contents/MacOS/'], check=False,
            stdout=subprocess.DEVNULL)
        if running.returncode == 0:
            sys.exit(f"{dest} is still running, quit it first.")

        backup = dest.with_suffix('.app.old')
        if backup.exists():
            sys.exit(f"Can't back up {dest}, {backup} already exists.")
        dest.rename(backup)
        print(f"Moved the previous app to {backup}")

    shutil.move(app, dest)
    print(f"Installed {dest}")


def main() -> None:
    """Main entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dest', type=pathlib.Path,
                        default=pathlib.Path('/Applications/qutebrowser.app'))
    parser.add_argument('--bundle-id', default='org.qutebrowser.qutebrowser')
    args = parser.parse_args()

    if sys.platform != 'darwin':
        sys.exit("This script only works on macOS.")
    if sys.prefix == sys.base_prefix:
        sys.exit("Run this script with the Python of qutebrowser's virtualenv.")
    if not sysconfig.get_config_var('PYTHONFRAMEWORK'):
        sys.exit("This script needs a framework build of Python.")

    with tempfile.TemporaryDirectory() as tmpdir:
        app = pathlib.Path(tmpdir) / 'qutebrowser.app'
        build(app, args.bundle_id)
        install(app, args.dest.absolute())


if __name__ == '__main__':
    main()
