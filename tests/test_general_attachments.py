"""Focused attachment contracts: originals, lazy reads and native image inputs."""
import asyncio
import base64
import io

import pytest
from PIL import Image

from cira.agent.attachments import AttachmentStore
from cira.agent.messages import Message, ModelReply
from cira.agent.provider import FakeProvider, wire_message
from cira.agent.provider_native import anthropic_messages, responses_input
from cira.agent.provider_gemini import interactions_input


def upload(store, name, content):
    async def chunks():
        yield content[:7]
        yield content[7:]
    return asyncio.run(store.upload(name, chunks()))


def test_original_bytes_and_lazy_unicode_ranges(tmp_path):
    store = AttachmentStore(tmp_path, 'one')
    raw = '列,值\r\n实验,🙂\r\n'.encode('utf-16')
    saved = upload(store, '../measurements.csv', raw)
    assert saved['name'] == 'measurements.csv'
    assert saved['extraction_status'] == 'pending' and saved['preview'] == ''
    assert store.original(saved['attachment_id'])[0].read_bytes() == raw
    text = raw.decode('utf-16')
    first = store.read(saved['attachment_id'], 0, 5)
    assert first['text'] + store.read(saved['attachment_id'], first['next_offset'])['text'] == text
    assert AttachmentStore(tmp_path, 'one').read(saved['attachment_id'])['text'] == text
    with pytest.raises(ValueError, match='published'):
        AttachmentStore(tmp_path, 'two').original(saved['attachment_id'])


def test_docx_xlsx_and_pdf_extraction(tmp_path):
    import zipfile
    from openpyxl import Workbook
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    store = AttachmentStore(tmp_path, 'one')
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr(
            'word/document.xml',
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
            '<w:p><w:r><w:t>Before table</w:t></w:r></w:p>'
            '<w:tbl><w:tr><w:tc><w:p><w:r><w:t>Cell</w:t></w:r></w:p></w:tc><w:tc><w:p/></w:tc></w:tr></w:tbl>'
            '<w:p><w:r><w:t>After table</w:t></w:r></w:p>'
            '</w:body></w:document>',
        )
    doc = upload(store, 'notes.docx', buffer.getvalue())
    assert doc['extraction_status'] == 'pending'
    extracted = store.read(doc['attachment_id'])['text']
    assert extracted.index('Before table') < extracted.index('Cell') < extracted.index('After table')
    book = Workbook()
    book.active.title = 'Experiment'
    book.active.append(['Name', 'Value'])
    book.active.append(['first', '=1+2'])
    buffer = io.BytesIO()
    book.save(buffer)
    sheet = upload(store, 'results.xlsx', buffer.getvalue())
    extracted = store.read(sheet['attachment_id'])['text']
    assert '[Sheet: Experiment' in extracted and '=1+2' in extracted and 'not recalculated' in extracted
    writer = PdfWriter()
    page = writer.add_blank_page(200, 200)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'), NameObject('/Subtype'): NameObject('/Type1'), NameObject('/BaseFont'): NameObject('/Helvetica')})
    page[NameObject('/Resources')] = DictionaryObject({NameObject('/Font'): DictionaryObject({NameObject('/F1'): font})})
    contents = DecodedStreamObject()
    contents.set_data(b'BT /F1 12 Tf 10 100 Td (PDF source text) Tj ET')
    page[NameObject('/Contents')] = contents
    buffer = io.BytesIO()
    writer.write(buffer)
    pdf = upload(store, 'source.pdf', buffer.getvalue())
    assert '[Page 1]' in store.read(pdf['attachment_id'])['text']
    assert 'PDF source text' in store.read(pdf['attachment_id'])['text']


