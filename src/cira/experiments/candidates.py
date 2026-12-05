"""Small writable algorithm workspaces; only frozen, tested revisions execute."""
import ast
import difflib
import json
from pathlib import Path
import re
import shutil
import time
from ..config import write_json
from ..provenance import file_identity
from ..library_installer import export_source, verify_source_snapshot


class Candidates:
    def __init__(self,service):self.service,self.store=service,service.store

    def read(self,identifier,revision=None):
        with self.store.connect() as db:
            row=db.execute('SELECT body FROM candidate_revisions WHERE candidate_id=? '+('AND revision=? ' if revision is not None else '')+'ORDER BY revision DESC LIMIT 1',
                           (identifier,revision) if revision is not None else (identifier,)).fetchone()
        if row is None:raise KeyError(identifier)
        return json.loads(row[0])

    def _save(self,value):
        with self.store.connect() as db:
            db.execute('INSERT INTO candidate_revisions VALUES(?,?,?,?,?) ON CONFLICT(candidate_id,revision) DO UPDATE SET status=excluded.status,body=excluded.body',
                (value['candidate_id'],value['revision'],value['study_id'],value['status'],json.dumps(value)))
        return value

    def create(self,study_id,identifier,paths):
        from ..policy import current_approval
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,45}',identifier):raise ValueError('Invalid candidate ID')
        study=self.store.spec(study_id); approval=current_approval(self.store,study_id)
        if not approval or approval.contract_revision!=study.contract_revision:raise ValueError('Candidate work requires current study approval')
        if not paths or any(p not in approval.writable_paths for p in paths):raise ValueError('Candidate paths exceed the approved writable paths')
        if any(not p.startswith(('src/usctbench/solvers/','src/usctbench/operators/')) or not p.endswith('.py') or '..' in Path(p).parts for p in paths):
            raise ValueError('Candidate workspace supports explicit USCT solver/operator Python files')
        root=self.service.settings.backend_roots[study.backend]
        work=self.store.workspace/'candidates'/identifier/'worktree'
        root, _, base_manifest = export_source(root, work.parent/'sources', study.backend)
        shutil.copytree(root,work,ignore=shutil.ignore_patterns('__pycache__','*.pyc'))
        return self._save({'candidate_id':identifier,'revision':0,'study_id':study_id,'backend':study.backend,'status':'workspace',
            'worktree':str(work),'base_root':str(root),'base_manifest':base_manifest,'writable_paths':paths,'validation':None})

    def edit(self,identifier,path,text):
        candidate=self.read(identifier,0)
        self._writable(candidate)
        if path not in candidate['writable_paths']:raise ValueError('Path is outside candidate edit scope')
        ast.parse(text,filename=path)
        target=Path(candidate['worktree'])/path
        target.write_text(text,encoding='utf-8')
        candidate['validation']=None
        self._save(candidate)
        return {'path':path,'bytes':target.stat().st_size,'validation':'invalidated by edit'}

    def source(self,identifier,path):
        candidate=self.read(identifier,0)
        target=(Path(candidate['worktree'])/path).resolve()
        if not target.is_relative_to(Path(candidate['worktree'])/'src'):raise ValueError('Read is outside candidate source')
        return target.read_text(encoding='utf-8')

    def _snapshot(self, candidate):
        work = Path(candidate['worktree'])
        if not candidate.get('base_manifest'):
            # Historical workspaces copied only src. Preserve those edits, add
            # the baseline's other runtime files, and require fresh validation.
            base = Path(candidate['base_root'])
            if (base/'source-manifest.json').is_file():
                manifest = verify_source_snapshot(base)
            else:
                base, _, manifest = export_source(base, work.parent/'sources', candidate['backend'])
            for record in manifest['files']:
                relative = Path(record['path'])
                target = work/relative
                if relative.parts[0] != 'src' and not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(base/relative, target)
            candidate.update(base_root=str(base), base_manifest=manifest, validation=None)
            self._save(candidate)
        return export_source(work, work.parent/'sources', candidate['backend'])

    def changes(self, candidate, snapshot=None):
        root, _, manifest = snapshot or self._snapshot(candidate)
        base = Path(candidate['base_root'])
        base_manifest = candidate.get('base_manifest') or verify_source_snapshot(base)
        before = {item['path']: item for item in base_manifest['files']}
        after = {item['path']: item for item in manifest['files']}
        changed = []
        for relative in sorted(before.keys() | after.keys()):
            if before.get(relative) == after.get(relative):
                continue
            if relative not in candidate['writable_paths'] or relative not in after:
                raise ValueError('Unapproved source change: ' + relative)
            record = after[relative]
            changed.append({'path': relative,
                'identity': {'path': str(root/relative), 'bytes': record['bytes'], 'content_id': record['sha256']},
                'diff': ''.join(difflib.unified_diff(
                    (base/relative).read_text(encoding='utf-8').splitlines(True) if relative in before else [],
                    (root/relative).read_text(encoding='utf-8').splitlines(True),
                    fromfile='a/'+relative, tofile='b/'+relative))})
        return changed

    def validate(self,identifier):
        from .sandbox import command
        from .worker import append_compat_pythonpath, child_environment
        from ..backends.command import run_command
        candidate=self.read(identifier,0)
        self._writable(candidate)
        snapshot = self._snapshot(candidate)
        work, source_revision, source_manifest = snapshot
        changes=self.changes(candidate, snapshot)
        if not changes:raise ValueError('Candidate has no algorithm change')
        output=Path(candidate['worktree']).parent/'validation'; public=output/'public'; public.mkdir(parents=True,exist_ok=True)
        probe=public/'probe.py'
        shutil.copy2(Path(__file__).parents[1]/'resources/candidate_quadratic_probe.py',probe)
        import sys
        argv=command(self.service.settings,[sys.executable,str(probe)],output_dir=output/'logs',public_dir=public,config=probe,backend_root=work,device='cpu')
        env={**child_environment(),'PYTHONPATH':append_compat_pythonpath(str(work/'src')),'HOME':'/tmp','OPENBLAS_NUM_THREADS':'1','OMP_NUM_THREADS':'1','MKL_NUM_THREADS':'1'}
        result=run_command(argv,cwd=work,env=env,timeout_s=30,log_dir=output/'logs',max_memory_mb=2048)
        report=json.loads(result.stdout.strip().splitlines()[-1])
        study=self.store.spec(candidate['study_id'])
        configured=self.service.settings.cases.get(study.case_id)
        physics=None
        changed_modules=[item['path'] for item in changes]
        if configured and study.backend=='usct' and (study.algorithm_id or study.algorithm).startswith('straight_'):
            from ..backends.staging import stage_case
            source=stage_case({**configured,'source':str(self.service.settings.input_path(configured['source']))},public,self.service.settings.data_root)
            pilot=public/'physics_probe.py'
            shutil.copy2(Path(__file__).parents[1]/'resources/candidate_physics_probe.py',pilot)
            argv=command(self.service.settings,[sys.executable,str(pilot),str(source)],output_dir=output/'logs',public_dir=public,config=pilot,backend_root=work,device='cpu')
            result=run_command(argv,cwd=work,env=env,timeout_s=30,log_dir=output/'logs',max_memory_mb=2048)
            physics=json.loads(result.stdout.strip().splitlines()[-1])
        elif any('/operators/' in name for name in changed_modules):
            raise ValueError('Operator changes require a configured physical pilot case')
        candidate['validation']={'at':time.time(),'report':report,'files':{c['path']:c['identity']['content_id'] for c in changes},
            'changed_modules':changed_modules,'profile':'candidate-validation-v3','physics':physics,
            'source_revision':source_revision,'source_manifest':{'sha256':source_manifest['sha256']},
            'scope':'bounded optimizer plus candidate physical pilot' if physics else 'bounded optimizer; physical operator not changed'}
        self._save(candidate);write_json(output/'receipt.json',candidate['validation'])
        return candidate['validation']

    def freeze(self, identifier):
        candidate = self.read(identifier, 0)
        self._writable(candidate)
        snapshot = self._snapshot(candidate)
        root, source_revision, source_manifest = snapshot
        validation = candidate['validation']
        if not validation or validation.get('source_revision') != source_revision:
            raise ValueError('Run candidate validation after the last edit before freezing')
        changes = self.changes(candidate, snapshot)
        revision = self.read(identifier)['revision'] + 1
        target = Path(candidate['worktree']).parent/f'revision-{revision}'
        shutil.copytree(root, target, ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        (target/'candidate.patch').write_text('\n'.join(c['diff'] for c in changes), encoding='utf-8')
        frozen = {**candidate, 'revision': revision, 'status': 'frozen',
                  'frozen_root': str(target), 'changes': changes, 'frozen_at': time.time(),
                  'source_revision': source_revision, 'source_manifest': {'sha256': source_manifest['sha256']}}
        write_json(target/'candidate-manifest.json', frozen)
        self._save(frozen)
        return {'candidate_revision': f'{identifier}:{revision}', **frozen}

    def _writable(self,candidate):
        from ..policy import current_approval
        approval=current_approval(self.store,candidate['study_id'])
        if not approval or not set(candidate['writable_paths']).issubset(approval.writable_paths):
            raise PermissionError('Candidate paths are no longer approved for edits or execution')

    def resolve(self,reference,study_id=None,*,verify=True):
        identifier,revision=reference.rsplit(':',1)
        candidate=self.read(identifier,int(revision))
        if candidate['status']!='frozen':raise ValueError('Only frozen candidate revisions execute')
        if study_id and candidate['study_id']!=study_id:
            # An approved benchmark explicitly names a frozen candidate from its source study.
            study=self.store.spec(study_id)
            from ..policy import current_approval
            approval = current_approval(self.store, study_id)
            approved_replay = (study.research_intent=='reproduce' and approval
                               and reference in approval.candidate_revisions)
            if study.research_intent!='benchmark' and not approved_replay:
                raise ValueError('Candidate belongs to another study')
        root=Path(candidate['frozen_root'])
        if verify:
            if candidate.get('source_manifest'):
                verify_source_snapshot(root, candidate['source_manifest']['sha256'])
            else:
                for change in candidate['changes']:
                    if file_identity(root/change['path'])['content_id']!=change['identity']['content_id']:
                        raise ValueError('Frozen candidate was modified after validation')
        return root,candidate
