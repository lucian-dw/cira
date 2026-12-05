"""One independent semantic checkpoint; complete source groups stay retrievable."""

import asyncio
from .messages import Message
from .prompt_registry import load
from .roles import call_role
from .session import encode
from .summarizer import (
    references, extract_web_refs, SummaryUnavailable, validate_understanding, merge_understanding, structured_records,
)
from ..project_models import TaskCheckpoint


async def summarize(summarizer, sid, tid, groups, previous, facts):
    settings = summarizer.settings
    current = TaskCheckpoint.model_validate(
        previous.get('task_checkpoint') or facts.get('task_checkpoint') or {}
    ).model_dump(mode='json')
    live = facts.get('task_checkpoint', {})
    current['goal'] = live.get('goal') or facts.get('study', {}).get('objective') or current['goal']
    current['research_understanding'] = merge_understanding(
        previous.get('understanding'), current['research_understanding'], facts.get('understanding'),
        *structured_records(groups, sid, references([previous, facts])),
    )
    web_refs = extract_web_refs(groups)
    existing_ref_keys = {
        (r.get('kind'), r.get('id'), r.get('location'))
        for r in current['important_refs']
        if isinstance(r, dict)
    }
    for ref in web_refs:
        key = (ref['kind'], ref['id'], ref.get('location'))
        if key not in existing_ref_keys:
            current['important_refs'].append(ref)
            existing_ref_keys.add(key)
    records = [
        {'reference': {'kind':'history', 'id':f"{sid}:{r['seq']}"},
         'group_id':r['group_id'], **r['message'].as_dict(include_image_data=False)}
        for group in groups for r in group
    ]
    allowed = references([current, facts, records, web_refs])
    output = summarizer.max_tokens
    from .provider_capabilities import profile
    window = settings.summary_context_tokens or profile(settings).get('context_limit') or settings.model_context_tokens
    audit = {'kind':'semantic_summary_attempt', 'session_id':sid, 'turn_id':tid,
             'source_records':records, 'status':'pending'}
    attempts = []
    try:
        def capture(text):
            audit['raw_candidate'] = text

        text, receipt = await call_role(
            settings, summarizer.sessions, sid, tid, 'summary',
            [Message('system', load('checkpoint')),
             Message('user', encode({'checkpoint':current, 'source_records':records,
                                    'target_output_tokens':output}))],
            schema=TaskCheckpoint.model_json_schema(), max_tokens=output,
            input_limit=window, on_text=capture,
        )
        audit.update(receipt, raw_candidate=text)
        candidate = TaskCheckpoint.model_validate_json(text).model_dump(mode='json')
        if not references(candidate).issubset(allowed):
            raise ValueError('Checkpoint contains an unknown source reference')
        if not candidate['important_refs']:
            raise ValueError('Checkpoint must retain source references')
        # The checkpoint owns its existing provenance across model rewrites.
        candidate['important_refs'] = current['important_refs'] + [
            ref for ref in candidate['important_refs'] if ref not in current['important_refs']
        ]
        candidate['research_understanding'] = validate_understanding(
            candidate['research_understanding'], current['research_understanding'],
            allowed, {i for k, i in allowed if k == 'run'},
        )
        for key in ('pending_approvals', 'pending_jobs'):
            candidate[key] = live.get(key, [])
        audit.update(status='validated', candidate=candidate)
        if facts.get('task_checkpoint'):
            summarizer.task_checkpoint = candidate
        return candidate['research_understanding'], attempts
    except asyncio.CancelledError:
        audit.update(status='cancelled', error='Summary interrupted; original transcript retained')
        raise
    except (ValueError, RuntimeError, TimeoutError) as exc:
        audit.update(status='rejected', error=str(exc))
        raise SummaryUnavailable(str(exc), attempts) from exc
    finally:
        attempts.append(summarizer.record(audit))
