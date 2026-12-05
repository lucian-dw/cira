"""Research v1 commands, sharing the same services as tools and the workbench."""
import json
import platform
import shutil
from pathlib import Path


def register(commands):
    from .knowledge.cli import register as register_memory
    register_memory(commands)
    cmd=commands.add_parser('candidate')
    cmd.add_argument('action',choices=['create','read','source','edit','validate','freeze'])
    cmd.add_argument('--id',required=True)
    cmd.add_argument('--study')
    cmd.add_argument('--paths',nargs='+')
    cmd.add_argument('--path')
    cmd.add_argument('--file')
    cmd.add_argument('--revision',type=int)
    cmd=commands.add_parser('benchmark')
    cmd.add_argument('action',choices=['create','submit','report'])
    cmd.add_argument('--id')
    cmd.add_argument('--file')
    cmd=commands.add_parser('bundle')
    cmd.add_argument('action',choices=['export','replay','verify'])
    cmd.add_argument('--path',required=True)
    cmd.add_argument('--studies',nargs='+')
    cmd.add_argument('--workspace')
    cmd.add_argument('--resume', action='store_true', help='Continue a saved bundle replay operation')
    cmd.add_argument('--backend-python', action='append', default=[], metavar='BACKEND=PATH',
                     help='Explicit native interpreter for bundle replay; repeat for each backend')
    cmd = commands.add_parser('diagnostics')
    cmd.add_argument('study_id')
    cmd.add_argument('run_id')
    commands.add_parser('doctor')
    cmd = commands.add_parser('contract')
    cmd.add_argument('study_id')
    cmd.add_argument('--file')
    cmd = commands.add_parser('approval')
    cmd.add_argument('study_id')
    cmd.add_argument('file')
    cmd = commands.add_parser('evidence')
    cmd.add_argument('study_id')
    cmd.add_argument('kind')
    cmd.add_argument('id')
    cmd = commands.add_parser('events')
    cmd.add_argument('study_id')
    cmd.add_argument('--after', type=int, default=0)


def handle(args, service):
    if args.command in {'memory', 'playbook'}:
        from .knowledge.cli import handle as handle_memory
        return handle_memory(args, service)
    if args.command=='candidate':
        from .experiments.candidates import Candidates
        candidate=Candidates(service)
        if args.action=='create':return candidate.create(args.study,args.id,args.paths)
        if args.action=='read':return candidate.read(args.id,args.revision)
        if args.action=='source':return candidate.source(args.id,args.path)
        if args.action=='edit':return candidate.edit(args.id,args.path,Path(args.file).read_text(encoding='utf-8'))
        return getattr(candidate,args.action)(args.id)
    if args.command=='benchmark':
        from .benchmarks import Benchmarks
        bench=Benchmarks(service)
        if args.action=='create':return bench.create(json.loads(Path(args.file).read_text(encoding='utf-8')))
        return getattr(bench,args.action)(args.id)
    if args.command=='bundle':
        from .bundle import export_bundle, prepare_replay, verify_replay
        if args.action=='export':return export_bundle(service,args.studies,args.path)
        if args.action=='replay':
            interpreters = {}
            for value in args.backend_python:
                backend, separator, path = value.partition('=')
                if not separator or not backend or not path or backend in interpreters:
                    raise ValueError('Expected one --backend-python BACKEND=PATH per native backend')
                interpreters[backend] = path
            return prepare_replay(args.path,args.workspace,backend_pythons=interpreters,resume=args.resume)
        return verify_replay(service,args.path)
    if args.command == 'diagnostics':
        from .diagnostics.service import read_panels
        return read_panels(service,args.study_id,args.run_id)
    if args.command == 'doctor':
        from .experiments.resources import Resources
        return {'platform':platform.platform(), 'python':platform.python_version(),
                'execution':service.settings.execution, 'bwrap':shutil.which('bwrap'),
                'workspace':str(service.settings.workspace), 'api_enabled':service.settings.api_enabled,
                'memory_provider':service.settings.memory_provider,
                'resources':Resources(service.store, service.settings).snapshot(),
                'backends':{name:{'root':str(path),'revision':(path/'UPSTREAM_VERSION').read_text(encoding='utf-8').strip() if (path/'UPSTREAM_VERSION').exists() else 'checkout'} for name,path in service.settings.backend_roots.items()}}
    if args.command == 'contract':
        from .provenance import read_contract, save_contract
        if args.file:
            value = json.loads(Path(args.file).read_text(encoding='utf-8'))
            if value['study_id'] != args.study_id:
                raise ValueError('Contract belongs to another study')
            return save_contract(service.store, value).model_dump(mode='json')
        return read_contract(service.store, args.study_id)
    if args.command == 'approval':
        from .policy import approve
        return approve(service.store, args.study_id, json.loads(Path(args.file).read_text(encoding='utf-8')))
    if args.command == 'evidence':
        from .evidence import EvidenceResolver
        return EvidenceResolver(service, args.study_id).resolve({'kind':args.kind, 'id':args.id})
    if args.command == 'events':
        from .events import read_events
        return read_events(service.store, args.study_id, after=args.after)
    raise KeyError(args.command)


COMMANDS = {'doctor', 'contract', 'approval', 'evidence', 'events', 'diagnostics', 'memory', 'playbook', 'benchmark', 'bundle', 'candidate'}
