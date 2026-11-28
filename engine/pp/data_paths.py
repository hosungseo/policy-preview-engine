"""Persistent user state with a resumable, source-specific migration transaction."""
import base64
import hashlib
import json
import os
from pathlib import Path
import sys
import threading
from uuid import uuid4

from . import filelock_util

_seen = set()
_mutex = threading.RLock()


def user_data_dir():
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Application Support' / 'policy-preview'
    if sys.platform == 'win32':
        return Path(os.environ.get('APPDATA') or Path.home() / 'AppData' / 'Roaming') / 'policy-preview'
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local' / 'share') / 'policy-preview'


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid4().hex + '.tmp')
    try:
        with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        # The journal and completion marker must survive an interrupted process.
        from .monthly import _sync_dir
        _sync_dir(path.parent)
    finally:
        temp.unlink(missing_ok=True)


def _digest(content):
    return hashlib.sha256(content).hexdigest()


def _sources(legacy):
    result = {}
    for name, source in (('ledger', legacy / 'ledger'), ('cases', legacy / 'cases'),
                         ('runs', legacy / 'runs'), ('runs', legacy.parent / 'runs')):
        if not source.exists():
            continue
        for path in source.rglob('*'):
            if path.is_symlink():
                raise ValueError()
            if not path.is_file() or path.suffix in {'.lock', '.tmp'}:
                continue
            key = str(Path(name) / path.relative_to(source))
            content = path.read_bytes()
            if key in result and result[key] != content:
                raise ValueError()
            result[key] = content
    return result


def migrate(legacy, destination):
    """Plan before copying; persist completion independently of mutable live state.

    Source snapshots remain untouched. A changed legacy snapshot requires manual
    reconciliation; changes in the new live destination never restart migration.
    Both locks use the normal ledger's bounded five-second wait.
    """
    key = (str(legacy.resolve()), str(destination.resolve()))
    with _mutex:
        if key in _seen or legacy.resolve() == destination.resolve():
            return destination
        handles = []
        try:
            marker = destination / '.migrations' / (_digest(key[0].encode()) + '.json')
            source = _sources(legacy)
            if not source:
                return destination
            hashes = {name: _digest(content) for name, content in source.items()}
            previous = json.loads(marker.read_text()) if marker.exists() else None
            if previous and previous['state'] == 'complete':
                if previous['source'] != hashes:
                    raise ValueError()
                _seen.add(key)
                return destination
            # Stable ordering also avoids deadlocks when multiple old installs start.
            for root in sorted({destination / 'ledger', legacy / 'ledger'}, key=lambda p: str(p.resolve())):
                root.mkdir(parents=True, exist_ok=True)
                handle = os.fdopen(os.open(root / 'ledger.lock', os.O_RDWR | os.O_CREAT, 0o600), 'r+')
                handles.append(handle)
                filelock_util.wait_file(handle)
            source = _sources(legacy)
            hashes = {name: _digest(content) for name, content in source.items()}
            previous = json.loads(marker.read_text()) if marker.exists() else None
            if previous:
                if previous['source'] != hashes:
                    raise ValueError()
                if previous['state'] == 'complete':
                    _seen.add(key)
                    return destination
                if previous['state'] != 'prepared':
                    raise ValueError()
                transaction = previous
            else:
                files = {}
                for name, content in source.items():
                    target = destination / name
                    before = target.read_bytes() if target.exists() else None
                    if Path(name).parent == Path('ledger') and Path(name).suffix == '.json':
                        doc = json.loads(content)
                        if doc.get('schema') != 'pp.ledger/1' or any(e['status'] == 'reserved' for e in doc['entries']):
                            raise ValueError()
                        if before is not None:
                            current = json.loads(before)
                            if any(current.get(k) != doc.get(k) for k in ('schema', 'month', 'tz')):
                                raise ValueError()
                            by_id = {e['entry_id']: e for e in current['entries']}
                            for entry in doc['entries']:
                                if entry['entry_id'] in by_id and by_id[entry['entry_id']] != entry:
                                    raise ValueError()
                                by_id[entry['entry_id']] = entry
                            current['entries'] = list(by_id.values())
                            doc = current
                        content = json.dumps(doc, ensure_ascii=False).encode()
                    elif before is not None and before != content:
                        raise ValueError()
                    files[name] = dict(before=_digest(before) if before is not None else None,
                                       after=_digest(content), content=base64.b64encode(content).decode())
                transaction = dict(state='prepared', source=hashes, files=files)
                _write(marker, json.dumps(transaction).encode())
            for name, item in transaction['files'].items():
                relative = Path(name)
                if relative.is_absolute() or '..' in relative.parts:
                    raise ValueError()
                target = destination / relative
                actual = _digest(target.read_bytes()) if target.exists() else None
                if actual == item['after']:
                    continue
                if actual != item['before']:
                    raise ValueError()
                content = base64.b64decode(item['content'], validate=True)
                if _digest(content) != item['after']:
                    raise ValueError()
                _write(target, content)
            _write(marker, json.dumps(dict(state='complete', source=hashes)).encode())
            _seen.add(key)
            return destination
        except (OSError, ValueError, KeyError, TypeError):
            from .mcp_setup import SetupError
            raise SetupError('ledger_unavailable', '기존 기록을 안전하게 옮길 수 없습니다. 이전 실행을 종료하고 설치 담당자에게 기록 병합을 요청하세요. 원본은 지우지 않았습니다.') from None
        finally:
            for handle in reversed(handles):
                filelock_util.unlock_file(handle)
                handle.close()
