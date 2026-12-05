"""Optional scientific tools, registered only when their capability is present."""
from pydantic import Field
from ..models import Model


class BookArgs(Model):
    identifier: str
    version: int | None = None
    variables: dict = Field(default_factory=dict)


class ExecuteBookArgs(BookArgs):
    execution_id: str


class CandidateArgs(Model):
    identifier: str


class CandidateCreateArgs(CandidateArgs):
    paths: list[str]


class CandidateReadArgs(CandidateArgs):
    path: str
    offset: int = Field(default=0,ge=0)
    limit: int = Field(default=4000,ge=1,le=16000)


class CandidateEditArgs(CandidateArgs):
    path: str
    text: str


class CandidatePatchArgs(CandidateArgs):
    path: str
    old_text: str
    new_text: str


class CandidateSearchArgs(CandidateArgs):
    query: str = Field(min_length=1)


def register(service,study_id,add,*,read_only):
    from ..knowledge.playbooks import Playbooks
    books=Playbooks(service)
    with service.store.connect() as db:
        has_books=db.execute('SELECT 1 FROM playbooks LIMIT 1').fetchone()
    if has_books:
        add('preview_playbook','Expand a versioned diagnostic procedure and inspect its cost and preconditions.',BookArgs,
            lambda identifier,version,variables:books.dry_run(study_id,identifier,version=version,variables=variables))
        if not read_only:
            async def execute_book(identifier,version,variables,execution_id):
                return await books.execute(study_id,identifier,execution_id,version=version,variables=variables)
            add('execute_playbook','Execute or resume one reviewed procedure through the same experiment admission.',ExecuteBookArgs,execute_book,read=False,experiment=True)
    from ..policy import current_approval
    approval=current_approval(service.store,study_id)
    if not approval or not approval.writable_paths:return
    from ..experiments.candidates import Candidates
    candidates=Candidates(service)
    def own(identifier):
        if candidates.read(identifier,0)['study_id']!=study_id:raise ValueError('Candidate belongs to another study')
    def source(identifier,path,offset,limit):
        own(identifier); text=candidates.source(identifier,path)
        return {'path':path,'text':text[offset:offset+limit],'next_offset':offset+limit,'has_more':offset+limit<len(text)}
    def search(identifier,query):
        own(identifier)
        from pathlib import Path
        root=Path(candidates.read(identifier,0)['worktree']); rows=[]
        for path in (root/'src').rglob('*.py'):
            offset=0
            for line,text in enumerate(path.read_text(encoding='utf-8', errors='replace').splitlines(keepends=True),1):
                if query in text:
                    rows.append({'path':str(path.relative_to(root)),'line':line,'offset':offset,'text':text.rstrip()[:300]})
                    if len(rows)==30:return rows
                offset+=len(text)
        return rows
    add('read_candidate_source','Read a bounded range of the approved candidate source.',CandidateReadArgs,source)
    add('search_candidate_source','Search candidate Python source; returns at most 30 matches.',CandidateSearchArgs,search)
    if read_only:return
    def edit(identifier,path,text):
        own(identifier);return candidates.edit(identifier,path,text)
    def patch(identifier,path,old_text,new_text):
        own(identifier);text=candidates.source(identifier,path)
        if not old_text or text.count(old_text)!=1:raise ValueError('old_text must identify one exact candidate block')
        return candidates.edit(identifier,path,text.replace(old_text,new_text,1))
    def validate(identifier):
        own(identifier);return candidates.validate(identifier)
    def freeze(identifier):
        own(identifier);return candidates.freeze(identifier)
    add('create_candidate','Create an isolated algorithm workspace in explicitly approved writable paths.',CandidateCreateArgs,
        lambda identifier,paths:candidates.create(study_id,identifier,paths),read=False,experiment=True)
    add('edit_candidate_source','Replace one approved algorithm file and invalidate its prior validation.',CandidateEditArgs,edit,read=False,experiment=True)
    add('patch_candidate_source','Replace one exact approved candidate block; invalidates prior validation.',CandidatePatchArgs,patch,read=False,experiment=True)
    add('validate_candidate','Run the trusted bounded numerical reference in the Linux sandbox.',CandidateArgs,validate,read=False,experiment=True)
    add('freeze_candidate','Freeze a validated source revision; later runs bind and execute this snapshot.',CandidateArgs,freeze,read=False,experiment=True)
