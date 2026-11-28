"""Closure regressions and the Haiku 5.5 short structured-task contract (offline)."""
import io
import json
import logging
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from pp import budget, config, data_paths, filelock_util, law_check, law_mcp, llm, mcp_setup, service
from test_egm_mock_e2e import offline_env  # noqa: F401

@pytest.fixture(autouse=True)
def isolate(offline_env):
    pass


def legacy_tree(tmp_path):
    old, new = tmp_path / 'old', tmp_path / 'new'
    (old / 'cases/cs_12345678').mkdir(parents=True)
    (old / 'cases/cs_12345678/case.json').write_text('{"versions":[0]}')
    (old / 'runs').mkdir()
    (old / 'runs/a.json').write_text('{"done":true}')
    return old, new


def test_migration_restart_after_destination_mutation(tmp_path):
    old, new = legacy_tree(tmp_path)
    data_paths.migrate(old, new)
    changed = new / 'cases/cs_12345678/case.json'
    changed.write_text('{"versions":[0,1]}')
    data_paths._seen.clear()
    assert data_paths.migrate(old, new) == new
    assert json.loads(changed.read_text())['versions'] == [0, 1]
    assert (old / 'cases/cs_12345678/case.json').exists()


def test_migration_busy_lock_waits_and_two_starters_succeed(tmp_path):
    old, new = legacy_tree(tmp_path)
    lock = new / 'ledger/ledger.lock'
    lock.parent.mkdir(parents=True)
    with lock.open('a+') as handle:
        filelock_util.lock_file(handle, nonblocking=True)
        with ThreadPoolExecutor(2) as pool:
            futures = [pool.submit(data_paths.migrate, old, new) for _ in range(2)]
            time.sleep(.15)
            filelock_util.unlock_file(handle)
            assert [f.result() for f in futures] == [new, new]
    data_paths._seen.clear()
    assert data_paths.migrate(old, new) == new


def test_migration_two_new_processes(tmp_path):
    old, new = legacy_tree(tmp_path)
    code = 'from pathlib import Path;from pp.data_paths import migrate;import sys;migrate(Path(sys.argv[1]),Path(sys.argv[2]))'
    children = [subprocess.Popen([sys.executable, '-c', code, str(old), str(new)], stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(2)]
    for child in children:
        _, error = child.communicate(timeout=10)
        assert child.returncode == 0, error.decode()


def test_migration_crash_after_first_write_resumes(tmp_path, monkeypatch):
    old, new = legacy_tree(tmp_path)
    original = data_paths._write
    def interrupted(path, content):
        original(path, content)
        if path == new / 'cases/cs_12345678/case.json':
            raise OSError('simulated power loss after atomic copy')
    monkeypatch.setattr(data_paths, '_write', interrupted)
    with pytest.raises(mcp_setup.SetupError):
        data_paths.migrate(old, new)
    data_paths._seen.clear()
    monkeypatch.setattr(data_paths, '_write', original)
    data_paths.migrate(old, new)
    assert (new / 'runs/a.json').read_bytes() == (old / 'runs/a.json').read_bytes()
    (new / 'cases/cs_12345678/case.json').write_text('{"versions":[0,1]}')
    data_paths._seen.clear()
    data_paths.migrate(old, new)


@pytest.mark.parametrize('title', ['신청은 무료 규정', '본 규정', '지원대상규정'])
def test_short_notice_cannot_become_trusted_law_title(title):
    client = law_mcp.Client(title + '에 따릅니다.')
    client.guard.names.add(title)
    with pytest.raises(law_mcp.GuardBlocked):
        client.call('search_law_name', query=title)
    assert client.outbound['law_mcp_calls'] == 0


def test_known_short_title_still_works():
    guard = law_mcp.Guard('건축법에 따릅니다.')
    guard.names.add('건축법')
    guard.check('search_law_name', {'query': '건축법'})


def test_public_docs_scan_residual_internal_variants():
    root=Path(__file__).resolve().parents[2]
    for path in (root/'docs').rglob('*.md'):
        text=path.read_text()
        assert not any(s in text for s in ('백번이 정한','오너가 정함','오너가 맡긴','오너 결정','[오너]','2026-11-28 확정 2026-11-28','Orca','orca_session_id:','/Users/','plugin://'))

