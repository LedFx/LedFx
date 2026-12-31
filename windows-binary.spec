# -*- mode: python ; coding: utf-8 -*-
import os
import shutil
from hiddenimports import hiddenimports
from installer.licenses import license_datas
from installer.own_modules import own_modules_data
from installer.windows_version import COPYRIGHT, PUBLISHER, nsis_defines, windows_version
from ledfx.consts import PROJECT_VERSION
from PIL import Image
from PyInstaller.utils.hooks import collect_dynamic_libs, collect_data_files, collect_submodules, copy_metadata
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

spec_root = os.path.abspath(SPECPATH)

venv_root = os.path.abspath(os.path.join(SPECPATH, '..'))
block_cipher = None
print(venv_root)

# Collect NumPy binaries and data files (required for NumPy 2.x)
numpy_binaries = collect_dynamic_libs('numpy')
numpy_datas = collect_data_files('numpy', include_py_files=True)
numpy_hiddenimports = collect_submodules('numpy')

# Collect lifx-async package metadata (required by lifx/__init__.py for importlib.metadata)
lifx_metadata = copy_metadata('lifx-async')

# Remove the ledfx.env file if it exists
os.remove("ledfx.env") if os.path.exists("ledfx.env") else None

# Collect ledfx_assets excluding animated_frames source PNGs
import glob
ledfx_assets_datas = []
for filepath in glob.glob(f'{spec_root}/ledfx_assets/**/*', recursive=True):
    if os.path.isfile(filepath) and 'animated_frames' not in filepath:
        rel_dir = os.path.relpath(os.path.dirname(filepath), spec_root)
        ledfx_assets_datas.append((filepath, rel_dir))

# Get environment variables
github_ref = os.getenv('GITHUB_REF')
github_sha_value = os.getenv('GITHUB_SHA')

# Initialize variables
variables = [f"GITHUB_SHA = {github_sha_value}"]
SHOW_CONSOLE = True

# Check if this is a release: only a pushed tag is, as in ci.yml's Plan job
is_release = bool(github_ref and 'refs/tags/' in github_ref) and os.getenv('GITHUB_EVENT_NAME') == 'push'
if is_release:
    # cleanup github_ref to remove /refs/tags/v and leave just the version
    github_ref_cleaned = github_ref.replace('refs/tags/v', '')
    assert PROJECT_VERSION == github_ref_cleaned, "Version and Tag do not match - aborting release."
    variables.append('IS_RELEASE = true')
    SHOW_CONSOLE = False
else:
    variables.append('IS_RELEASE = false')

# Write to ledfx.env file
with open('ledfx.env', 'a') as file:
    file.write('\n'.join(variables))

version = windows_version(PROJECT_VERSION, github_sha_value, release=is_release)
version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=version.number, prodvers=version.number),
    kids=[
        # 0409, 04B0: English, Unicode
        StringFileInfo([StringTable('040904B0', [
            StringStruct('CompanyName', PUBLISHER),
            StringStruct('FileDescription', 'LedFx' + version.label),
            StringStruct('FileVersion', version.dotted),
            StringStruct('InternalName', 'LedFx'),
            StringStruct('LegalCopyright', COPYRIGHT),
            StringStruct('OriginalFilename', 'LedFx.exe'),
            StringStruct('ProductName', 'LedFx'),
            StringStruct('ProductVersion', version.shown),
        ])]),
        VarFileInfo([VarStruct('Translation', [0x0409, 0x04B0])]),
    ],
)

a = Analysis([f'{spec_root}\\ledfx\\__main__.py'],
             pathex=[f'{spec_root}', f'{spec_root}\\ledfx'],
             binaries=numpy_binaries,
             datas=[(f'{spec_root}/ledfx/', 'ledfx/'), (f'{spec_root}/ledfx_assets/tray.png','.'), (f'{spec_root}/ledfx.env','.')] + [own_modules_data(workpath)] + ledfx_assets_datas + numpy_datas + lifx_metadata,
             hiddenimports=hiddenimports + numpy_hiddenimports,
             hookspath=[f'{venv_root}\\lib\\site-packages\\pyupdater\\hooks'],
             runtime_hooks=[],
             excludes=[],
             win_no_prefer_redirects=False,
             win_private_assemblies=False,
             cipher=block_cipher,
             noarchive=False)
a.datas += license_datas(a.scripts + a.pure + a.binaries + a.datas)
pyz = PYZ(a.pure, a.zipped_data,
             cipher=block_cipher)
exe = EXE(pyz,
          a.scripts,
          [],
          exclude_binaries=True,
          name='LedFx',
          debug=False,
          bootloader_ignore_signals=False,
          strip=False,
          upx=False,  # it breaks the signatures of the files it packs
          console=SHOW_CONSOLE,
          version=version_info,
          icon=f'{spec_root}\\ledfx_assets\\discord.ico')
coll = COLLECT(exe,
               a.binaries,
               a.zipfiles,
               a.datas,
               strip=False,
               upx=False,
               name='LedFx')

# As one of the datas it would go into _internal, where nobody looks.
shutil.copy(f'{spec_root}/LICENSE.txt', os.path.join(DISTPATH, 'LedFx'))

# ledfx.nsi gives the setup the same version
with open(os.path.join(DISTPATH, 'version.nsh'), 'w', encoding='utf-8') as file:
    file.write(nsis_defines(version))

# The setup's pictures, without transparency and as bitmaps: NSIS reads no other
os.makedirs(os.path.join(DISTPATH, 'pictures'), exist_ok=True)
for picture in glob.glob(f'{spec_root}/installer/icons/setup-*.png'):
    name = os.path.splitext(os.path.basename(picture))[0]
    Image.open(picture).convert('RGB').save(os.path.join(DISTPATH, 'pictures', name + '.bmp'))

# Cleanup ledfx.env
os.remove("ledfx.env")