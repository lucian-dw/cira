"""Project research agreements backed by verbatim user history."""
from typing import Annotated

from pydantic import Field

from ..knowledge.cards import Knowledge
from ..models import Model
from ..projects import identifier


class HistorySearch(Model):
    query: str = Field(min_length=1, max_length=240)


class ProtocolMemory(Model):
    topic: str = Field(min_length=1, max_length=160)
    quotes: list[Annotated[str, Field(min_length=2, max_length=1000)]] = Field(min_length=1, max_length=12)
    card_id: str | None = None
    expected_version: int | None = Field(default=None, ge=1)


def search_history(sessions, sid, query):
    query = query.strip()
    if not query:
        raise ValueError('Enter a phrase from the conversation')
    with sessions.connect() as db:
        rows = db.execute(
            """SELECT seq, role, text, instr(lower(text), lower(?)) AS pos FROM (
                 SELECT seq, json_extract(message,'$.role') AS role, json_extract(message,'$.text') AS text
                 FROM agent_messages WHERE session_id=?
               ) WHERE role IN ('user','assistant') AND pos>0 ORDER BY seq DESC LIMIT 8""",
            (query, sid),
        ).fetchall()
    return [{'seq': row['seq'], 'role': row['role'],
             'excerpt': row['text'][max(0, row['pos']-81):row['pos']+len(query)+80]} for row in rows]


def protocol_sources(sessions, sid, quotes):
    refs = []
    with sessions.connect() as db:
        for quote in quotes:
            if not quote:
                raise ValueError('Use short verbatim excerpts from user messages')
            matches = db.execute(
                """SELECT seq, json_extract(message,'$.text') AS text FROM agent_messages
                WHERE session_id=? AND json_extract(message,'$.role')='user' AND instr(json_extract(message,'$.text'),?)>0
                ORDER BY seq DESC""", (sid, quote),
            )
            row = next((item for item in matches if quote in item['text'].split('\nSelected attachments (source data):\n', 1)[0]), None)
            if not row:
                raise ValueError('Quote missing from this conversation. Use search_chat_history to copy the user’s wording.')
            ref = {'kind': 'history', 'id': f"{sid}:{row['seq']}"}
            if ref not in refs:
                refs.append(ref)
    return refs


def save_protocol(service, workspace, topic, quotes, card_id=None, expected_version=None):
    project = workspace.projects.project(workspace.project.id)
    if bool(card_id) != (expected_version is not None):
        raise ValueError('To revise a protocol, supply its card_id and current version together')
    quotes = list(dict.fromkeys(quote.strip() for quote in quotes))
    refs = protocol_sources(workspace.projects.sessions, workspace.sid, quotes)
    knowledge = Knowledge(service.store, service.settings)
    content = dict(topic=topic, observation='\n'.join(quotes), references=refs, data_class=project.data_class)
    if card_id:
        old = knowledge.read(card_id)
        if old['conditions'].get('project_id') != project.id or old['applicability'].get('kind') != 'conversation_protocol':
            raise PermissionError('Choose a conversation protocol from this project')
        if old['version'] == expected_version + 1 and all(old[k] == v for k, v in content.items()):
            card = old
        else:
            card = knowledge.revise(card_id, content, 'Updated project protocol', expected_version)
    else:
        record = {
            **content,
            'card_id': identifier('protocol'),
            'action': '项目研究约定',
            'conditions': {'project_id': project.id},
            'interpretation': '用户在对话中规定的研究条件。',
            'hypothesis': '', 'evidence': [],
            'applicability': {'kind': 'conversation_protocol'},
            'confidence_basis': 'User-defined protocol; see original messages.',
        }
        event = f'chat-protocol:{workspace.sid}:{workspace.task_id}:{topic}' if workspace.task_id else None
        card = knowledge.retain(record, source_event=event)
    return {key: card[key] for key in ('card_id', 'version', 'topic', 'observation', 'references', 'status')}
