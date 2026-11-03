"""Store approved calculation state and recover notes without resending a forecast."""
import base64
from pathlib import Path
from .accounts import digest, json_bytes
from .configuration import loads, read_json
from .operations import atomic_json
from .store import immutable
from .workspace_files import validated_files


class SessionWorkspace:
    def __init__(self, run):
        self.run = Path(run)
        self.latest = self.run / 'workspace' / 'latest.json'

    def files(self):
        if not self.latest.exists():
            return {}
        sha = read_json(self.latest)['sha256']
        data = (self.latest.parent / sha).read_bytes()
        if digest(data) != sha:
            raise ValueError('Workspace checkpoint mismatch')
        return loads(data)

    def commit(self, event, files):
        validated_files(files)
        data = json_bytes(files)
        sha = digest(data)
        immutable(self.latest.parent / sha, data)
        atomic_json(self.latest, {'event_id':event, 'sha256':sha})

    def collect(self):
        try:
            directory = self.run / 'notes'
            directory.mkdir(parents=True, exist_ok=True)
            manifest = {}
            for name, data in validated_files(self.files()).items():
                if name.startswith('notes/') and name.lower().endswith('.md'):
                    immutable(self.run / name, data)
                    manifest[name] = digest(data)
            immutable(self.run / 'notes-manifest.json', json_bytes(manifest))
        except Exception as error:
            atomic_json(self.run / 'notes-status.json', {'status':'failed', 'reason':str(error)})
            return False
        atomic_json(self.run / 'notes-status.json', {'status':'collected', 'count':len(manifest)})
        return True

    def add_note(self, markdown, turn):
        if not isinstance(markdown, str) or not markdown.strip():
            raise ValueError('Supply a nonempty Markdown note.')
        files = self.files()
        name = f'notes/turn-{turn}.md'
        while name in files:
            name = name[:-3] + '-note.md'
        files[name] = base64.b64encode(markdown.encode('utf-8')).decode('ascii')
        self.commit(f'note-{turn}', files)

    def has_note(self):
        return any(name.startswith('notes/') and name.lower().endswith('.md') and data.strip()
                   for name, data in validated_files(self.files()).items())