def test_unsupported_and_scanned_files_do_not_pretend_to_be_text(tmp_path):
    from pypdf import PdfWriter
    store = AttachmentStore(tmp_path, 'one')
    item = upload(store, 'archive.zip', b'PK\x00\xff')
    assert item['extraction_status'] == 'unsupported' and item['read_tool'] is None
    with pytest.raises(ValueError, match='no text extractor'):
        store.read(item['attachment_id'])
    writer = PdfWriter()
    writer.add_blank_page(200, 200)
    buffer = io.BytesIO()
    writer.write(buffer)
    item = upload(store, 'scanned.pdf', buffer.getvalue())
    read = store.read(item['attachment_id'])
    assert read['text'] == '' and 'OCR' in read['warning']
    item = upload(store, 'broken.pdf', b'not a PDF')
    with pytest.raises(ValueError, match='Cannot extract pdf'):
        store.read(item['attachment_id'])
    assert store.original(item['attachment_id'])[0].read_bytes() == b'not a PDF'


def test_images_use_native_blocks_and_require_capability(tmp_path):
    store = AttachmentStore(tmp_path, 'one')
    buffer = io.BytesIO()
    Image.new('RGB', (7, 9), (200, 10, 20)).save(buffer, format='PNG')
    item = upload(store, 'example.png', buffer.getvalue())
    assert item['preview'] == '' and item['read_tool'] is None
    for vision in (False, None):
        with pytest.raises(ValueError, match='图片'):
            store.images([item['attachment_id']], {'vision': vision})
    images = store.images([item['attachment_id']], {'vision': True})
    message = Message('user', 'Inspect this image', images=images)
    encoded = base64.b64encode(buffer.getvalue()).decode()
    assert encoded not in message.text
    assert wire_message(message)['content'][1]['image_url']['url'].endswith(encoded)
    assert responses_input([message])[0]['content'][1]['type'] == 'input_image'
    assert anthropic_messages([message])[1][0]['content'][1]['source']['data'] == encoded
    assert interactions_input([message])[1][0]['content'][1]['data'] == encoded
    invalid = upload(store, 'invalid.png', b'not an image')
    with pytest.raises(ValueError, match="Invalid image"):
        store.images([invalid['attachment_id']], {'vision': True})


def test_local_preview_validates_content_and_session_without_enabling_model(tmp_path):
    store = AttachmentStore(tmp_path, 'one')
    data = io.BytesIO()
    Image.new('RGB', (8, 9)).save(data, format='PNG')
    saved = upload(store, 'renamed.jpg', data.getvalue())
    path, mime = store.image_preview(saved['attachment_id'])
    assert path.read_bytes() == data.getvalue() and mime == 'image/png'
    with pytest.raises(ValueError, match='图片'):
        store.images([saved['attachment_id']], {'vision': None})
    with pytest.raises(ValueError, match='published'):
        AttachmentStore(tmp_path, 'two').image_preview(saved['attachment_id'])
    text = upload(store, 'unsafe.svg', b'<svg onload="alert(1)"></svg>')
    with pytest.raises(ValueError, match='static image'):
        store.image_preview(text['attachment_id'])
    broken = upload(store, 'broken.png', b'not image bytes')
    with pytest.raises(ValueError, match='Invalid image'):
        store.image_preview(broken['attachment_id'])


