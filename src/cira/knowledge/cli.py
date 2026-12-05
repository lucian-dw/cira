"""Operator entry points; all writes use the same knowledge services as tools."""
import asyncio
import json
from pathlib import Path


def register(commands):
    for name, actions in (
        ('memory', ['recall','read','retain','revise','review','reflect','health','outbox','drain','replay']),
        ('playbook', ['save','read','review','dry-run','execute'])):
        parser=commands.add_parser(name)
        parser.add_argument('action',choices=actions)
        parser.add_argument('--study')
        parser.add_argument('--id')
        parser.add_argument('--file')
        parser.add_argument('--query',default='')
        parser.add_argument('--actor',default='')
        parser.add_argument('--reason',default='')
        parser.add_argument('--version',type=int)
        parser.add_argument('--execution-id')


def handle(args,service):
    from .cards import Knowledge, conditions_for_study
    from .providers import MemoryQuery, provider_for, recall
    from .outbox import Outbox
    from .playbooks import Playbooks
    value=json.loads(Path(args.file).read_text(encoding='utf-8')) if args.file else {}
    if args.command=='playbook':
        books=Playbooks(service)
        if args.action=='save':return books.save(value)
        if args.action=='read':return books.read(args.id,args.version).model_dump(mode='json')
        if args.action=='review':return books.review(args.id,args.actor,version=args.version,reason=args.reason)
        if args.action=='dry-run':return books.dry_run(args.study,args.id,version=args.version,variables=value)
        if not args.execution_id:raise ValueError('An execution ID is required for resumable execution')
        return asyncio.run(books.execute(args.study,args.id,args.execution_id,version=args.version,variables=value))
    knowledge=Knowledge(service.store,service.settings)
    if args.action=='read':return knowledge.read(args.id,args.version)
    if args.action=='retain':return knowledge.retain(value)
    if args.action=='review':return knowledge.review(args.id,args.actor,args.reason)
    if args.action=='revise':return knowledge.revise(args.id,value,args.reason,args.version)
    if args.action=='health':return asyncio.run(provider_for(service).health())
    if args.action=='outbox':return Outbox(service).snapshot()
    if args.action=='replay':return Outbox(service).replay(args.id)
    if args.action=='drain':
        async def drain():
            box=Outbox(service); results=[]
            for _ in range(100):
                result=await box.once()
                if result is None:break
                results.append(result)
            return results
        return asyncio.run(drain())
    query=MemoryQuery(query=args.query,study_id=args.study,
        conditions=conditions_for_study(service.store.spec(args.study),service.settings))
    if args.action=='recall':return asyncio.run(recall(service,query))
    return asyncio.run(provider_for(service,args.study).reflect(query))
