# SPDX-License-Identifier: Apache-2.0
"""west devcon-setup: one-step workspace setup for the DevCon training.

Run after the workspace has been imported (west init + west update):

1. Installs requirements-devcon.txt into the Python that runs west.
2. Applies the LVGL patches listed in zephyr/patches.yml.
3. Fetches the PSOC Edge E84 flashloader from an immutable BSP commit.
4. Points builds at the newest installed ModusToolbox Programming Tools
   OpenOCD (1.9 or newer) that supports PSOC Edge E84.

Every step is safe to re-run.
"""

import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

from west.commands import WestCommand
from west.configuration import ConfigFile

EXPECTED_WEST = '1.5.0'

# hal_infineon's blob metadata points at the mutable master branch of the
# BSP repository. Redirect that prefix to the commit the blob was validated
# against; west blobs fetch still verifies the SHA-256 from the metadata.
BLOB_REMOTE = 'https://github.com/Infineon/TARGET_KIT_PSE84_EVAL_EPC2/raw/master/'
BLOB_MIRROR = ('https://raw.githubusercontent.com/Infineon/TARGET_KIT_PSE84_EVAL_EPC2/'
               '73d440d833ec9bab2f8efcac88dba742d6e26944/')
BLOB_MODULE = 'hal_infineon'
BLOB_PATH = 'flashloader/PSE84/PSE84_SMIF.FLM'

# The Zephyr SDK's OpenOCD has no PSOC Edge target; ModusToolbox Programming
# Tools ships Infineon's build. 1.9 is the oldest release validated on the kit.
MIN_PROGTOOLS = (1, 9)
PROGTOOLS_DEFAULT_ROOT = Path(r'C:\Infineon\Tools')
PROGTOOLS_DIR_RE = re.compile(r'^ModusToolboxProgtools-(\d+)\.(\d+)$', re.IGNORECASE)
PROGTOOLS_NAME_RE = re.compile(r'ModusToolbox Programming Tools', re.IGNORECASE)
OPENOCD_EXE = Path('openocd/bin/openocd.exe')
OPENOCD_SCRIPTS = Path('openocd/scripts')
OPENOCD_TARGET = Path('target/infineon/pse84.cfg')
OPENOCD_CMAKE_VARS = ('OPENOCD', 'OPENOCD_DEFAULT_PATH')