def test_raw_api_and_original_download(tmp_path):
    from starlette.testclient import TestClient
    from cira.config import Settings
    from cira.desktop import create_app
    from cira.projects import Projects
    from urllib.parse import quote
    settings = Settings(workspace=tmp_path / 'state', data_root=tmp_path / 'data', knowledge_root=tmp_path / 'knowledge', project_roots=[tmp_path])
    projects = Projects(settings)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project['id'])['id']
    raw = b'\x93NUMPY\xff\x00exact original'
    with TestClient(create_app(settings), base_url="http://localhost") as client:
        result = client.post(f'/api/sessions/{sid}/attachments', content=raw, headers={
            'X-Research-Client': 'desktop', 'Content-Type': 'application/octet-stream', 'X-Attachment-Name': quote('研究.npy')})
        assert result.status_code == 201, result.text
        saved = result.json()
        assert saved['kind'] == 'array' and saved['name'] == '研究.npy'
        assert client.get(f'/api/sessions/{sid}/attachments').json() == [saved]
        response = client.get(f'/api/sessions/{sid}/attachments/{saved["attachment_id"]}/original')
        assert response.content == raw and response.headers['content-disposition'].startswith('attachment;')
        picture = io.BytesIO()
        Image.new('RGB', (5, 6)).save(picture, format='PNG')
        image = client.post(f'/api/sessions/{sid}/attachments', content=picture.getvalue(), headers={
            'X-Research-Client': 'desktop', 'Content-Type': 'application/octet-stream', 'X-Attachment-Name': 'plot.png'}).json()
        preview = client.get(f'/api/sessions/{sid}/attachments/{image["attachment_id"]}/preview')
        assert preview.status_code == 200 and preview.content == picture.getvalue()
        assert preview.headers['content-type'] == 'image/png' and 'content-disposition' not in preview.headers
        assert preview.headers['x-content-type-options'] == 'nosniff'
        assert client.get(f'/api/sessions/{sid}/attachments/{saved["attachment_id"]}/preview').status_code == 400
        denied = client.post(f'/api/sessions/{sid}/attachments', content=raw, headers={'Content-Type': 'application/octet-stream'})
        assert denied.status_code == 403


def test_uploaded_mat_survives_restart_and_drives_a_scientific_draft(tmp_path, monkeypatch):
    import h5py
    import numpy as np
    from cira.config import Settings
    from cira.projects import Projects
    from cira.experiments.service import ExperimentService
    from cira.session_runtime import SessionRuntime
    from cira.agent.attachments import pending_attachments
    from cira.agent.messages import ToolCall
    from cira.data_assets import DataAssets
    from cira.scientific_store import Records

    settings = Settings(workspace=tmp_path / 'state', data_root=tmp_path / 'data', knowledge_root=tmp_path / 'knowledge')
    projects = Projects(settings)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project['id'])['id']
    projects.update_session(sid, {'title': 'MAT upload'})
    source = tmp_path / 'map.mat'
    with h5py.File(source, 'w') as f:
        f['sos'] = np.full((8, 12), 1500.)
    store = AttachmentStore(settings.workspace, sid)
    saved = upload(store, source.name, source.read_bytes())
    attachment_id = saved['attachment_id']
    # Existing binary-only records must become usable without reupload or migration.
    with projects.sessions.connect() as db:
        db.execute("UPDATE agent_attachments SET kind='binary',extraction_status='unsupported' WHERE attachment_id=?", (attachment_id,))
    assert pending_attachments(settings, sid)[0]['kind'] == 'array'
    assert store.read(attachment_id)['datasets'][0]['shape'] == [8, 12]
    assert len(store.read(attachment_id, dataset='sos', limit=3)['values']) == 3
    asset_id = 'dataset-' + attachment_id.removeprefix('attachment-') + '-property_map'
    calls = [
        ToolCall('inspect', 'read_attachment', {'attachment_id': attachment_id}),
        ToolCall('bind', 'register_attachment_dataset', {'attachment_id': attachment_id, 'kind': 'property_map'}),
        ToolCall('draft', 'propose_scientific_workflow', {'spec': {
            'dataset': {'kind': 'property_map', 'asset_id': asset_id, 'dataset_name': 'sos', 'source_spacing_m': [.001, .001]},
        }}),
    ]
    provider = FakeProvider(replies=[ModelReply(Message('assistant', tool_calls=[call])) for call in calls])
    monkeypatch.setattr('cira.host.create_provider', lambda _: provider)
    async def run():
        runtime = SessionRuntime(ExperimentService(settings))
        runtime.submit(sid, 'Use the uploaded MAT for a USCT draft.', attachment_ids=[attachment_id])
        await runtime.running[sid]
        await runtime.close()
    asyncio.run(run())
    records = Records(settings)
    assert records.list('draft')[0]['dataset']['asset_id'] == asset_id
    asset = records.get('dataset', asset_id)
    assert asset['visibility'] == project['data_class']
    assert asset['source_path'] == str(store.original(attachment_id)[0])
    assert store.original(attachment_id)[0].read_bytes() == source.read_bytes()
    assert DataAssets(settings).from_attachment(sid, attachment_id, 'property_map') == asset
    assert pending_attachments(settings, sid) == []
    other = projects.create_session(project['id'])['id']
    with pytest.raises(ValueError, match='published'):
        DataAssets(settings).from_attachment(other, attachment_id, 'property_map')


