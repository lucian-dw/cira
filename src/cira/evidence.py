"""One bounded resolver for decision, context, memory and report evidence."""
import json
from pathlib import Path

from .research_contracts import EvidenceRef


class EvidenceResolver:
    def __init__(self, service, study_id=None, *, project_id=None, session_id=None, allowed_classes=None):
        self.service, self.store, self.study_id = service, service.store, study_id
        from .knowledge.cards import study_project
        self.project_id = project_id or study_project(service.settings.workspace, study_id)
        self.session_id = session_id
        self.allowed_classes = set(('synthetic_public', 'approved_external', 'local_sensitive') if allowed_classes is None else allowed_classes)

    def resolve(self, reference, *, offset=0, limit=4000):
        ref = EvidenceRef.model_validate(reference)
        result = {'reference': ref.model_dump(mode='json'), 'status': 'resolved', 'data_class': 'synthetic_public'}
        try:
            value, version, visibility = self._load(ref, offset, min(limit, 16000))
            result.update(version=version, data_class=visibility)
            if visibility not in self.allowed_classes:
                return {**result, 'status': 'restricted', 'reason': 'source visibility excludes this audience'}
            if ref.version is not None and str(ref.version) != str(version):
                return {**result, 'status': 'stale', 'reason': 'requested source revision differs'}
            if ref.manifest_id and value.get('manifest_id') != ref.manifest_id:
                return {**result, 'status': 'stale', 'reason': 'manifest identity differs'}
            result['value'] = value
        except PermissionError as exc:
            result.update(status='restricted', reason=str(exc))
        except (KeyError, FileNotFoundError) as exc:
            result.update(status='missing', reason=str(exc))
        except (ValueError, OSError) as exc:
            result.update(status='unresolved', reason=str(exc))
        return result

    def require(self, references):
        resolved = [self.resolve(ref) for ref in references]
        failures = [item for item in resolved if item['status'] != 'resolved']
        if failures:
            raise ValueError('Evidence unavailable: ' + '; '.join(f"{r['reference']['id']}: {r['status']} ({r.get('reason')})" for r in failures))
        return resolved

    def _run(self, run_id):
        job = self.store.job(run_id)
        spec = json.loads(job['spec'])
        from .knowledge.cards import study_project
        project_run = self.study_id is None and study_project(self.store.workspace, job['study_id']) == self.project_id
        if job['study_id'] != self.study_id and not project_run:
            # A parent study can inspect its explicitly approved benchmark arms.
            # Arbitrary neighboring studies still have no implicit access.
            suite_id = (spec.get('request_identity') or {}).get('suite_id')
            with self.store.connect() as db:
                row = db.execute('SELECT body FROM benchmark_suites WHERE suite_id=?',(suite_id,)).fetchone()
            if row is None or json.loads(row[0])['template_study_id'] != self.study_id:
                raise PermissionError('Evidence belongs to another study')
        visibility = 'private_test' if spec['evaluation']['partition'] == 'private_test' else spec.get('inputs', {}).get('data_class', 'synthetic_public')
        return job, spec, visibility

    def _load(self, ref, offset, limit):
        if ref.kind in {'workflow','dataset','acquisition','observation'}:
            from .scientific_store import Records
            value=Records(self.service.settings).get(ref.kind,ref.id)
            if value is None:raise KeyError(ref.id)
            if value.get('project_id') != self.project_id:raise PermissionError('Scientific record is not published to this project')
            text=json.dumps(value,ensure_ascii=False,allow_nan=False)
            return {'text':text[offset:offset+limit],'total_chars':len(text),'next_offset':min(len(text),offset+limit),'has_more':offset+limit<len(text)},value['revision'],value.get('visibility','local_sensitive')
        if ref.kind == 'playbook':
            from .knowledge.playbooks import Playbooks
            book = Playbooks(self.service).read(ref.id)
            if book.scope.get('project_id', self.project_id) != self.project_id:
                raise PermissionError('Playbook belongs to another project')
            self.require(book.evidence_refs)
            return book.model_dump(mode='json'), book.version, 'approved_external'
        if ref.kind == 'evaluation':
            with self.store.connect() as db:
                row = db.execute('SELECT * FROM evaluation_revisions WHERE record_id=?', (ref.id,)).fetchone()
            if row is None:
                raise KeyError(ref.id)
            _, _, visibility = self._run(row['run_id'])
            return json.loads(row['body']), row['revision'], visibility
        if ref.kind == 'run':
            job, spec, visibility = self._run(ref.id)
            from .provenance import run_record
            return {**run_record(job), 'spec': spec, 'result': json.loads(job['result'] or '{}')}, 1, visibility
        if ref.kind == 'artifact':
            if ':' not in ref.id:
                with self.store.connect() as db:
                    record = db.execute('SELECT study_id FROM artifact_records WHERE artifact_id=?', (ref.id,)).fetchone()
                if record:
                    from .knowledge.cards import study_project
                    if record['study_id'] != self.study_id and (self.study_id is not None or study_project(self.store.workspace,record['study_id']) != self.project_id):
                        raise PermissionError('Artifact belongs to another study/project')
                    from .artifact_store import ArtifactStore
                    value = ArtifactStore(self.store).read(ref.id,record['study_id'],offset=offset,limit=limit,allowed_classes=self.allowed_classes)
                    return value,1,value['data_class']
                if ref.id.startswith('artifact-'):
                    from .agent.context import Artifacts, WEB_SNAPSHOT_MEDIA_TYPE
                    from .agent.session import SessionStore
                    from .projects import resolve_session
                    sessions=SessionStore(self.store.workspace)
                    with sessions.connect() as db:
                        row=db.execute('SELECT * FROM agent_artifacts WHERE artifact_id=?',(ref.id,)).fetchone()
                    if row is None:
                        raise KeyError(ref.id)
                    if self.study_id:
                        owner_sid = resolve_session(self.service.settings, self.study_id)
                        if row['session_id'] != owner_sid or row['study_id'] not in {self.study_id, owner_sid}:
                            raise PermissionError('Context artifact is not published to this study/session')
                    else:
                        from .projects import Projects
                        if Projects(self.service.settings).session(row['session_id'])['project_id'] != self.project_id:
                            raise PermissionError('Context artifact belongs to another project')
                    visibility = 'synthetic_public' if row['media_type'] == WEB_SNAPSHOT_MEDIA_TYPE else self._conversation_visibility()
                    return Artifacts(sessions,row['session_id'],row['study_id']).read(ref.id,offset,limit,allowed_classes=self.allowed_classes),1,visibility
                from .artifact_store import ArtifactStore
                value = ArtifactStore(self.store).read(ref.id, self.study_id, offset=offset, limit=limit, allowed_classes=self.allowed_classes)
                return value, 1, value['data_class']
            run_id, name = ref.id.split(':', 1)
            _, spec, visibility = self._run(run_id)
            if visibility not in self.allowed_classes:
                raise PermissionError('Restricted run artifact')
            return {**self.service.read_artifact(spec['study_id'], run_id, name, offset=offset, limit=limit), 'manifest_id':spec.get('manifest_id')}, 1, visibility
        if ref.kind == 'memory':
            from .knowledge.cards import Knowledge,study_project
            knowledge=Knowledge(self.store,self.service.settings)
            card = knowledge.read(ref.id)
            if not knowledge.allowed_in_project(card,self.project_id):
                raise PermissionError('Memory belongs to another project')
            if card['status'] in {'invalidated', 'superseded', 'conflicted'}:
                raise ValueError('Memory is inactive or conflicted')
            return card, card['version'], card.get('data_class', 'synthetic_public')
        if ref.kind == 'source':
            from .knowledge.sources import SourceLibrary
            from .knowledge.cards import Knowledge,study_project
            library=SourceLibrary(self.store,self.service.settings);entry=library._registry().get(ref.id)
            if entry is None:raise KeyError(ref.id)
            knowledge=Knowledge(self.store,self.service.settings);project=self.project_id
            cards=[knowledge.read(c['card_id']) for c in entry['cards']]
            allowed=[c for c in cards if c['status'] in {'candidate','reviewed'} and knowledge.allowed_in_project(c,project) and c['data_class'] in self.allowed_classes]
            if not allowed:raise PermissionError('Source is not published to this project/audience')
            value = library.read(ref.id, offset=offset, limit=limit)
            return value, value.get('version'), allowed[0]['data_class']
        if ref.kind == 'attachment':
            from .agent.attachments import AttachmentStore
            return AttachmentStore(self.service.settings.workspace, self.study_id).read(ref.id, offset=offset, limit=limit), 1, 'local_sensitive'
        if ref.kind == 'history':
            from .agent.messages import Message
            from .agent.session import SessionStore
            from .projects import resolve_session
            sid = self.session_id or (resolve_session(self.service.settings,self.study_id) if self.study_id else '')
            if self.study_id is None and ':' in ref.id:
                from .projects import Projects
                sid = ref.id.rsplit(':', 1)[0]
                if Projects(self.service.settings).session(sid)['project_id'] != self.project_id:
                    raise PermissionError('History belongs to another project')
            sequence = ref.id[len(sid)+1:] if ref.id.startswith(sid+':') else ref.id
            with SessionStore(self.store.workspace).connect() as db:
                row = db.execute('SELECT * FROM agent_messages WHERE session_id=? AND (CAST(seq AS TEXT)=? OR external_id=?)', (sid, sequence, sequence)).fetchone()
            if row is None:
                raise KeyError(ref.id)
            value = dict(row)
            value['message'] = json.dumps(Message.from_dict(json.loads(row['message'])).as_dict(include_image_data=False), ensure_ascii=False)
            return value, 1, self._conversation_visibility()
        if ref.kind == 'decision':
            value = next((d for d in self.store.state(self.study_id).decisions if d.get('decision_id') == ref.id), None)
            if value is None:
                raise KeyError(ref.id)
            return value, 1, self._conversation_visibility()
        raise ValueError('Unsupported evidence kind')

    def _conversation_visibility(self):
        from .knowledge.cards import study_project
        from .projects import Projects
        project=self.project_id
        return 'local_sensitive' if project=='legacy' else Projects(self.service.settings).project(project).data_class