class DevconSetup(WestCommand):

    def __init__(self):
        super().__init__(
            'devcon-setup',
            "install the training's Python packages, fixes, flash file and programmer",
            'Prepare an imported DevCon training workspace: install the '
            "training's Python packages, apply the LVGL patches, fetch "
            'the PSOC Edge E84 flashloader and select ModusToolbox '
            'Programming Tools OpenOCD for flashing. Safe to re-run.')

    def do_add_parser(self, parser_adder):
        parser = parser_adder.add_parser(self.name, help=self.help,
                                         description=self.description)
        parser.add_argument('--skip-python', action='store_true',
                            help='do not install Python packages')
        parser.add_argument('--progtools', metavar='DIR',
                            help='use this ModusToolbox Programming Tools '
                                 'folder instead of the newest one found')
        return parser

    def do_run(self, args, unknown_args):
        self.root = Path(self.topdir)
        self.manifest_dir = Path(self.manifest.repo_abspath)

        self.banner('1/4 Python packages')
        if args.skip_python:
            self.inf('Skipped (--skip-python).')
        else:
            self.install_python()

        self.banner('2/4 LVGL training fixes')
        self.apply_patches()

        self.banner('3/4 PSOC Edge E84 flash file')
        self.fetch_flashloader()

        self.banner('4/4 Board programmer (ModusToolbox Programming Tools)')
        self.configure_openocd(args.progtools)

        self.banner('Setup complete')
        self.inf('Continue with the next step in the pre-work guide.')

    def run_step(self, step, cmd):
        cmd = [str(c) for c in cmd]
        self.dbg('running:', ' '.join(cmd))
        result = subprocess.run(cmd, cwd=self.root)
        if result.returncode:
            self.die(f'{step} failed (exit code {result.returncode}). '
                     'Copy the messages above when asking for help.')

    def install_python(self):
        import west.version

        version = west.version.__version__
        if version != EXPECTED_WEST:
            self.wrn(f'west {version} is installed; the training was '
                     f'validated with west {EXPECTED_WEST}.')

        requirements = self.manifest_dir / 'requirements-devcon.txt'
        self.run_step('Installing Python packages',
                      [sys.executable, '-m', 'pip', 'install',
                       '--disable-pip-version-check', '-r', requirements])
        self.run_step('Checking Python packages',
                      [sys.executable, '-m', 'pip', 'check',
                       '--disable-pip-version-check'])

    def apply_patches(self):
        import yaml

        patch_yml = self.manifest_dir / 'zephyr' / 'patches.yml'
        patch_base = self.manifest_dir / 'zephyr' / 'patches'
        if not patch_yml.is_file():
            self.die(f'{patch_yml} not found. Re-import the training workspace.')

        # Pass both paths explicitly: west patch reports success without
        # doing anything when it cannot find patches.yml.
        self.run_step('Applying patches',
                      [sys.executable, '-m', 'west', 'patch', '-l', patch_yml,
                       '-b', patch_base, 'apply'])

        patches = yaml.safe_load(patch_yml.read_text(encoding='utf-8'))['patches']
        for patch in patches:
            module_dir = self.root / patch['module']
            result = subprocess.run(
                ['git', 'apply', '--reverse', '--check',
                 str(patch_base / patch['path'])],
                cwd=module_dir, capture_output=True, text=True)
            if result.returncode:
                self.die(f"{patch['path']} is not applied in {module_dir}.\n"
                         f'{result.stderr.strip()}')
        self.inf(f'Verified {len(patches)} patches are applied.')

    def fetch_flashloader(self):
        raw = self.config.get('blobs.mirrors', configfile=ConfigFile.LOCAL)
        try:
            mirrors = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            mirrors = None
        if not isinstance(mirrors, dict):
            self.die("This workspace's blobs.mirrors setting is not a JSON "
                     'object. Ask an instructor for help.')
        if mirrors.get(BLOB_REMOTE) != BLOB_MIRROR:
            mirrors[BLOB_REMOTE] = BLOB_MIRROR
            self.config.set('blobs.mirrors', json.dumps(mirrors),
                            configfile=ConfigFile.LOCAL)
            self.inf('Set the flash file download location for this workspace.')

        pattern = '^' + BLOB_PATH.replace('.', r'\.') + '$'
        self.run_step('Fetching the flash file',
                      [sys.executable, '-m', 'west', 'blobs', 'fetch',
                       '-l', pattern, BLOB_MODULE])

        result = subprocess.run(
            [sys.executable, '-m', 'west', 'blobs', 'list', '-f',
             '{status} {path}', BLOB_MODULE],
            cwd=self.root, capture_output=True, text=True)
        status = [line.split(' ', 1)[0] for line in result.stdout.splitlines()
                  if line.strip().endswith(BLOB_PATH)]
        if result.returncode or status != ['A']:
            self.die('The flash file is missing or its checksum does not '
                     'match. Ask an instructor for help.')
        self.inf('Verified the flash file checksum.')

    def configure_openocd(self, override):
        if override:
            home = Path(override).expanduser()
            version = self.progtools_version(home)
            problem = self.progtools_problem(home)
            if problem:
                self.die(f'{home} cannot be used: {problem}.')
            if version is None or version < MIN_PROGTOOLS:
                self.wrn(f'{home} is not a recognised Programming Tools '
                         f'{fmt_version(MIN_PROGTOOLS)}+ folder; using it as requested.')
        else:
            found = self.find_progtools()
            usable = []
            for home, version in sorted(found.items(), key=lambda i: i[1]):
                problem = (f'older than {fmt_version(MIN_PROGTOOLS)}'
                           if version < MIN_PROGTOOLS else self.progtools_problem(home))
                label = f'{fmt_version(version)} at {home}'
                if problem:
                    self.inf(f'Found {label} (not usable: {problem}).')
                else:
                    self.inf(f'Found {label}.')
                    usable.append((version, home))
            if not usable:
                self.die('ModusToolbox Programming Tools '
                         f'{fmt_version(MIN_PROGTOOLS)} or newer was not found.\n'
                         'Install it from https://softwaretools.infineon.com/tools, '
                         'then run west devcon-setup again.')
            version, home = max(usable)

        openocd = home / OPENOCD_EXE
        try:
            result = subprocess.run([str(openocd), '--version'],
                                    capture_output=True, text=True, timeout=30)
            first = (result.stderr or result.stdout).strip().splitlines()
        except (OSError, subprocess.TimeoutExpired) as e:
            self.die(f'{openocd} did not run: {e}')
        if result.returncode or not first:
            self.die(f'{openocd} did not run (exit code {result.returncode}).')

        changed = self.set_openocd_cmake_args(openocd, home / OPENOCD_SCRIPTS)
        label = fmt_version(version) if version else 'from --progtools'
        self.inf(f'Using ModusToolbox Programming Tools {label}: {home}')
        self.inf(f'  {first[0]}')
        if changed:
            stale = self.configured_builds()
            if stale:
                self.wrn('These builds were configured before this change and '
                         'will flash with their old OpenOCD setting. Rebuild '
                         'each one pristine before flashing:\n  ' +
                         '\n  '.join(str(p) for p in stale))

    def find_progtools(self):
        found = {}

        def add(home, version):
            home = Path(home)
            if version is None:
                version = self.progtools_version(home)
            if version is None or not home.is_dir():
                return
            key = os.path.normcase(str(home.resolve()))
            if key not in found or version > found[key][1]:
                found[key] = (home.resolve(), version)

        for home, version in registry_progtools():
            add(home, version)
        if PROGTOOLS_DEFAULT_ROOT.is_dir():
            for child in PROGTOOLS_DEFAULT_ROOT.iterdir():
                add(child, None)
        return dict(found.values())

    @staticmethod
    def progtools_version(home):
        match = PROGTOOLS_DIR_RE.match(Path(home).name)
        return (int(match[1]), int(match[2])) if match else None

    @staticmethod
    def progtools_problem(home):
        if not (home / OPENOCD_EXE).is_file():
            return f'{OPENOCD_EXE} is missing'
        if not (home / OPENOCD_SCRIPTS / OPENOCD_TARGET).is_file():
            return 'no PSOC Edge E84 support (pse84.cfg is missing)'
        return None

    def set_openocd_cmake_args(self, openocd, scripts):
        current = self.config.get('build.cmake-args') or ''
        try:
            kept = [arg for arg in shlex.split(current)
                    if not any(re.match(rf'-D{var}(:[A-Z]+)?=', arg)
                               for var in OPENOCD_CMAKE_VARS)]
        except ValueError:
            self.die(f"This workspace's build.cmake-args setting cannot be "
                     f'read: {current!r}. Ask an instructor for help.')
        # CMake wants forward slashes; west build splits this value with shlex.
        new = shlex.join(kept + [f'-DOPENOCD={openocd.as_posix()}',
                                 f'-DOPENOCD_DEFAULT_PATH={scripts.as_posix()}'])
        if new == current:
            return False
        self.config.set('build.cmake-args', new, configfile=ConfigFile.LOCAL)
        self.inf('Set the board programmer for builds in this workspace.')
        return True

    def configured_builds(self):
        caches = list(self.root.glob('build*/CMakeCache.txt'))
        caches += self.manifest_dir.glob('labs/*/build*/CMakeCache.txt')
        return sorted(c.parent for c in caches)


def fmt_version(version):
    return '.'.join(str(v) for v in version)


def registry_progtools():
    if os.name != 'nt':
        return []
    import winreg

    uninstall = r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall'
    views = [(winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
             (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
             (winreg.HKEY_CURRENT_USER, 0)]
    results = []
    for hive, view in views:
        try:
            root = winreg.OpenKey(hive, uninstall, 0, winreg.KEY_READ | view)
        except OSError:
            continue
        with root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                try:
                    with winreg.OpenKey(root, winreg.EnumKey(root, i)) as key:
                        name = winreg.QueryValueEx(key, 'DisplayName')[0]
                        if not PROGTOOLS_NAME_RE.search(str(name)):
                            continue
                        location = winreg.QueryValueEx(key, 'InstallLocation')[0]
                        display = winreg.QueryValueEx(key, 'DisplayVersion')[0]
                except OSError:
                    continue
                match = re.match(r'(\d+)\.(\d+)', str(display))
                if location and match:
                    results.append((str(location).rstrip('\\/'),
                                    (int(match[1]), int(match[2]))))
    return results