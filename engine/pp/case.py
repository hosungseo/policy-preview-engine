"""Local immutable EGM artifacts and a locked, atomically replaced case index."""
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
from uuid import uuid4

from . import config, filelock_util, lines, mcp_setup

_ID = re.compile(r"^(cs_[0-9a-f]{8})(?:\.(v\d|rev[1-9]\d*|int[1-9]\d*|law[1-9]\d*))?$")


def now():
    return datetime.now(timezone(timedelta(hours=9))).isoformat()


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def identity(value, kind=None):
    match = _ID.fullmatch(value) if isinstance(value, str) else None
    if not match or (kind is not None and not (match[2] or "").startswith(kind)):
        raise mcp_setup.SetupError("wrong_id_kind")
    return match[1], match[2]


def folder(value):
    return config.data_dir() / "cases" / identity(value)[0]


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise mcp_setup.SetupError("case_not_found") from None


def _write(path, data, *, immutable=False):
    if immutable and path.exists():
        raise mcp_setup.SetupError("internal_error")
    temporary = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        if os.name == "posix":
            directory_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory_fd)
            finally:
                os.close(directory_fd)
    finally:
        temporary.unlink(missing_ok=True)


class Record:
    def __init__(self, directory, index):
        self.directory, self.data = directory, index

    def artifact(self, value, kind=None):
        case_id, name = identity(value, kind)
        if case_id != self.data["id"] or name is None:
            raise mcp_setup.SetupError("wrong_id_kind")
        return _read(self.directory / (name + ".json"))

    def put(self, artifact):
        _, name = identity(artifact["id"])
        _write(self.directory / (name + ".json"), artifact, immutable=True)

    def confirmations(self, version_id):
        while version_id:
            for check in reversed(self.data["confirmations"]):
                if check["version_id"] == version_id:
                    return {k: check[k] for k in ("text_status", "no_unannounced_decision", "no_personal_data", "i_confirm_public")}
            version_id = self.artifact(version_id, "v")["parent_id"]
        raise mcp_setup.SetupError("public_check_required")

    def confirm(self, version_id, public_check):
        self.data["confirmations"].append(dict(public_check, version_id=version_id, at=now()))

    def add_version(self, text, *, parent_id=None, batch=None, changes=None, edited_lines=None, public_check=None):
        ordinal = len(self.data["versions"])
        if ordinal >= 10:
            raise mcp_setup.SetupError("version_limit")
        version = dict(schema="pp.version/1", id=f"{self.data['id']}.v{ordinal}", case_id=self.data["id"],
                       ordinal=ordinal, parent_id=parent_id, text=text, lines=lines.split(text), line_rule=lines.RULE,
                       sha256=digest(text), changes=changes or [], edited_lines=edited_lines or [], batch=batch,
                       created_at=now())
        self.put(version)
        self.data["versions"].append({k: version[k] for k in ("id", "ordinal", "parent_id", "sha256", "created_at")} | {"made_by": "apply_fixes" if parent_id else "input"})
        if public_check:
            self.confirm(version["id"], public_check)
        return version

    def latest_intent(self, version_id):
        return next((row for row in reversed(self.data["intents"]) if row["version_id"] == version_id), None)

    def check_review(self, version_id):
        intent = self.latest_intent(version_id)
        if intent and intent["open_blocks"]:
            raise mcp_setup.SetupError("intent_blocked")
        reviews = [row for row in self.data["reviews"] if row["version_id"] == version_id]
        pending = [row for row in self.data["pending_runs"] if row["version_id"] == version_id]
        full = {row["version_id"] for row in self.data["reviews"] if row["full_pass"]}
        if any(row["full_pass"] for row in reviews) or len(reviews) + len(pending) >= 3 or pending or len(full) >= 3:
            raise mcp_setup.SetupError("review_limit")

    def check_law(self, version_id):
        counted = [r for r in self.data['law_checks'] if r.get('paid_calls', 1) > 0]
        pending = self.data['pending_runs']
        if (any(r['version_id'] == version_id for r in counted) or
                any(r['version_id'] == version_id for r in pending) or
                len(counted) + sum(r['kind'] == 'law_check' for r in pending) >= 3):
            raise mcp_setup.SetupError('law_check_limit')

    def update_state(self):
        latest = self.data["versions"][-1]["id"]
        lineage, current = [], latest
        while current:
            lineage.append(current)
            current = self.artifact(current, "v")["parent_id"]
        reviews = [r for r in self.data["reviews"] if r["version_id"] == latest]
        open_blocks = 0
        for review in reviews:
            for finding in self.artifact(review["id"], "rev")["findings"]:
                if finding["severity"] != "block":
                    continue
                decisions = [d for d in self.data["decisions"] if d["source_id"] == review["id"] and d["number"] == finding["number"]
                             and (d["version_id"] or d["base_version_id"]) in lineage]
                if not decisions or decisions[-1]["action"] != "reject":
                    open_blocks += 1
        open_b5 = self._open_b5(lineage)
        open_blocks += open_b5
        intent = self.latest_intent(latest)
        can_stop = any(r["full_pass"] for r in reviews) and not open_blocks and not (intent and intent["open_blocks"])
        self.data["remaining"] = dict(full_pass_versions=max(0, 3 - len({r["version_id"] for r in self.data["reviews"] if r["full_pass"]})),
                                      law_checks=max(0, 3 - sum(r.get('paid_calls', 1) > 0 for r in self.data['law_checks'])), versions=10 - len(self.data["versions"]))
        self.data["state"] = dict(latest_version=latest, stop="may_stop" if can_stop else "continue",
                                  reason="no_open_blocks" if can_stop else "review_or_resolution_needed", open_blocks=open_blocks, open_b5=open_b5)

    def _open_b5(self, lineage):
        """A historical acceptance does not close a correction reverted in a descendant."""
        from . import intent_check
        count = 0
        for checked in self.data['law_checks']:
            if checked['version_id'] not in lineage:
                continue
            for finding in self.artifact(checked['id'], 'law')['claims']:
                if finding.get('code') != 'B5' or finding.get('severity') != 'block':
                    continue
                decisions = [d for d in self.data['decisions'] if d['source_id'] == checked['id']
                             and d['number'] == finding['number'] and (d['version_id'] or d['base_version_id']) in lineage]
                if decisions and decisions[-1]['action'] == 'reject' and decisions[-1].get('dept_confirmed'):
                    continue
                correction = None
                for index, version_id in enumerate(lineage[:lineage.index(checked['version_id'])]):
                    version = self.artifact(version_id, 'v')
                    change = next((c for c in reversed(version['changes']) if c['source'] == 'law:' + str(finding['number'])
                                   and c['status'] in {'applied', 'anchor_edited', 'already_applied'}), None)
                    if change:
                        correction = index, version, change['to_lines']
                        break
                if not correction or finding.get('fix', {}).get('op') != 'replace':
                    count += 1
                    continue
                index, previous, tracked = correction
                for version_id in reversed(lineage[:index]):
                    current = self.artifact(version_id, 'v')
                    pairs, _, _ = intent_check.align_groups(previous['lines'], current['lines'])
                    tracked_positions = [i for i, row in enumerate(previous['lines']) if row['n'] in tracked]
                    if len(tracked_positions) != len(tracked) or any(i not in pairs for i in tracked_positions):
                        tracked = []
                        break
                    tracked = [current['lines'][j]['n'] for i in tracked_positions for j in pairs[i]]
                    previous = current
                text = '\n'.join(row['text'] for row in previous['lines'] if row['n'] in tracked)
                fix = finding['fix']
                old, new, actual = intent_check.values(fix['from_quote']), intent_check.values(fix['to']), intent_check.values(text)
                reverted = any(value in actual[key] for key in old for value in set(old[key]) - set(new[key]))
                if not tracked or lines.norm(fix['to']) not in lines.norm(text) or reverted:
                    count += 1
        return count


