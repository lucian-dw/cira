"""Session-scoped original files, lazy text reads and native image inputs."""
import base64
import io
import mimetypes
from ..database import database
import uuid
import zipfile
from pathlib import Path

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_ARRAY_BYTES = 512 * 1024 * 1024
ARRAY_SUFFIXES = {'.npy', '.npz', '.mat', '.h5', '.hdf5'}
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_EXTRACTED_CHARACTERS = 2_000_000
TEXT_SUFFIXES = {'.txt', '.md', '.json', '.csv', '.tsv', '.yaml', '.yml', '.py',
                 '.js', '.ts', '.tsx', '.jsx', '.html', '.css', '.xml', '.svg',
                 '.toml', '.ini', '.log', '.rst', '.tex', '.sh', '.r', '.jl', '.m',
                 '.c', '.cpp', '.h', '.hpp', '.rs', '.go', '.java', '.sql', '.ipynb'}
IMAGE_TYPES = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
               '.webp': 'image/webp', '.gif': 'image/gif'}
DOCUMENT_TYPES = {'.pdf': 'pdf', '.docx': 'docx', '.xlsx': 'xlsx'}


def _kind(name):
    suffix = Path(name).suffix.lower()
    return ('array' if suffix in ARRAY_SUFFIXES else 'image' if suffix in IMAGE_TYPES else DOCUMENT_TYPES.get(suffix)
            or ('text' if suffix in TEXT_SUFFIXES else 'binary'))


def _decode_text(raw):
    encoding = ('utf-32' if raw.startswith((b'\xff\xfe\x00\x00', b'\x00\x00\xfe\xff'))
                else 'utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig')
    text = raw.decode(encoding)
    if '\x00' in text:
        raise ValueError('File contains binary data, not text')
    return text


def _document_parts(path, kind):
    if kind == 'text':
        yield _decode_text(path.read_bytes())
    elif kind == 'pdf':
        from pypdf import PdfReader
        reader = PdfReader(path)
        if reader.is_encrypted:
            raise ValueError('Encrypted PDF is not supported; provide an unlocked copy')
        for number, page in enumerate(reader.pages, 1):
            text = page.extract_text() or ''
            if text.strip():
                yield f'\n[Page {number}]\n{text}\n'
    elif kind in {'docx', 'xlsx'}:
        with zipfile.ZipFile(path) as archive:
            if sum(item.file_size for item in archive.infolist()) > 100 * 1024 * 1024:
                raise ValueError('Expanded Office document exceeds 100 MiB')
            if kind == 'docx':
                import xml.etree.ElementTree as ET
                w = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
                def paragraph_text(node):
                    chunks = []
                    for elem in node.iter():
                        if elem.tag == f'{w}t' and elem.text:
                            chunks.append(elem.text)
                        elif elem.tag == f'{w}tab':
                            chunks.append('\t')
                        elif elem.tag in {f'{w}br', f'{w}cr'}:
                            chunks.append('\n')
                    return ''.join(chunks)
                body = ET.fromstring(archive.read('word/document.xml')).find(f'{w}body')
                if body is not None:
                    for block in body:
                        if block.tag == f'{w}tbl':
                            for row in block.findall(f'{w}tr'):
                                cells = [
                                    '\n'.join(paragraph_text(p) for p in cell.findall(f'{w}p'))
                                    for cell in row.findall(f'{w}tc')
                                ]
                                yield '\t'.join(cells) + '\n'
                        elif block.tag == f'{w}p':
                            yield paragraph_text(block) + '\n'
                return
        if kind == 'xlsx':
            from openpyxl import load_workbook
            book = load_workbook(path, read_only=True, data_only=False, keep_links=False)
            try:
                for sheet in book:
                    yield f'\n[Sheet: {sheet.title}; formulas shown, not recalculated]\n'
                    for number, row in enumerate(sheet.iter_rows(values_only=True), 1):
                        yield f'{number}\t' + '\t'.join('' if cell is None else str(cell) for cell in row) + '\n'
            finally:
                book.close()


