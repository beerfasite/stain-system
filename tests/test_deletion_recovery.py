"""Restart must finish or undo a deletion before any user data is loaded."""

import asyncio
from contextlib import ExitStack
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

from backend import main
from backend.deletion import DeletionTransaction, recover_deletions


class DeletionRecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.parent = Path(directory.name)
        self.root = self.parent / "original-data"
        self.patch_directory = self.root / "slide" / "patches"
        self.patch_directory.mkdir(parents=True)
        self.image = self.patch_directory / "patch.png"
        self.image.write_bytes(b"original patch pixels")
        self.meta = self.patch_directory / "meta.json"
        self.meta.write_text('[ {"patch_id": "patch", "image_path": "slide/patches/patch.png"} ]\n')
        self.cases = self.root / "cases.json"
        self.cases.write_text('{ "case": {"slides": ["slide"]} }\n')
        self.original_files = self._files(self.root)
        self.loaders = ("load_existing_files", "load_patch_meta", "load_batch_tasks",
                        "load_case_store", "load_evaluation_store")

    @staticmethod
    def _files(root):
        return {str(path.relative_to(root)): path.read_bytes()
                for path in root.rglob("*") if path.is_file()}

    def _interrupted_deletion(self, root=None):
        transaction = DeletionTransaction(str(root or self.root))
        transaction.snapshot(str(self.meta), lambda: self.meta.write_text("[]"))
        transaction.snapshot(str(self.cases), lambda: self.cases.write_text("{}"))
        transaction.remove(str(self.patch_directory))
        self.assertFalse(self.image.exists())
        self.assertEqual(self.cases.read_text(), "{}")
        return transaction

    def test_uncommitted_restart_restores_pixels_and_json_before_loading(self):
        self._interrupted_deletion()

        def verify_restored():
            self.assertEqual(self._files(self.root), self.original_files)

        with ExitStack() as stack:
            stack.enter_context(patch.object(main, "UPLOAD_DIR", str(self.root)))
            readers = [stack.enter_context(patch.object(main, name, side_effect=verify_restored))
                       for name in self.loaders]
            asyncio.run(main.startup_event())
        for reader in readers:
            reader.assert_called_once_with()
        recover_deletions(str(self.root))
        self.assertEqual(self._files(self.root), self.original_files,
                         "Recovery is idempotent across additional restarts")

    def test_committed_cleanup_failure_retries_without_restoring_deleted_data(self):
        transaction = self._interrupted_deletion()
        transaction.commit()
        staging = Path(transaction.state["files"][0][1])
        remove_tree = shutil.rmtree

        def fail_staging(path, *args, **kwargs):
            if Path(path) == staging:
                raise PermissionError("temporary permission failure")
            return remove_tree(path, *args, **kwargs)

        with patch("backend.deletion.shutil.rmtree", side_effect=fail_staging):
            with self.assertRaises(PermissionError):
                transaction.cleanup()
            recover_deletions(str(self.root))
        self.assertTrue(Path(transaction.manifest).is_file())
        self.assertFalse(self.patch_directory.exists())
        self.assertEqual(self.cases.read_text(), "{}")

        recover_deletions(str(self.root))
        self.assertFalse(Path(transaction.directory).exists())
        self.assertFalse(self.patch_directory.exists())
        self.assertEqual(self._files(self.root), {"cases.json": b"{}"})

    def test_pending_recovery_survives_copy_to_a_different_data_root(self):
        transaction = self._interrupted_deletion()
        journal = json.loads(Path(transaction.manifest).read_text())
        for category in ("snapshots", "files"):
            for pair in journal[category]:
                self.assertTrue(all(path is None or not Path(path).is_absolute() for path in pair))
        moved = self.parent / "container-data"
        shutil.copytree(self.root, moved)

        recover_deletions(str(moved))

        self.assertEqual(self._files(moved), self.original_files)
        self.assertFalse(self.image.exists(), "Restoring a copied volume must not modify the old root")
        self.assertEqual(self.cases.read_text(), "{}")
        self.assertTrue(Path(transaction.manifest).exists())

    def test_failed_recovery_stops_startup_before_loading_partial_data(self):
        transaction = self._interrupted_deletion()
        staged = Path(transaction.state["files"][0][1])
        replace = main.os.replace

        def fail_restore(source, destination):
            if Path(source) == staged:
                raise PermissionError("cannot restore staged images")
            return replace(source, destination)

        with ExitStack() as stack:
            stack.enter_context(patch.object(main, "UPLOAD_DIR", str(self.root)))
            stack.enter_context(patch("backend.deletion.os.replace", side_effect=fail_restore))
            readers = [stack.enter_context(patch.object(main, name)) for name in self.loaders]
            with self.assertRaises(OSError):
                asyncio.run(main.startup_event())
        for reader in readers:
            reader.assert_not_called()
        self.assertTrue(Path(transaction.manifest).exists())
        self.assertFalse(self.image.exists())

        recover_deletions(str(self.root))
        self.assertEqual(self._files(self.root), self.original_files,
                         "A successful retry must also restore snapshots inside the staged directory")

    def test_windows_journal_restores_on_another_platform_after_volume_copy(self):
        transaction = self._interrupted_deletion()
        journal = json.loads(Path(transaction.manifest).read_text())
        for category in ("snapshots", "files"):
            journal[category] = [[path.replace("/", "\\") if path else None for path in pair]
                                 for pair in journal[category]]
        Path(transaction.manifest).write_text(json.dumps(journal))
        moved = self.parent / "linux-container-data"
        shutil.copytree(self.root, moved)

        recover_deletions(str(moved))

        self.assertEqual(self._files(moved), self.original_files)
        self.assertTrue(Path(transaction.manifest).exists())

    def test_writer_normalizes_windows_relative_path_separators(self):
        transaction = self._interrupted_deletion()
        relative_path = os.path.relpath
        with patch("backend.deletion.os.path.relpath", side_effect=lambda *args: relative_path(*args).replace("/", "\\")):
            transaction._save()
        journal = json.loads(Path(transaction.manifest).read_text())
        for category in ("snapshots", "files"):
            for pair in journal[category]:
                self.assertTrue(all(path is None or "\\" not in path for path in pair))
        recover_deletions(str(self.root))
        self.assertEqual(self._files(self.root), self.original_files)

    def test_missing_staged_path_preserves_pixels_and_journal_for_repair(self):
        transaction = self._interrupted_deletion()
        journal = json.loads(Path(transaction.manifest).read_text())
        original_journal = json.loads(json.dumps(journal))
        staged_directory = Path(transaction.state["files"][0][1])
        journal["files"][0][1] += "-missing"
        Path(transaction.manifest).write_text(json.dumps(journal))

        with self.assertRaises(OSError):
            recover_deletions(str(self.root))

        self.assertTrue(Path(transaction.manifest).is_file())
        self.assertEqual((staged_directory / "patch.png").read_bytes(), b"original patch pixels")
        Path(transaction.manifest).write_text(json.dumps(original_journal))
        recover_deletions(str(self.root))
        self.assertEqual(self._files(self.root), self.original_files)

    def test_unknown_staging_contents_are_not_deleted_by_rollback(self):
        transaction = self._interrupted_deletion()
        unexpected = Path(transaction.directory) / "unrecorded-image.png"
        unexpected.write_bytes(b"preserve unknown image")

        with self.assertRaises(OSError):
            recover_deletions(str(self.root))

        self.assertEqual(unexpected.read_bytes(), b"preserve unknown image")
        self.assertTrue(Path(transaction.manifest).is_file())
        unexpected.rename(self.parent / "recovered-unknown-image.png")
        recover_deletions(str(self.root))
        self.assertEqual(self._files(self.root), self.original_files)

    def test_windows_parent_traversal_is_rejected_without_touching_data(self):
        transaction = self._interrupted_deletion()
        journal = json.loads(Path(transaction.manifest).read_text())
        journal["files"][0][0] = "..\\..\\outside-data.png"
        Path(transaction.manifest).write_text(json.dumps(journal))
        before = self._files(self.root)

        with self.assertRaises(ValueError):
            recover_deletions(str(self.root))

        self.assertEqual(self._files(self.root), before)


if __name__ == "__main__":
    unittest.main()
