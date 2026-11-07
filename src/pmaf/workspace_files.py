"""Portable, bounded regular-file snapshots exchanged with an isolated calculation."""
import base64
import os
import stat
from pathlib import Path, PureWindowsPath

MAX_FILES_BYTES = 1024 * 1024
MAX_WIRE_BYTES = 2 * 1024 * 1024


def validated_files(snapshot):
    if not isinstance(snapshot, dict) or len(snapshot) > 4096:
        raise ValueError('Invalid workspace snapshot')
    files = {}
    paths = {}
    size = 0
    for name, encoded in snapshot.items():
        if not isinstance(name, str) or len(name) > 240:
            raise ValueError('Invalid workspace filename')
        parts = name.split('/')
        if parts[0].casefold() == 'notes' and (parts[0] != 'notes' or len(parts) == 1):
            raise ValueError('notes is a directory reserved for Markdown files')
        for part in parts:
            if (not part or part.endswith(('.', ' ')) or PureWindowsPath(part).is_reserved()
                    or any(ord(c) < 32 or c in '<>:"\\|?*' for c in part)):
                raise ValueError('Unsafe workspace filename')
        for i in range(1, len(parts)+1):
            path = '/'.join(parts[:i])
            entry = (path, i == len(parts))
            if paths.setdefault(path.casefold(), entry) != entry:
                raise ValueError('Conflicting workspace names')
        data = base64.b64decode(encoded, validate=True)
        size += len(data)
        if size > MAX_FILES_BYTES:
            raise ValueError('Workspace size exceeded')
        if name.startswith('notes/') and name.lower().endswith('.md'):
            data.decode('utf-8')
        files[name] = data
    return files


def restore_workspace(root, snapshot):
    for name, data in validated_files(snapshot).items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    (root / 'notes').mkdir(exist_ok=True)


def snapshot_workspace(root):
    # Linux worker only. Walk via directory descriptors and refuse link targets.
    snapshot = {}
    remaining = MAX_FILES_BYTES
    for parent, dirs, names, fd in os.fwalk(root, follow_symlinks=False):
        for name in names:
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode):
                continue
            with os.fdopen(os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                   dir_fd=fd), 'rb') as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ValueError('Invalid workspace entry')
                data = stream.read(remaining + 1)
            remaining -= len(data)
            if remaining < 0 or len(snapshot) >= 4096:
                raise ValueError('Workspace size exceeded')
            relative = (Path(parent) / name).relative_to(root).as_posix()
            snapshot[relative] = base64.b64encode(data).decode('ascii')
    validated_files(snapshot)
    return snapshot

