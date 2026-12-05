"""Stdlib-only attachment receiver, also sent over the existing SSH connection."""

import hashlib
import os
from pathlib import Path
import tempfile


def fingerprint(path):
    digest = hashlib.sha256()
    size = 0
    with Path(path).open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            digest.update(block)
            size += len(block)
    return {'bytes': size, 'sha256': digest.hexdigest()}


def destination(root, relative):
    """Only accept the managed project input layout; reject redirected directories."""
    root = Path(root).expanduser().resolve(strict=True)
    parts = Path(relative).parts
    if (len(parts) != 4 or parts[:2] != ('data', 'attachments')
            or not parts[2].startswith('attachment-')
            or any(p in {'.', '..', '.git', '.env', 'provider-secrets.json', 'id_rsa', 'id_ed25519'} for p in parts)):
        raise ValueError('Invalid project attachment destination')
    target = root
    for part in parts:
        target = target / part
        if target.is_symlink():
            raise ValueError('Attachment destination contains a symbolic link')
    if not target.resolve().is_relative_to(root):
        raise ValueError('Attachment destination escapes project root')
    return target


def existing(root, relative, expected):
    target = destination(root, relative)
    if not target.exists():
        return None
    if not target.is_file() or fingerprint(target) != expected:
        raise ValueError('Existing project attachment differs; refusing to overwrite it')
    return {'path': str(target), **expected, 'reused': True}


def receive(root, relative, stream, expected):
    target = destination(root, relative)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Recheck after mkdir before opening a file in the destination directory.
    target = destination(root, relative)
    fd, temporary = tempfile.mkstemp(prefix='.transfer-', suffix='.partial', dir=target.parent)
    temporary = Path(temporary)
    try:
        digest = hashlib.sha256()
        size = 0
        with os.fdopen(fd, 'wb') as output:
            while block := stream.read(min(1024 * 1024, expected['bytes'] - size + 1)):
                size += len(block)
                if size > expected['bytes']:
                    raise ValueError('Attachment transfer exceeds expected size')
                digest.update(block)
                output.write(block)
        if {'bytes': size, 'sha256': digest.hexdigest()} != expected:
            raise ValueError('Attachment transfer size or SHA-256 mismatch')
        target = destination(root, relative)
        # Linking publishes a complete file atomically and never overwrites a race winner.
        try:
            os.link(temporary, target)
        except FileExistsError:
            return existing(root, relative, expected)
        return {'path': str(target), **expected, 'reused': False}
    finally:
        temporary.unlink(missing_ok=True)
