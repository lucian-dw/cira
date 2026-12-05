"""Freeze selected physical inputs once, when a workflow is confirmed."""

import hashlib
import json
from pathlib import Path
import shutil
import tempfile


def freeze_input(asset, dataset, library_id, destination):
    if asset is None:
        return None
    source = Path(asset["source_path"]).resolve()
    root = source if source.is_dir() else source.parent
    if source.is_file():
        files = [source]
        if library_id in {"mri", "deconvolution"}:
            from ..resources.imaging_data import referenced_files
            files = referenced_files(source, library_id)
        elif library_id == "ct":
            for entry in json.loads(source.read_text(encoding="utf-8"))["cases"]:
                case = (root / entry["path"]).resolve()
                if not case.is_relative_to(root):
                    raise ValueError("CT case path escapes the registered dataset")
                files.extend(case.rglob("*") if case.is_dir() else [case])
    elif dataset["files"]:
        files = [(root / name).resolve() for name in dataset["files"]]
    else:
        files = list(root.rglob("*"))
    files = sorted({path for path in files if path.is_file()})
    if not files:
        raise ValueError("The selected dataset contains no input files")
    destination.mkdir(parents=True, exist_ok=True)
    target = Path(tempfile.mkdtemp(prefix="input-", dir=destination))
    identity = hashlib.sha256()
    total = 0
    try:
        if library_id in {"mri", "deconvolution"}:
            from ..resources.imaging_data import copy_request, snapshot_identity
            snapshot = copy_request(source, target, library_id, include_reference=True)
            return {**asset, "original_source_path": str(source), "source_path": str(snapshot),
                    "source_identity": snapshot_identity(target.iterdir())}
        for path in files:
            if not path.resolve().is_relative_to(root):
                raise ValueError("Dataset file escapes the registered source directory")
            relative = path.relative_to(root)
            encoded = relative.as_posix().encode()
            identity.update(len(encoded).to_bytes(8, "big"))
            identity.update(encoded)
            output = target / relative
            output.parent.mkdir(parents=True, exist_ok=True)
            count = 0
            with path.open("rb") as reader, output.open("wb") as writer:
                for chunk in iter(lambda: reader.read(1024 * 1024), b""):
                    writer.write(chunk)
                    identity.update(chunk)
                    count += len(chunk)
            identity.update(count.to_bytes(8, "big"))
            total += count
        return {**asset, "original_source_path": str(source),
                "source_path": str(target / source.name if source.is_file() else target),
                "source_identity": {"sha256": identity.hexdigest(), "files": len(files), "bytes": total}}
    except Exception:
        shutil.rmtree(target)
        raise
