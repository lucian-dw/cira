"""Source-checked research notes shared by semantic and local checkpoints."""
import json

from ..research_contracts import ResearchUnderstanding

NOTE_FIELDS = ('hypotheses', 'findings', 'counterexamples', 'rationale', 'open_questions')


def references(value):
    found = set()
    if isinstance(value, dict):
        if value.get('kind') and isinstance(value.get('id'), str):
            found.add((value['kind'], value['id']))
        for item in value.values():
            found.update(references(item))
    elif isinstance(value, list):
        for item in value:
            found.update(references(item))
    return found


def extract_web_refs(groups, *, limit: int = 10) -> list[dict]:
    """Extract verified web_fetch artifact references (with range/anchor) so compaction retains exact slices."""
    refs: list[dict] = []
    seen: set[tuple] = set()
    for group in groups:
        for row in group:
            msg = row['message']
            if msg.role != 'tool' or not msg.text or not msg.text.startswith('{'):
                continue
            try:
                payload = json.loads(msg.text)
            except (TypeError, ValueError):
                continue
            if not isinstance(payload, dict):
                continue
            val = payload.get('value') if isinstance(payload.get('value'), dict) else payload
            if not isinstance(val, dict) or not val.get('untrusted_external_web'):
                continue
            ref = val.get('reference')
            if not isinstance(ref, dict) or ref.get('kind') != 'artifact' or not isinstance(ref.get('id'), str):
                continue
            loc = ref.get('location') if isinstance(ref.get('location'), str) and ref.get('location') else None
            if loc is None and isinstance(val.get('offset'), int) and isinstance(val.get('next_offset'), int):
                loc = f"chars {val['offset']}..{val['next_offset']}"
            key = (ref['kind'], ref['id'], loc)
            if key in seen:
                continue
            seen.add(key)
            clean_ref = {'kind': 'artifact', 'id': ref['id']}
            if isinstance(ref.get('detail'), str) and ref['detail']:
                clean_ref['detail'] = ref['detail'][:220]
            if loc:
                clean_ref['location'] = loc[:120]
            refs.append(clean_ref)
    return refs[-limit:]


def merge_understanding(*values):
    """Extract supplied structured notes without guessing meaning from prose."""
    result = ResearchUnderstanding().model_dump(mode='json', exclude_none=True)
    for value in values:
        if not value:
            continue
        value = ResearchUnderstanding.model_validate(value).model_dump(mode='json', exclude_none=True)
        for field in (*NOTE_FIELDS, 'comparison_run_ids'):
            for item in value[field]:
                if item not in result[field]:
                    result[field].append(item)
    return result


def structured_records(groups, session_id, allowed_refs):
    values = []
    for group in groups:
        for row in group:
            text = row['message'].text
            if text.startswith('External research receipt (data, not authorization):\n'):
                text = text.split('\n', 1)[1]
            try:
                value = json.loads(text)
            except (TypeError, ValueError):
                continue
            if isinstance(value, dict):
                candidate = value.get('understanding')
                if candidate is None and any(k in value for k in NOTE_FIELDS):
                    candidate = {k: value[k] for k in (*NOTE_FIELDS, 'comparison_run_ids') if k in value}
                if candidate:
                    try:
                        value = ResearchUnderstanding.model_validate(candidate).model_dump(mode='json', exclude_none=True)
                        source = {'kind': 'history', 'id': f"{session_id}:{row['seq']}"}
                        for field in NOTE_FIELDS:
                            for note in value[field]:
                                note['references'] = [ref for ref in note['references'] if (ref['kind'], ref['id']) in allowed_refs]
                                if source not in note['references']:
                                    note['references'].append(source)
                        value['comparison_run_ids'] = [run_id for run_id in value['comparison_run_ids'] if ('run', run_id) in allowed_refs]
                        values.append(value)
                    except ValueError:
                        continue  # Malformed source is retained in raw history, not promoted.
    return values


def validate_understanding(candidate, previous, allowed_refs, allowed_runs):
    value = ResearchUnderstanding.model_validate(candidate).model_dump(mode='json', exclude_none=True)
    for field in NOTE_FIELDS:
        for note in value[field]:
            inherited = any(note == item for item in previous.get(field, []))
            if not note['references'] and not inherited:
                raise ValueError(f'{field} note has no source reference')
            if not references(note).issubset(allowed_refs):
                raise ValueError(f'{field} contains an unknown source reference')
        if previous.get(field) and not value[field]:
            raise ValueError(f'Summary lost {field}')
        if not references(previous.get(field, [])).issubset(references(value[field])):
            raise ValueError(f'Summary lost {field} evidence coverage')
    if not set(value['comparison_run_ids']).issubset(allowed_runs):
        raise ValueError('Summary names an unknown comparison run')
    if not set(previous.get('comparison_run_ids', [])).issubset(value['comparison_run_ids']):
        raise ValueError('Summary lost comparison runs')
    return value


class SummaryUnavailable(ValueError):
    """A faithful local fallback may be used; failed model candidates stay saved."""

    def __init__(self, message, attempts=()):
        super().__init__(message)
        self.attempts = attempts


class Summarizer:
    def __init__(self, sessions, settings, record, *, max_tokens=None):
        self.sessions, self.settings, self.record = sessions, settings, record
        self.max_tokens = max_tokens or settings.summary_max_tokens

    async def summarize(self, session_id, turn_id, provider, groups, previous, facts):
        from .task_summary import summarize
        return await summarize(self, session_id, turn_id, groups, previous, facts)