class AttachmentStore:
    def __init__(self, workspace, study_id):
        self.workspace, self.study_id = Path(workspace), study_id
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.folder = self.workspace / 'attachments'
        self.folder.mkdir(exist_ok=True)
        self.path = self.workspace / 'research.sqlite3'
        from ..database import initialize
        initialize(self.path)

    def _new(self, name):
        if not isinstance(name, str) or not name.strip():
            raise ValueError('A nonempty attachment name is required')
        name = name.replace('\\', '/').rsplit('/', 1)[-1][:500]
        if not name or any(ord(char) < 32 for char in name):
            raise ValueError('Invalid attachment name')
        attachment_id = 'attachment-' + uuid.uuid4().hex
        return attachment_id, name, self.folder / (attachment_id + Path(name).suffix.lower()[:20])

    def _register(self, attachment_id, name, path, text=None):
        kind = _kind(name)
        mime = IMAGE_TYPES.get(Path(name).suffix.lower()) or mimetypes.guess_type(name)[0] or 'application/octet-stream'
        status = 'ready' if text is not None else kind if kind in {'image', 'array'} else 'unsupported' if kind == 'binary' else 'pending'
        warning = 'Original retained; this file type has no text extractor. Scientific arrays belong in data import.' if kind == 'binary' else ''
        with database(self.path) as db:
            db.execute('''INSERT INTO agent_attachments
                (attachment_id,study_id,name,path,bytes,characters,preview,kind,mime_type,extraction_status,warning)
                VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                (attachment_id, self.study_id, name, str(path), path.stat().st_size,
                 len(text) if text is not None else -1, (text or '')[:700], kind, mime, status, warning))
        return self.describe([attachment_id])[0]

    def save(self, name, content):
        """Keep the legacy text API without rewriting existing attachment records."""
        if not isinstance(content, str):
            raise ValueError('Text content is required')
        raw = content.encode('utf-8')
        if len(raw) > MAX_UPLOAD_BYTES:
            raise ValueError('Attachment exceeds 20 MiB')
        attachment_id, name, path = self._new(name)
        path.write_bytes(raw)
        return self._register(attachment_id, name, path, content)

    async def upload(self, name, chunks):
        from starlette.concurrency import run_in_threadpool
        attachment_id, name, path = self._new(name)
        temporary = path.with_suffix(path.suffix + '.upload')
        size = 0
        limit = MAX_ARRAY_BYTES if _kind(name) == 'array' else MAX_UPLOAD_BYTES
        try:
            with temporary.open('xb') as handle:
                async for chunk in chunks:
                    size += len(chunk)
                    if size > limit:
                        raise ValueError(f'Attachment exceeds {limit // 1024**2} MiB')
                    await run_in_threadpool(handle.write, chunk)
            temporary.replace(path)
            try:
                return self._register(attachment_id, name, path)
            except Exception:
                path.unlink(missing_ok=True)
                raise
        finally:
            temporary.unlink(missing_ok=True)

    def _row(self, attachment_id):
        with database(self.path) as db:
            row = db.execute('SELECT * FROM agent_attachments WHERE attachment_id=? AND study_id=?',
                             (attachment_id, self.study_id)).fetchone()
        if row is None:
            raise ValueError('Attachment is not published to this study')
        return dict(row)

    def _safe_path(self, value):
        path = Path(value).resolve()
        if not path.is_relative_to(self.folder.resolve()):
            raise ValueError('Attachment path escapes its published storage')
        return path

    def original(self, attachment_id):
        row = self._row(attachment_id)
        return self._safe_path(row['path']), row['name'], row['mime_type']

    def describe(self, ids):
        result = []
        for attachment_id in dict.fromkeys(ids):
            row = self._row(attachment_id)
            # Previously uploaded numerical files retain their original bytes and IDs.
            if _kind(row['name']) == 'array':
                row.update(kind='array', extraction_status='array', warning='')
            value = {k: row[k] for k in ('attachment_id', 'study_id', 'name', 'bytes', 'preview', 'kind', 'mime_type', 'extraction_status', 'warning')}
            value.update(characters=None if row['characters'] < 0 else row['characters'],
                         source_path=str(self._safe_path(row['path'])),
                         path_scope='harness_host',
                         access_hint='source_path is the original file on the Harness host, not necessarily the project executor. '
                         'For same-host run_command, keep cwd inside the project and use this absolute input path. '
                         'For SSH execution, call transfer_attachment first and use its returned executor path. '
                         'If needed, extract into project data/attachments/<attachment-id>/; preserve the original archive.',
                         read_tool='read_attachment' if row['kind'] not in {'image', 'binary'} else None,
                         offset_unit='elements' if row['kind'] == 'array' else 'characters', truncated=row['characters'] > len(row['preview']),
                         extraction_truncated=bool(row['extraction_truncated']))
            if row['kind'] == 'array':
                value['dataset_tool'] = 'register_attachment_dataset'
            result.append(value)
        return result

    def _extract(self, row):
        if row['extraction_status'] != 'pending':
            return row
        target = self.folder / (row['attachment_id'] + '.extracted.txt')
        warning = ''
        try:
            parts, count, truncated = [], 0, False
            for part in _document_parts(self._safe_path(row['path']), row['kind']):
                remaining = MAX_EXTRACTED_CHARACTERS - count
                parts.append(part[:remaining])
                count += min(len(part), remaining)
                if len(part) > remaining:
                    truncated = True
                    break
            text = ''.join(parts)
            if not text.strip():
                warning = 'No extractable text. Scanned PDFs and embedded images need OCR, which is not included.'
            elif truncated:
                warning = 'Text extraction stopped at 2,000,000 characters; original file is unchanged.'
            temporary = target.with_suffix('.' + uuid.uuid4().hex + '.tmp')
            temporary.write_text(text, encoding='utf-8', newline='')
            temporary.replace(target)
            updates = ('ready', str(target), len(text), text[:700], warning, int(truncated))
        except Exception as exc:
            updates = ('error', '', -1, '', f'Cannot extract {row["kind"]}: {exc}', 0)
        with database(self.path) as db:
            db.execute('''UPDATE agent_attachments SET extraction_status=?,extracted_path=?,
                characters=?,preview=?,warning=?,extraction_truncated=? WHERE attachment_id=?''',
                (*updates, row['attachment_id']))
        return self._row(row['attachment_id'])

    def read(self, attachment_id, offset=0, limit=4000, dataset=None):
        if not isinstance(offset, int) or not isinstance(limit, int) or offset < 0 or not 1 <= limit <= 16000:
            raise ValueError('offset >= 0 and 1 <= limit <= 16000 required')
        row = self._row(attachment_id)
        if _kind(row['name']) == 'array':
            from .workspace_io import array_preview
            return {'attachment_id': attachment_id, 'name': row['name'],
                    **array_preview(self._safe_path(row['path']), {'offset': offset, 'limit': limit, 'dataset': dataset})}
        row = self._extract(row)
        if row['extraction_status'] != 'ready':
            raise ValueError(row['warning'] or 'Images are sent as image inputs, not text; select a vision-capable model')
        with self._safe_path(row['extracted_path'] or row['path']).open(encoding='utf-8', newline='') as handle:
            handle.read(offset)
            text = handle.read(limit)
        return {'attachment_id': attachment_id, 'name': row['name'], 'offset': offset,
                'next_offset': offset + len(text), 'offset_unit': 'characters', 'text': text,
                'has_more': offset + len(text) < row['characters'], 'characters': row['characters'],
                'bytes': row['bytes'], 'warning': row['warning'], 'extraction_truncated': bool(row['extraction_truncated'])}

    def images(self, ids, capabilities, *, token_budget=2048):
        rows = [self._row(item) for item in dict.fromkeys(ids)]
        rows = [row for row in rows if row['kind'] == 'image']
        if not rows:
            return []
        if capabilities.get('vision') is not True:
            raise ValueError('当前模型的图片输入能力未确认或不受支持。请切换到支持图片的模型，或移除图片附件。')
        if len(rows) > 4:
            raise ValueError('每条消息最多发送 4 张图片')
        images = []
        for row in rows:
            raw, mime, width, height = self._image_data(row)
            images.append({'type': 'image', 'data_url': f'data:{mime};base64,' + base64.b64encode(raw).decode(),
                           'reference': {'kind': 'attachment', 'id': row['attachment_id']},
                           'name': row['name'], 'mime_type': mime, 'width': width, 'height': height,
                           'bytes': len(raw), 'token_budget': token_budget})
        return images

    def _image_data(self, row):
        from PIL import Image
        if row['kind'] != 'image':
            raise ValueError('Only static image attachments can be previewed')
        if row['bytes'] > MAX_IMAGE_BYTES:
            raise ValueError(f'{row["name"]}: 图片输入上限为 5 MiB；原文件已保留')
        raw = self._safe_path(row['path']).read_bytes()
        try:
            with Image.open(io.BytesIO(raw)) as picture:
                mime = Image.MIME.get(picture.format)
                if mime not in IMAGE_TYPES.values() or picture.width * picture.height > 16_000_000:
                    raise ValueError('Use PNG, JPEG, WebP or GIF up to 16 megapixels')
                if getattr(picture, 'n_frames', 1) != 1:
                    raise ValueError('Animated images are not supported; provide a still image')
                width, height = picture.size
                picture.verify()
        except OSError as exc:
            raise ValueError(f'Invalid image {row["name"]}: {exc}') from exc
        return raw, mime, width, height

    def image_preview(self, attachment_id):
        """Validate local preview bytes without enabling external model access."""
        row = self._row(attachment_id)
        _, mime, _, _ = self._image_data(row)
        return self._safe_path(row['path']), mime


def session_attachment_store(settings, session_id, attachment_id):
    """Resolve ownership, including migrated study files, before accessing bytes."""
    from ..projects import Projects

    projects = Projects(settings)
    with projects.sessions.connect() as db:
        owner = db.execute(
            "SELECT study_id FROM agent_attachments WHERE attachment_id=? AND "
            "(study_id=? OR study_id IN (SELECT study_id FROM session_studies WHERE owner_session_id=?))",
            (attachment_id, session_id, session_id),
        ).fetchone()
    if owner is None:
        raise ValueError("Attachment is not published to this conversation")
    return AttachmentStore(settings.workspace, owner[0])


def read_session_attachment(settings, session_id, attachment_id, offset=0, limit=4000, dataset=None):
    """Read the conversation's attachments, including its migrated study files."""
    return session_attachment_store(settings, session_id, attachment_id).read(attachment_id, offset, limit, dataset)


def pending_attachments(settings, session_id):
    """Recover completed uploads that have not yet appeared in a user turn or queued submission."""
    store = AttachmentStore(settings.workspace, session_id)
    with database(store.path) as db:
        ids = [row[0] for row in db.execute('''
            SELECT a.attachment_id FROM agent_attachments a WHERE a.study_id=?
            AND NOT EXISTS (SELECT 1 FROM agent_messages m WHERE m.session_id=a.study_id
                AND json_extract(m.message, '$.role')='user' AND instr(m.message,a.attachment_id)>0)
            AND NOT EXISTS (SELECT 1 FROM turn_submissions s WHERE s.session_id=a.study_id
                AND s.status IN ('accepted','running','queued_steer','queued_interrupt','applying')
                AND instr(s.body,a.attachment_id)>0)
            ORDER BY a.rowid''', (session_id,))]
    return store.describe(ids)
