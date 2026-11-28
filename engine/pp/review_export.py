"""Explicit file export: retain the complete public result, never overwrite files."""
import json
import os
from pathlib import Path

from . import service


def save_case(value, path=None):
    from . import case, summary_card, mcp_copy
    from datetime import datetime
    case_id = case.identity(value)[0]
    try:
        with case.locked(case_id) as record:
            record.update_state()
            index = record.data
            artifacts = {row["id"]: record.artifact(row["id"]) for key in ("versions", "reviews", "intents") for row in index[key]}
            data = dict(case=index, artifacts=artifacts, human_check="실제 사람 확인 전")
        directory = Path(path).expanduser() if path else Path.home() / "Documents" / "백번미리묻다"
        if not directory.is_absolute():
            directory = Path.home() / directory
        directory.mkdir(parents=True, exist_ok=True)
        stem = f"{case_id}-v{len(index['versions']) - 1}-{datetime.now():%Y%m%d-%H%M}"
        ordinal = 1
        markdown = [mcp_copy.REVIEW_LEGAL_NOTICE, "실제 사람 확인 전", f"판 {len(index['versions'])}개 · 검토 {len(index['reviews'])}회",
                    "```json", json.dumps(data, ensure_ascii=False, indent=2), "```", mcp_copy.REVIEW_NEXT["saved"]]
        while True:
            name = stem + (f"-{ordinal}" if ordinal > 1 else "")
            targets = [directory / (name + suffix) for suffix in (".json", ".md")]
            created = []
            try:
                for target, content in zip(targets, [json.dumps(data, ensure_ascii=False, indent=2) + "\n", "\n".join(markdown) + "\n"]):
                    fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    created.append(target)
                    with os.fdopen(fd, "w", encoding="utf-8") as stream:
                        stream.write(content)
                        stream.flush()
                        os.fsync(stream.fileno())
                break
            except FileExistsError:
                for target in created:
                    target.unlink()
                ordinal += 1
        return summary_card.review_response(dict(id=case_id, saved=True, paths=[str(t.absolute()) for t in targets], mode=index["mode"]))
    except (OSError, ValueError, TypeError):
        raise service.RequestError("결과 파일을 저장하지 못했습니다.", "save_failed") from None


def save(state: dict, path: str | None = None) -> dict:
    if state.get('status') != 'completed':
        raise service.RequestError('완료된 결과만 저장할 수 있습니다. get_run으로 진행 상태를 확인하세요.')
    try:
        home = Path.home()
        if path is None:
            target = home / 'Documents' / '백번미리묻다' / f"{state['id']}.json"
        else:
            if not isinstance(path, str) or not path.strip():
                raise ValueError('empty path')
            target = Path(path).expanduser()
            if not target.is_absolute():
                target = home / target
        target = target.absolute()
        target.parent.mkdir(parents=True, exist_ok=True)
        # Exclusive creation rejects existing files and symlinks without touching their contents.
        with target.open('x', encoding='utf-8') as stream:
            json.dump(state['result'], stream, ensure_ascii=False, indent=2)
            stream.write('\n')
    except (OSError, ValueError, TypeError):
        raise service.RequestError('결과 파일을 저장하지 못했습니다.', 'save_failed') from None
    return {'id': state['id'], 'saved': True, 'path': str(target.absolute()),
            'format': state['result']['schema'], 'notice': state['result'].get('notice'),
            'message': '고지·출처·영수증·실행 기록을 포함한 전체 결과를 저장했습니다.'}