@pytest.mark.parametrize('instruction', ['Inspect uploaded files', ''])
def test_runtime_delivers_image_and_documents_remain_on_demand(tmp_path, monkeypatch, instruction):
    from cira.config import Settings
    from cira.experiments.service import ExperimentService
    from cira.projects import Projects
    from cira.session_runtime import SessionRuntime
    settings = Settings(workspace=tmp_path / 'state', data_root=tmp_path / 'data', knowledge_root=tmp_path / 'knowledge', model_context_tokens=131072)
    service, projects = ExperimentService(settings), Projects(settings)
    project = projects.open(str(tmp_path), trusted=True)
    sid = projects.create_session(project['id'])['id']
    projects.update_session(sid, {'title': 'Attachment test'})
    store = AttachmentStore(settings.workspace, sid)
    buffer = io.BytesIO()
    Image.new('RGB', (5, 5)).save(buffer, format='PNG')
    image = upload(store, 'plot.png', buffer.getvalue())
    text = upload(store, 'notes.txt', b'text not automatically inserted')
    provider = FakeProvider(replies=[ModelReply(Message('assistant', 'Image received.'))])
    monkeypatch.setattr('cira.host.create_provider', lambda _: provider)
    async def run():
        runtime = SessionRuntime(service)
        runtime.submit(sid, instruction, attachment_ids=[image['attachment_id'], text['attachment_id']])
        await runtime.running[sid]
        await runtime.close()
    asyncio.run(run())
    messages = provider.requests[0][0]
    user = next(message for message in messages if message.images)
    assert user.images[0]['reference']['id'] == image['attachment_id']
    assert user.text.strip()
    assert 'text not automatically inserted' not in user.text
    import json
    attached = json.loads(user.text.split('\nSelected attachments (source data):\n', 1)[1])
    assert attached[1]['source_path'] == text['source_path']
    assert attached[1]['path_scope'] == 'harness_host'
    assert store.describe([text['attachment_id']])[0]['extraction_status'] == 'pending'
    assert projects.sessions.snapshot(sid)['turns'][0]['finish_reason'] == 'completed'
    # The current image instruction must survive compaction, without copying
    # base64 into a textual summary; switching to text-only must not drop it.
    from cira.agent.context import ContextBuilder
    session, rows = projects.sessions.view(sid)
    source = next(row for row in rows if row['message'].images)
    summary = {'current_instruction': {'seq': source['seq'], 'text': source['message'].text}}
    assert projects.sessions.compact(sid, session['revision'], source['seq'], summary)
    retained = ContextBuilder(projects.sessions, settings).build(sid, service, None, [])
    assert any(message.images for message in retained)
    text_only = settings.model_copy(update={'model': 'deepseek-v4-pro'})
    with pytest.raises(ValueError, match='confirmed image support'):
        ContextBuilder(projects.sessions, text_only).build(sid, service, None, [])


