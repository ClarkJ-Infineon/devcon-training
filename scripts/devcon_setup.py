# SPDX-License-Identifier: Apache-2.0
"""west devcon-setup: one-step workspace setup for the DevCon training.

Run after the workspace has been imported (west init + west update):

1. Installs requirements-devcon.txt into the Python that runs west.
2. Applies the LVGL patches listed in zephyr/patches.yml.
3. Fetches the PSOC Edge E84 flashloader from an immutable BSP commit.

Every step is safe to re-run.
"""

import json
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


class DevconSetup(WestCommand):

    def __init__(self):
        super().__init__(
            'devcon-setup',
            "install the training's Python packages, LVGL fixes and flash file",
            'Prepare an imported DevCon training workspace: install the '
            "training's Python packages, apply the LVGL patches and fetch "
            'the PSOC Edge E84 flashloader. Safe to re-run.')

    def do_add_parser(self, parser_adder):
        parser = parser_adder.add_parser(self.name, help=self.help,
                                         description=self.description)
        parser.add_argument('--skip-python', action='store_true',
                            help='do not install Python packages')
        return parser

    def do_run(self, args, unknown_args):
        self.root = Path(self.topdir)
        self.manifest_dir = Path(self.manifest.repo_abspath)

        self.banner('1/3 Python packages')
        if args.skip_python:
            self.inf('Skipped (--skip-python).')
        else:
            self.install_python()

        self.banner('2/3 LVGL training fixes')
        self.apply_patches()

        self.banner('3/3 PSOC Edge E84 flash file')
        self.fetch_flashloader()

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