@contextmanager
def locked(value):
    directory = folder(value)
    if not (directory / "case.json").is_file():
        raise mcp_setup.SetupError("case_not_found")
    fd = os.open(directory / "case.lock", os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(fd, "a+") as handle:
        filelock_util.lock_file(handle)
        try:
            record = Record(directory, _read(directory / "case.json"))
            from . import monthly
            accounting = monthly.case_snapshot(record.data["id"])
            if accounting is not None:
                record.data["cost"], settled_runs = accounting
                record.data["pending_runs"] = [r for r in record.data["pending_runs"] if r["run_id"] not in settled_runs]
            yield record
            record.update_state()
            _write(directory / "case.json", record.data)
        finally:
            filelock_util.unlock_file(handle)


def create(text, public_check):
    parent = config.data_dir() / "cases"
    parent.mkdir(parents=True, exist_ok=True)
    while True:
        case_id = "cs_" + uuid4().hex[:8]
        directory = parent / case_id
        try:
            directory.mkdir(mode=0o700)
            break
        except FileExistsError:
            continue
    data = dict(schema="pp.case/1", id=case_id, created_at=now(), mode="mock" if mcp_setup.mock_mode() else "real",
                text_status=public_check["text_status"], confirmations=[], versions=[], reviews=[], law_checks=[],
                decisions=[], pending_runs=[], intents=[], cost=dict(settled_krw=0, reserved_krw=0))
    record = Record(directory, data)
    version = record.add_version(text, public_check=public_check)
    record.update_state()
    _write(directory / "case.json", data)
    return case_id, version["id"]


def load(value):
    _, name = identity(value)
    with locked(value) as record:
        record.update_state()
        return deepcopy(record.artifact(value) if name else record.data)


def check_mode(record):
    if record.data["mode"] != ("mock" if mcp_setup.mock_mode() else "real"):
        raise mcp_setup.SetupError("mock_case_mismatch")
