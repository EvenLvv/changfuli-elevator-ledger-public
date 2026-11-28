"""Manage all-users shortcuts for one install. NSIS supplies the shell folders."""
import errno
import json
import ntpath
import os
from pathlib import Path, PureWindowsPath
import stat
import subprocess
import sys
from uuid import uuid4


PRODUCT = '昌福里社区电梯管理系统'
ALTERNATE = PRODUCT + '（独立桌面版）'
OLD = PRODUCT + ' 2.0'
ACTIONS = {
    '启动电梯管理系统': '',
    '停止电梯管理系统': ' --stop',
    '打开数据目录': ' --data-folder',
    '卸载电梯管理系统': None,
}


def owns_target(inst_dir, target):
    if not target or not PureWindowsPath(target).is_absolute():
        return False
    # On Windows realpath also resolves junctions and short (8.3) names.
    root = PureWindowsPath(ntpath.realpath(str(inst_dir)))
    return root in PureWindowsPath(ntpath.realpath(target)).parents


def ordinary_mode(path):
    """A missing entry is free. Reparse points are occupied and never traversed."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if getattr(info, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return 0
    return info.st_mode


# Paths are data in the child environment, never interpolated into PowerShell.
SHELL_SCRIPT = """
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$p = ConvertFrom-Json $env:CHANGFULI_SHORTCUT
$shell = New-Object -ComObject WScript.Shell
if ($p.operation -eq 'read') {
    try { [Console]::Write($shell.CreateShortcut($p.path).TargetPath) }
    catch { } # An unreadable link cannot prove ownership.
} else {
    $link = $shell.CreateShortcut($p.path)
    $link.TargetPath = $p.target
    $link.Arguments = $p.arguments
    $link.WorkingDirectory = $p.directory
    $link.IconLocation = $p.icon
    $link.Save()
}
"""


def shell_link(operation, path, **fields):
    import ctypes
    system = ctypes.create_unicode_buffer(32768)
    if not ctypes.windll.kernel32.GetSystemDirectoryW(system, len(system)):
        raise ctypes.WinError()
    powershell = Path(system.value) / 'WindowsPowerShell/v1.0/powershell.exe'
    env = dict(os.environ, CHANGFULI_SHORTCUT=json.dumps(dict(operation=operation, path=str(path), **fields)))
    return subprocess.check_output([str(powershell), '-NoProfile', '-NonInteractive', '-Command', SHELL_SCRIPT],
                                   env=env, encoding='utf-8')


def menu_links(folder):
    for action, flag in ACTIONS.items():
        yield folder / (action + '.lnk'), flag
        if folder.name == OLD:
            yield folder / (action + ' 2.0.lnk'), flag


class Shortcuts:
    def __init__(self, inst_dir, desktop, programs):
        self.inst_dir = inst_dir
        self.desktop = desktop
        self.programs = programs

    def owned(self, link):
        return stat.S_ISREG(ordinary_mode(link) or 0) and owns_target(self.inst_dir, shell_link('read', link))

    def menu_available(self, folder):
        mode = ordinary_mode(folder)
        if mode is None:
            return True
        expected = {link for link, _ in menu_links(folder)}
        return stat.S_ISDIR(mode) and all(link in expected and self.owned(link) for link in folder.iterdir())

    def install(self):
        desktops = (self.desktop / (name + '.lnk') for name in (PRODUCT, ALTERNATE))
        folders = (self.programs / name for name in (PRODUCT, ALTERNATE))
        desktop = next((link for link in desktops if ordinary_mode(link) is None or self.owned(link)), None)
        menu = next((folder for folder in folders if self.menu_available(folder)), None)
        if desktop is None or menu is None:
            raise FileExistsError('Both shortcut names are occupied. Check the desktop and Start Menu.')
        menu.mkdir(exist_ok=True)
        for link, flag in [(desktop, ''), *menu_links(menu)]:
            if link.parent == menu and not stat.S_ISDIR(ordinary_mode(menu) or 0):
                raise FileExistsError(menu)
            self.write(link, flag)
        self.cleanup(keep_desktop=desktop, keep_menu=menu)
        return desktop, menu

    def write(self, link, flag):
        # Save a fresh link so inherited shell flags and hard links are never modified in place.
        # Inherit the all-users ACL. A private temp directory can leave the installed
        # link readable only by the elevated installer account after a same-volume move.
        staging = link.parent / ('.' + uuid4().hex)
        staging.mkdir()
        fresh = staging / 'new.lnk'
        try:
            target = 'Uninstall.exe' if flag is None else r'runtime\pythonw.exe'
            launcher = self.inst_dir / 'scripts' / 'windows_launcher.py'
            shell_link('write', fresh, target=str(self.inst_dir / target),
                       arguments='' if flag is None else f'"{launcher}"{flag}',
                       directory=str(self.inst_dir), icon=str(self.inst_dir / 'desktop-app-2.0.ico') + ',0')
            if self.owned(link):
                fresh.replace(link)
            elif ordinary_mode(link) is None:
                fresh.rename(link)  # Windows rename refuses a newly occupied destination.
            else:
                raise FileExistsError(link)
        finally:
            fresh.unlink(missing_ok=True)
            staging.rmdir()

    def cleanup(self, keep_desktop=None, keep_menu=None, recorded=()):
        # Registry paths are hints. Only operate on known names in the NSIS shell roots.
        desktops = [self.desktop / (name + '.lnk') for name in (PRODUCT, ALTERNATE, OLD)]
        folders = [self.programs / name for name in (PRODUCT, ALTERNATE, OLD)]
        for link in desktops:
            if link != keep_desktop and self.owned(link):
                link.unlink()
        for folder in folders:
            if folder == keep_menu or not stat.S_ISDIR(ordinary_mode(folder) or 0):
                continue
            removed = False
            for link, _ in menu_links(folder):
                if self.owned(link):
                    link.unlink()
                    removed = True
            if (removed or folder in recorded) and not any(folder.iterdir()):
                try:
                    folder.rmdir()
                except OSError as exc:
                    if exc.errno != errno.ENOTEMPTY:
                        raise


def main(operation, inst_dir, desktop, programs, key_name):
    import winreg
    shortcuts = Shortcuts(Path(inst_dir), Path(desktop), Path(programs))
    names = ('DesktopShortcut', 'StartMenuFolder')
    if operation == 'install':
        paths = shortcuts.install()
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, key_name, 0,
                                winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as key:
            for name, path in zip(names, paths):
                winreg.SetValueEx(key, name, 0, winreg.REG_SZ, str(path))
    elif operation == 'uninstall':
        recorded = []
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_name, 0,
                            winreg.KEY_QUERY_VALUE | winreg.KEY_WOW64_64KEY) as key:
            for name in names:
                try:
                    value, kind = winreg.QueryValueEx(key, name)
                except FileNotFoundError:  # Older installers did not record names.
                    continue
                if kind == winreg.REG_SZ:
                    recorded.append(Path(value))
        shortcuts.cleanup(recorded=recorded)
    else:
        raise ValueError(operation)


if __name__ == '__main__':
    main(*sys.argv[1:])
