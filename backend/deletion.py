"""Reversible file deletion, with a journal recovered before loading user data."""

import json
import ntpath
import os
import shutil
import uuid


class DeletionTransaction:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.directory = os.path.join(self.root, ".deletions", uuid.uuid4().hex)
        self.manifest = os.path.join(self.directory, "journal.json")
        self.state = {"committed": False, "snapshots": [], "files": []}

    def _save(self):
        os.makedirs(self.directory, exist_ok=True)
        temporary = self.manifest + ".tmp"
        # Relative paths keep pending recovery safe when the data volume moves.
        portable = {"committed": self.state["committed"]}
        for kind in ("snapshots", "files"):
            portable[kind] = [[os.path.relpath(path, self.root).replace("\\", "/") if path else None
                              for path in pair]
                              for pair in self.state[kind]]
        with open(temporary, "w", encoding="utf-8") as stream:
            json.dump(portable, stream, ensure_ascii=False)
        os.replace(temporary, self.manifest)

    def snapshot(self, path, writer):
        """Back up old bytes before replacing a JSON record."""
        backup = None
        if os.path.isfile(path):
            backup = f"{path}.delete-{uuid.uuid4().hex}.bak"
            try:
                shutil.copyfile(path, backup)
            except BaseException:
                if os.path.exists(backup):
                    os.remove(backup)
                raise
        self.state["snapshots"].append([path, backup])
        self._save()
        writer()

    def remove(self, path):
        """Rename pixels/directories to staging; never unlink before commit."""
        if not path or not os.path.exists(path):
            return
        if any(original == path for original, _ in self.state["files"]):
            return
        staged = os.path.join(self.directory, f"file-{len(self.state['files'])}")
        self.state["files"].append([path, staged])
        self._save()
        os.replace(path, staged)

    def commit(self):
        self.state["committed"] = True
        try:
            self._save()
        except BaseException:
            self.state["committed"] = False
            raise

    @staticmethod
    def _remove(path):
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        elif os.path.lexists(path):
            os.remove(path)

    def rollback(self):
        """Restore bytes without relying on the JSON writer that failed."""
        failures = []
        for original, staged in reversed(self.state["files"]):
            try:
                if os.path.exists(staged):
                    os.replace(staged, original)
                elif not os.path.exists(original):
                    raise FileNotFoundError(f"原文件与暂存文件均不存在，保留恢复日志: {staged}")
            except OSError as exc:
                failures.append(f"{original}: {exc}")
        for path, backup in reversed(self.state["snapshots"]):
            try:
                if backup and os.path.isfile(backup):
                    os.replace(backup, path)
                elif backup is None:
                    self._remove(path)
                elif not os.path.isfile(path):
                    raise FileNotFoundError(f"原记录与备份均不存在，保留恢复日志: {backup}")
            except OSError as exc:
                failures.append(f"{path}: {exc}")
        if failures:
            # Retain the journal and surviving backups so startup can retry.
            raise OSError("; ".join(failures))
        self._finish_directory()

    def _finish_directory(self):
        """Never discard unrecorded pixels when a journal is incomplete or damaged."""
        if not os.path.exists(self.directory):
            return
        unexpected = set(os.listdir(self.directory)) - {"journal.json", "journal.json.tmp"}
        if unexpected:
            raise OSError(f"删除恢复目录包含未识别内容，已保留日志与文件: {sorted(unexpected)}")
        self._remove(self.directory)

    def cleanup(self):
        """Committed data stays deleted even if garbage collection must retry."""
        for _, staged in self.state["files"]:
            self._remove(staged)
        for _, backup in self.state["snapshots"]:
            if backup:
                self._remove(backup)
        self._finish_directory()


def recover_deletions(root):
    directory = os.path.join(root, ".deletions")
    if not os.path.isdir(directory):
        return
    for entry in os.listdir(directory):
        transaction = DeletionTransaction(root)
        transaction.directory = os.path.join(directory, entry)
        transaction.manifest = os.path.join(transaction.directory, "journal.json")
        if not os.path.isfile(transaction.manifest):
            continue  # No original file is moved before the first journal exists.
        with open(transaction.manifest, encoding="utf-8") as stream:
            transaction.state = json.load(stream)
        for kind in ("snapshots", "files"):
            resolved = []
            for pair in transaction.state[kind]:
                paths = []
                for path in pair:
                    if path is None:
                        paths.append(None)
                        continue
                    # Windows journals must also recover in Linux containers.
                    # Reject absolute/drive paths before interpreting separators
                    # so a foreign drive cannot appear to be inside this root.
                    if (not isinstance(path, str) or not path or os.path.isabs(path)
                            or ntpath.isabs(path) or ntpath.splitdrive(path)[0]):
                        raise ValueError("删除恢复日志包含非法相对路径")
                    paths.append(os.path.abspath(os.path.join(root, path.replace("\\", "/"))))
                if any(path and os.path.commonpath((transaction.root, path)) != transaction.root for path in paths):
                    raise ValueError("删除恢复日志包含数据目录以外的路径")
                resolved.append(paths)
            transaction.state[kind] = resolved
        if transaction.state["committed"]:
            try:
                transaction.cleanup()
            except OSError as exc:
                print(f"⚠️ 已删除文件的暂存清理将在下次启动重试: {exc}")
        else:
            # If restoration fails, stop startup rather than load partial data.
            transaction.rollback()
