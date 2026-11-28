"""Exercise installer choices with resolved stand-ins for Windows shell links."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import windows_shortcuts as sc


class ShortcutTest(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.desktop, self.programs = root / 'Desktop', root / 'Programs'
        self.desktop.mkdir()
        self.programs.mkdir()
        self.inst = Path(r'D:\Custom Apps\ChangfuliElevatorDesktop')
        self.links = sc.Shortcuts(self.inst, self.desktop, self.programs)
        self.old_target = r'C:\Program Files\ChangfuliElevatorLedger\Uninstall.exe'
        self.our_target = r'D:\Custom Apps\ChangfuliElevatorDesktop\Uninstall.exe'

        def shell(operation, path, **fields):
            if operation == 'read':
                return path.read_text(encoding='utf-8').splitlines()[0]
            path.write_text(fields['target'] + '\n' + fields['arguments'], encoding='utf-8')

        self.enterContext(patch.object(sc, 'shell_link', side_effect=shell))

    def paths(self, name):
        return self.desktop / (name + '.lnk'), self.programs / name

    def test_legacy_shortcuts_survive_install_upgrade_and_uninstall(self):
        desktop, menu = self.paths(sc.PRODUCT)
        desktop.write_text(self.old_target)
        menu.mkdir()
        entries = [menu / (action + '.lnk') for action in sc.ACTIONS]
        for link in entries:
            link.write_text(self.old_target)
        alternate, folder = self.links.install()
        self.assertEqual((alternate, folder), self.paths(sc.ALTERNATE))
        self.assertEqual({link.name for link in folder.iterdir()}, {link.name for link in entries})
        alternate.write_text(self.our_target)
        self.assertEqual(self.links.install(), (alternate, folder))
        self.assertIn('windows_launcher.py', alternate.read_text(encoding='utf-8'))
        # Recorded desktop has since been redirected to 1.x.
        alternate.write_text(self.old_target)
        self.links.cleanup(recorded=(alternate, folder))
        self.assertFalse(folder.exists())
        for link in (desktop, alternate, *entries):
            self.assertEqual(link.read_text(), self.old_target)

    def test_free_and_owned_preferred_slots_and_obsolete_links(self):
        desktop, menu = self.paths(sc.PRODUCT)
        self.assertEqual(self.links.install(), (desktop, menu))
        desktop.write_text(self.our_target)
        old, old_menu = self.paths(sc.OLD)
        old.write_text(self.our_target)
        old_menu.mkdir()
        foreign = old_menu / '停止电梯管理系统 2.0.lnk'
        foreign.write_text(self.old_target)
        obsolete = old_menu / '启动电梯管理系统 2.0.lnk'
        obsolete.write_text(self.our_target)
        self.assertEqual(self.links.install(), (desktop, menu))
        self.assertIn('windows_launcher.py', desktop.read_text(encoding='utf-8'))
        self.assertIn(' --stop', (menu / '停止电梯管理系统.lnk').read_text(encoding='utf-8'))
        self.assertIn(' --data-folder', (menu / '打开数据目录.lnk').read_text(encoding='utf-8'))
        self.assertFalse(old.exists())
        self.assertFalse(obsolete.exists())
        old.write_text(self.old_target)
        obsolete.write_text(self.our_target)
        self.links.cleanup()
        self.assertFalse(desktop.exists())
        self.assertFalse(menu.exists())
        self.assertFalse(obsolete.exists())
        for link in (foreign, old):
            self.assertEqual(link.read_text(), self.old_target)

    def test_mixed_menu_and_independent_slots(self):
        desktop, menu = self.links.install()
        foreign = menu / 'other.txt'
        foreign.touch()
        alternate, alternate_menu = self.paths(sc.ALTERNATE)
        self.assertEqual(self.links.install(), (desktop, alternate_menu))
        self.assertEqual(list(menu.iterdir()), [foreign])
        foreign.unlink()
        desktop.write_text(self.old_target)
        self.assertEqual(self.links.install(), (alternate, menu))
        self.assertFalse(alternate_menu.exists())
        self.assertEqual(desktop.read_text(), self.old_target)

    def test_both_names_occupied(self):
        for name in (sc.PRODUCT, sc.ALTERNATE):
            _, folder = self.paths(name)
            folder.mkdir()
            (folder / '启动电梯管理系统.lnk').write_text('unresolved')
        with self.assertRaises(FileExistsError):
            self.links.install()
        self.assertEqual(list(self.desktop.iterdir()), [])
        self.links.cleanup()
        for name in (sc.PRODUCT, sc.ALTERNATE):
            self.assertEqual((self.programs / name / '启动电梯管理系统.lnk').read_text(), 'unresolved')

    def test_target_ownership_requires_complete_absolute_directory(self):
        root = r'C:\Program Files\Desktop'
        self.assertTrue(sc.owns_target(root, root.lower() + r'\runtime\pythonw.exe'))
        for target in (root, root + r'Backup\python.exe', root + r'\..\Legacy\python.exe',
                       '', 'runtime/python.exe', r'C:Desktop\Uninstall.exe', self.old_target):
            with self.subTest(target=target):
                self.assertFalse(sc.owns_target(root, target))
