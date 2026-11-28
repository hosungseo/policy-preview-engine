"""Persistent user state and conservative, additive migration from source installs."""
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
    finally:
        temp.unlink(missing_ok=True)


def migrate(legacy, destination):
    """Copy durable state without deleting originals or overwriting conflicting records.

    Both ledger locks are held throughout migration. Active/reserved legacy work must
    be finished in the previous install first; an ambiguous migration fails closed.
    """
    key = (str(legacy.resolve()), str(destination.resolve()))
    with _mutex:
        if key in _seen or legacy.resolve() == destination.resolve():
            return destination
        if not any((legacy / name).exists() for name in ('ledger', 'cases', 'runs')) and not (legacy.parent / 'runs').exists():
            _seen.add(key)
            return destination
        handles = []
        try:
            for root in (destination / 'ledger', legacy / 'ledger'):
                root.mkdir(parents=True, exist_ok=True)
                handle = os.fdopen(os.open(root / 'ledger.lock', os.O_RDWR | os.O_CREAT, 0o600), 'r+')
                handles.append(handle)
                filelock_util.lock_file(handle, nonblocking=True)
            for path in (legacy / 'ledger').glob('????-??.json'):
                doc = json.loads(path.read_text(encoding='utf-8'))
                if doc.get('schema') != 'pp.ledger/1' or any(e['status'] == 'reserved' for e in doc['entries']):
                    raise ValueError()
                target = destination / 'ledger' / path.name
                if target.exists():
                    current = json.loads(target.read_text(encoding='utf-8'))
                    if any(current.get(k) != doc.get(k) for k in ('schema', 'month', 'tz')):
                        raise ValueError()
                    by_id = {e['entry_id']: e for e in current['entries']}
                    for entry in doc['entries']:
                        if entry['entry_id'] in by_id and by_id[entry['entry_id']] != entry:
                            raise ValueError()
                        by_id[entry['entry_id']] = entry
                    current['entries'] = list(by_id.values())
                    doc = current
                _write(target, json.dumps(doc, ensure_ascii=False).encode('utf-8'))
            for name, source in (('cases', legacy / 'cases'), ('runs', legacy / 'runs'), ('runs', legacy.parent / 'runs')):
                if not source.exists():
                    continue
                for path in source.rglob('*'):
                    if path.is_symlink():
                        raise ValueError()
                    if not path.is_file() or path.suffix in {'.lock', '.tmp'}:
                        continue
                    target = destination / name / path.relative_to(source)
                    content = path.read_bytes()
                    if target.exists():
                        if target.read_bytes() != content:
                            raise ValueError()
                    else:
                        _write(target, content)
            _seen.add(key)
            return destination
        except (OSError, ValueError, KeyError, TypeError):
            from .mcp_setup import SetupError
            raise SetupError('ledger_unavailable', '기존 기록을 안전하게 옮길 수 없습니다. 이전 실행을 종료하고 설치 담당자에게 기록 병합을 요청하세요. 원본은 지우지 않았습니다.') from None
        finally:
            for handle in reversed(handles):
                filelock_util.unlock_file(handle)
                handle.close()
