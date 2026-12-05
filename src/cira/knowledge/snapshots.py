"""O(1) recall identity; a single SQLite generation invalidates changed evidence."""
import json
import time
import uuid
from ..agent.session import encode


def scope(service, query):
    from .cards import study_project
    return {
        'project':query.project_id or query.conditions.get('project_id') or study_project(service.settings.workspace, query.study_id),
        'study':query.study_id, 'memory_revision':service.store.memory_revision(),
        'query':' '.join(query.query.split()), 'conditions':query.conditions,
        'allowed_classes':query.allowed_classes, 'max_tokens':query.max_tokens,
        'limit':query.limit, 'cutoff':query.cutoff,
        'provider':service.settings.memory_provider, 'bank':service.settings.memory_bank,
    }


class RecallSnapshots:
    def __init__(self, service):
        self.service, self.store = service, service.store

    def get(self, query):
        identity = scope(self.service, query)
        with self.store.connect() as db:
            row = db.execute('SELECT result FROM recall_snapshots WHERE study_id=? AND scope=? AND expires>? ORDER BY created DESC LIMIT 1',
                             (query.study_id or '', encode(identity), time.time())).fetchone()
        return (json.loads(row[0]) if row else None), identity

    def save(self, query, identity, result):
        value = {**result, 'snapshot_id':'recall-'+uuid.uuid4().hex[:16],
                 'source_revision':identity['memory_revision'],
                 'source_versions':[{'card_id':c['card_id'], 'version':c['version'],
                    'source_refs':c.get('source_refs', c.get('references', []))} for c in result['cards']]}
        now = time.time()
        with self.store.connect() as db:
            db.execute('INSERT INTO recall_snapshots VALUES(?,?,?,?,?,?)',
                (value['snapshot_id'],query.study_id or '',encode(identity),encode(value),now,now+self.service.settings.memory_recall_ttl))
        return value
