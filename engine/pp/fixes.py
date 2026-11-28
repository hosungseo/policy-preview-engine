"""P1 replace/move application, including replay from the original human input."""
from copy import deepcopy
from uuid import uuid4

from . import case, intent_check, lines, mcp_setup, service


def public_check(value):
    keys = {"text_status", "no_unannounced_decision", "no_personal_data", "i_confirm_public"}
    if (not isinstance(value, dict) or value.keys() - keys or value.get("text_status") not in {"published", "fictional"}
            or value.get("no_unannounced_decision") is not True or value.get("no_personal_data") is not True
            or type(value.get("i_confirm_public", False)) is not bool):
        raise mcp_setup.SetupError("public_check_required")
    return {**value, "i_confirm_public": value.get("i_confirm_public", False)}


def add_intent(record, version, releases=None):
    original = record.artifact(record.data["versions"][0]["id"], "v")
    result = intent_check.compare(original["text"], version["text"])
    # Resolve the current edit's source; fuller ancestry and release carry are P4.
    for item in result["items"]:
        target = item["target"]["line"]
        for change in reversed(version["changes"]):
            if target in change["to_lines"] and change["status"] in {"applied", "anchor_edited"}:
                item["source"] = change["source"]
                break
    previous = record.latest_intent(version["id"])
    old = record.artifact(previous["id"], "int") if previous else None
    if old:
        by_id = {i["item_id"]: i for i in old["items"]}
        for item in result["items"]:
            item["release"] = by_id.get(item["item_id"], {}).get("release")
    by_id = {i["item_id"]: i for i in result["items"]}
    pending = []
    for release in releases or []:
        if not isinstance(release, dict) or release.keys() - {"item_id", "kind", "reason"}:
            raise mcp_setup.SetupError("release_rejected")
        item = by_id.get(release.get("item_id"))
        reason = release.get("reason")
        if (not item or release.get("kind") not in item["allowed_release"] or not isinstance(reason, str)
                or not 5 <= len(reason.strip()) <= 300 or service.public_rules.PERSON.search(reason)
                or service.public_rules.ELECTION.search(reason)):
            raise mcp_setup.SetupError("release_rejected")
        entry = dict(release, reason=reason.strip(), at=case.now(), version_id=version["id"])
        item["release"] = entry
        pending.append(entry)
    result.update(id=f"{record.data['id']}.int{len(record.data['intents']) + 1}", case_id=record.data["id"],
                  base_version=original["id"], target_version=version["id"], mode=record.data["mode"],
                  open_blocks=sum(not i["release"] for i in result["items"]),
                  released_blocks=sum(bool(i["release"]) for i in result["items"]))
    record.put(result)
    record.data["intents"].append(dict(id=result["id"], version_id=version["id"], open_blocks=result["open_blocks"], released_blocks=result["released_blocks"]))
    if pending:
        import json
        import os
        fd = os.open(record.directory / "releases.jsonl", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as stream:
            for entry in pending:
                stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
    return result


def check_intent(from_id, release=None):
    case.identity(from_id, "v")
    with case.locked(from_id) as record:
        case.check_mode(record)
        return add_intent(record, record.artifact(from_id, "v"), release)


def apply_fixes(review_id, accept=None, reject=None, edited_text=None, redo_from=None, public_check_value=None):
    ids = [review_id] if isinstance(review_id, str) else review_id
    if not isinstance(ids, list) or not ids:
        raise mcp_setup.SetupError("wrong_id_kind")
    for value in ids:
        case.identity(value, "rev")
    if redo_from is not None and edited_text is not None:
        raise mcp_setup.SetupError("input_rejected")
    if public_check_value is not None and edited_text is None:
        raise mcp_setup.SetupError("input_rejected")
    accept, reject = ([] if accept is None else accept), (reject or [])
    if (accept != "ready_all" and (not isinstance(accept, list) or any(type(n) not in {str, int} for n in accept))) or not isinstance(reject, list):
        raise mcp_setup.SetupError("input_rejected")
    with case.locked(ids[0]) as record:
        case.check_mode(record)
        reviews = [record.artifact(value, "rev") for value in ids]
        version_id = reviews[0]["version_id"]
        if any(review["version_id"] != version_id for review in reviews):
            raise mcp_setup.SetupError("input_rejected")
        base = record.artifact(version_id, "v")
        confirmation = None
        if redo_from:
            previous = record.artifact(redo_from, "v")
            batch = previous.get("batch") or {}
            if batch.get("base_version_id") != version_id or batch.get("sources") != ids:
                raise mcp_setup.SetupError("input_rejected")
            edited_text = batch["edited_input"]
            if edited_text is not None:
                confirmation = record.confirmations(redo_from)
        elif edited_text is not None:
            confirmation = public_check(public_check_value)
        if edited_text is not None:
            service.validate(edited_text, i_confirm_public=confirmation["i_confirm_public"])
        findings = {f["number"]: (review["id"], f) for review in reviews for f in review["findings"]}
        if accept == "ready_all":
            rejected_numbers = {d["number"] for d in record.data["decisions"] if d["source_id"] in ids and d["action"] == "reject"}
            selected = [n for n, (_, f) in findings.items() if f["fix_status"] == "ready" and not f.get("candidates") and n not in rejected_numbers]
        else:
            selected = accept
        if any(n not in findings for n in selected):
            raise mcp_setup.SetupError("decision_rejected")
        for rejection in reject:
            if (not isinstance(rejection, dict) or rejection.keys() - {"number", "reason", "dept_confirmed"}
                    or rejection.get("number") not in findings or not isinstance(rejection.get("reason"), str)
                    or not 5 <= len(rejection["reason"].strip()) <= 300
                    or service.public_rules.PERSON.search(rejection["reason"]) or service.public_rules.ELECTION.search(rejection["reason"])):
                raise mcp_setup.SetupError("decision_rejected")
        if set(selected) & {r["number"] for r in reject}:
            raise mcp_setup.SetupError("input_rejected")
        if not selected and edited_text is None and not reject:
            raise mcp_setup.SetupError("input_rejected")
        if (selected or edited_text is not None) and len(record.data["versions"]) >= 10:
            raise mcp_setup.SetupError("version_limit")
        rows = deepcopy(lines.split(edited_text) if edited_text is not None else base["lines"])
        pairs, _ = intent_check.align(base["lines"], rows)
        anchors = {base["lines"][i]["n"]: rows[j] for i, j in pairs.items()}
        touched, changes = set(), []
        selected = sorted(set(selected), key=lambda n: (findings[n][1]["spans"][0]["start"], n))
        for number in selected:
            finding = findings[number][1]
            fix, status = finding["fix"], finding["fix_status"]
            affected, to_rows = [], []
            if status != "ready":
                status = "skipped_" + (status if status in {"policy_change", "invalid", "none"} else "invalid")
            elif fix["op"] == "replace":
                affected = [fix["line"]]
                row = anchors.get(fix["line"])
                if touched.intersection(affected):
                    status = "conflict"
                elif row is None:
                    status = "stale"
                elif row["text"].count(fix["from_quote"]) == 1:
                    status = "applied" if lines.norm(row["text"]) == lines.norm(next(r["text"] for r in base["lines"] if r["n"] == fix["line"])) else "anchor_edited"
                    row["text"] = row["text"].replace(fix["from_quote"], fix["to"], 1)
                    to_rows = [row]
                else:
                    status = "already_applied" if fix["to"] in row["text"] else "stale"
            elif fix["op"] == "move":
                affected = [r["n"] for r in base["lines"] if fix["from"] <= r["n"] <= fix["to"]]
                moving = [anchors.get(n) for n in affected]
                after = anchors.get(fix["after"])
                positions = [next((i for i, row in enumerate(rows) if row is r), -1) for r in moving]
                if touched.intersection(affected):
                    status = "conflict"
                elif not moving or any(r is None for r in moving) or after is None or positions != list(range(positions[0], positions[0] + len(moving))):
                    status = "stale"
                else:
                    after_index = next(i for i, r in enumerate(rows) if r is after)
                    status = "already_applied" if positions[0] == after_index + 1 else "applied"
                    if status == "applied":
                        rows = [r for r in rows if not any(r is m for m in moving)]
                        index = next(i for i, r in enumerate(rows) if r is after) + 1
                        rows[index:index] = moving
                        to_rows = moving
            else:
                status = "skipped_invalid"  # insert/split are deliberately P4.
            if status in {"applied", "anchor_edited"}:
                touched.update(affected)
            changes.append(dict(source=f"fix:{number}", op=fix["op"], status=status,
                                from_lines=affected, to_lines=[], _rows=to_rows))
        for change in changes:
            changed_rows = change.pop("_rows")
            change["to_lines"] = [f"L{i + 1:03d}" for i, row in enumerate(rows) if any(row is r for r in changed_rows)]
        version = None
        if selected or edited_text is not None:
            edited_rows = []
            if edited_text is not None:
                human_rows = lines.split(edited_text)
                for i, j in pairs.items():
                    if base["lines"][i]["text"] != human_rows[j]["text"]:
                        edited_rows.append(dict(base_line=base["lines"][i]["n"], new_line=human_rows[j]["n"], kind="changed"))
            batch = dict(base_version_id=version_id, edited_input=edited_text,
                         edited_input_sha256=case.digest(edited_text) if edited_text is not None else None,
                         accepted=selected, rejected=reject, sources=ids)
            version = record.add_version(lines.render(rows), parent_id=version_id, batch=batch,
                                         changes=changes, edited_lines=edited_rows, public_check=confirmation)
        for action, entries in (("accept", [dict(number=n, reason="") for n in selected]), ("reject", reject)):
            for entry in entries:
                record.data["decisions"].append(dict(decision_id="dc_" + uuid4().hex[:8], source_id=findings[entry["number"]][0],
                    number=entry["number"], action=action, reason=entry["reason"].strip(), dept_confirmed=entry.get("dept_confirmed", False),
                    at=case.now(), version_id=version["id"] if version else None, base_version_id=version_id))
        if version:
            version["intent"] = add_intent(record, version)
            return version
        record.update_state()
        return deepcopy(record.data)