def test_migrated_study_attachment_keeps_session_ownership(tmp_path):
    from pathlib import Path
    from cira.config import Settings, write_json
    from cira.experiments.service import ExperimentService
    from cira.models import StudySpec
    from cira.projects import Projects
    from cira.agent.attachments import read_session_attachment

    config = tmp_path / "config.json"
    write_json(config, {"workspace": "workspace", "data_root": "data", "knowledge_root": "knowledge"})
    settings = Settings.load(config)
    service = ExperimentService(settings)
    spec = StudySpec.model_validate_json((Path(__file__).parents[1] / "examples/fake-study.json").read_text())
    service.store.create_study(spec)
    old = AttachmentStore(settings.workspace, spec.study_id).save("prior.txt", "historical evidence")
    projects = Projects(settings)
    sid = "research-" + spec.study_id
    current = AttachmentStore(settings.workspace, sid).save("now.txt", "current evidence")
    assert read_session_attachment(settings, sid, old["attachment_id"])["text"] == "historical evidence"
    assert read_session_attachment(settings, sid, current["attachment_id"])["text"] == "current evidence"
    other = projects.create_session("legacy")["id"]
    with pytest.raises(ValueError, match="conversation"):
        read_session_attachment(settings, other, old["attachment_id"])



def test_npz_uses_array_limits_and_bounded_complex_preview(tmp_path, monkeypatch):
    import numpy as np
    from cira.agent import attachments
    monkeypatch.setattr(attachments, 'MAX_UPLOAD_BYTES', 8)
    monkeypatch.setattr(attachments, 'MAX_ARRAY_BYTES', 4096)
    raw = io.BytesIO()
    np.savez_compressed(raw, kspace=np.arange(12).reshape(3, 4).astype(complex) + 1j,
                        sampling_mask=np.ones((3, 4)))
    store = AttachmentStore(tmp_path, 'arrays')
    item = upload(store, 'scan.NPZ', raw.getvalue())
    assert item['kind'] == 'array' and item['read_tool'] == 'read_attachment'
    assert store.original(item['attachment_id'])[0].read_bytes() == raw.getvalue()
    metadata = store.read(item['attachment_id'])
    assert metadata['format'] == 'npz' and len(metadata['datasets']) == 2
    assert 'values' not in metadata
    from cira.agent.workspace_io import operate
    path = store.original(item['attachment_id'])[0]
    assert operate(store.folder, 'read', {'path': path.name})['format'] == 'npz'
    preview = store.read(item['attachment_id'], dataset='kspace', offset=2, limit=2)
    assert preview['values'] == ['(2+1j)', '(3+1j)']
    with pytest.raises(ValueError, match='exceeds'):
        upload(store, 'ordinary.bin', raw.getvalue())
    monkeypatch.setattr(attachments, 'MAX_ARRAY_BYTES', 8)
    with pytest.raises(ValueError, match='exceeds'):
        upload(store, 'too-large.npz', raw.getvalue())
    assert not list(store.folder.glob('*.upload'))


def test_npz_preview_rejects_objects_and_archive_redirection(tmp_path):
    import numpy as np
    import zipfile
    store = AttachmentStore(tmp_path, 'arrays')
    raw = io.BytesIO()
    np.savez(raw, unsafe=np.array([{'not': 'numeric'}], dtype=object))
    item = upload(store, 'object.npz', raw.getvalue())
    with pytest.raises(ValueError, match='object/pickle'):
        store.read(item['attachment_id'], dataset='unsafe')
    member = io.BytesIO()
    np.save(member, np.ones(3))
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, 'w') as archive:
        archive.writestr('../outside.npy', member.getvalue())
    item = upload(store, 'redirect.npz', raw.getvalue())
    with pytest.raises(ValueError, match='internal NPY'):
        store.read(item['attachment_id'])
    assert not (tmp_path.parent / 'outside.npy').exists()
    raw = io.BytesIO()
    with zipfile.ZipFile(raw, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('large.npy', member.getvalue())
    item = upload(store, 'expansion.npz', raw.getvalue())
    original = zipfile.ZipFile.infolist
    def huge_members(archive):
        members = original(archive)
        members[0].file_size = 513 * 1024**2
        return members
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(zipfile.ZipFile, 'infolist', huge_members)
        with pytest.raises(ValueError, match='expanded data'):
            store.read(item['attachment_id'])
