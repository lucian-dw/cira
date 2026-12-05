"""Source navigation for the researcher's global evidence archive."""

import json


def source_locations(store, cards):
    """Resolve recorded ownership; card names are never treated as source IDs."""
    with store.connect() as db:
        owners = {row[0]: row[1] for row in db.execute(
            "SELECT study_id,owner_session_id FROM session_studies")}
        cache = {}

        def locate(kind, key):
            if (kind, key) in cache:
                return cache[kind, key]
            studies, sessions = set(), set()
            if kind in {"run", "artifact"}:
                row = db.execute("SELECT study_id FROM jobs WHERE run_id=?", (key.split(":", 1)[0],)).fetchone()
                if row:
                    studies.add(row[0])
            elif kind == "decision":
                row = db.execute("SELECT study_id FROM research_analyses WHERE analysis_id=?", (key,)).fetchone()
                if row:
                    studies.add(row[0])
            elif kind == "evaluation":
                row = db.execute("SELECT j.study_id FROM evaluation_revisions e JOIN jobs j USING(run_id) WHERE e.record_id=?", (key,)).fetchone()
                if row:
                    studies.add(row[0])
            elif kind == "history":
                sid, _, seq = key.rpartition(":")
                if sid and seq.isdigit():
                    rows = db.execute("SELECT session_id FROM agent_messages WHERE session_id=? AND seq=?", (sid, int(seq))).fetchall()
                else:
                    rows = db.execute("SELECT DISTINCT session_id FROM agent_messages WHERE external_id=?", (key,)).fetchall()
                if len(rows) == 1:
                    sessions.add(rows[0][0])
            elif kind == "workflow":
                row = db.execute("SELECT body FROM scientific_records WHERE kind='workflow' AND id=?", (key,)).fetchone()
                if row:
                    flow = json.loads(row[0])
                    studies.update(flow.get("study_ids", []))
                    if flow.get("session_id"):
                        sessions.add(flow["session_id"])
            elif kind == "event":
                row = db.execute("SELECT study_id,session_id FROM lifecycle_events WHERE event_id=?", (key,)).fetchone()
                if row:
                    if row[0]:
                        studies.add(row[0])
                    if row[1]:
                        sessions.add(row[1])
            sessions.update(owners[sid] for sid in studies if sid in owners)
            cache[kind, key] = studies, sessions
            return studies, sessions

        result = []
        for card in cards:
            studies, sessions = set(), set()
            refs = [*card.get("references", []), *card.get("supported_by", [])]
            refs.extend({"kind": "event", "id": key} for key in card.get("source_event_ids", []))
            for ref in refs:
                found_studies, found_sessions = locate(ref["kind"], ref["id"])
                studies.update(found_studies)
                sessions.update(found_sessions)
            result.append({**card, "source_study_ids": sorted(studies), "source_session_ids": sorted(sessions)})
        return result
