"""Rooted file operations, also sent unchanged over native SSH.

Scientific previews import array readers only when needed.
"""

import fnmatch
import hashlib
import os
from pathlib import Path


def resolve(root, path="."):
    root = Path(root).expanduser().resolve()
    target = (root / path).resolve()
    try:
        relative = target.relative_to(root)
    except ValueError:
        raise PermissionError("Path is outside the project root")
    if any(
        p in {".git", "provider-secrets.json", "id_rsa", "id_ed25519", ".env"}
        for p in relative.parts
    ):
        raise PermissionError(
            "Repository internals and credentials are not workspace tool inputs"
        )
    return target


def version(path, *, content=True):
    if not path.exists():
        return {"exists": False}
    value = path.stat()
    identity = {"exists": True, "mtime_ns": value.st_mtime_ns, "bytes": value.st_size,
                "device": value.st_dev, "inode": value.st_ino}
    if content and path.is_file():
        # Explicit referenced files only: a stat tuple is not an authorization or
        # exact read-cache identity (same-size edits can restore the timestamp).
        with path.open("rb") as stream:
            digest = hashlib.sha256()
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
            identity["sha256"] = digest.hexdigest()
    return identity


def download_file(path):
    if path.suffix.lower() not in {".py", ".csv", ".png", ".jpg", ".jpeg"} or not path.is_file():
        raise ValueError("请选择项目中的实验脚本、CSV 表格或 PNG/JPEG 图")
    return path


def operate(root, operation, args):
    root = Path(root).expanduser().resolve()
    if not root.is_dir():
        raise ValueError("Project folder is unavailable")
    if operation == "root":
        return {"root": str(root)}
    path = resolve(root, args.get("path", "."))
    if operation == "report":
        if path.suffix.lower() != ".md" or not path.is_file():
            raise ValueError("请选择项目中的 Markdown 报告")
        if path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError("报告预览支持 2 MiB 以内的 Markdown 文件")
        return {"path": str(path.relative_to(root)), "text": path.read_text(encoding="utf-8")}
    if operation == "download":
        download_file(path)
    if operation in {"image", "download"}:
        import base64
        mime = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}.get(path.suffix.lower())
        if operation == "image" and (not mime or not path.is_file()):
            raise ValueError("请选择项目中的 PNG 或 JPEG 图片")
        with path.open("rb") as stream:
            data = stream.read(16 * 1024 * 1024 + 1)
        if len(data) > 16 * 1024 * 1024:
            raise ValueError("SSH 文件传输和图片预览支持 16 MiB 以内文件")
        signature = b"\x89PNG\r\n\x1a\n" if mime == "image/png" else b"\xff\xd8\xff"
        if operation == "image" and not data.startswith(signature):
            raise ValueError("图片内容与文件格式不符")
        return {"data": base64.b64encode(data).decode("ascii"), "mime": mime, "name": path.name}
    if operation == "versions":
        return [
            {
                "path": str(resolve(root, p).relative_to(root)),
                **version(resolve(root, p), content=args.get("content", True)),
            }
            for p in args["paths"]
        ]
    if operation == "list":
        if not path.exists():
            raise FileNotFoundError(f"Directory not found: {args.get('path', '.')}")
        if not path.is_dir():
            raise ValueError("Path is a file; use read_file to inspect it")
        entries = sorted(
            path.iterdir(), key=lambda p: (not p.is_dir(), p.name.casefold())
        )
        offset = args.get("offset", 0)
        limit = args.get("limit", 150)
        return {
            "path": str(path.relative_to(root)),
            "entries": [
                {"name": p.name, "directory": p.is_dir(), "symlink": p.is_symlink()}
                for p in entries[offset : offset + limit]
            ],
            "next_offset": offset + limit if len(entries) > offset + limit else None,
        }
    if operation == "read":
        if not path.exists():
            raise FileNotFoundError(f"File not found: {args.get('path', '.')}")
        if path.is_dir():
            raise ValueError("Path is a directory; use list_files to browse it")
        offset = args.get("offset", 0)
        limit = args.get("limit", 8000)
        if path.suffix.lower() in {".npy", ".npz", ".mat", ".h5", ".hdf5"}:
            return {"path": str(path.relative_to(root)),
                    **array_preview(path, args), "version": version(path, content=False)}
        # Offsets are bytes, so a late preview never scans the file's prefix.
        # The returned next_offset is always at a complete UTF-8 boundary.
        with path.open("rb") as raw:
            raw.seek(offset)
            import io
            with io.TextIOWrapper(raw, encoding="utf-8", newline="") as stream:
                text = stream.read(limit)
                more = bool(stream.read(1))
        return {
            "path": str(path.relative_to(root)), "text": text,
            "offset": offset, "offset_unit": "bytes",
            "next_offset": offset + len(text.encode("utf-8")), "has_more": more,
            "version": version(path, content=False),
        }
    if operation == "search":
        query = args["query"].casefold()
        matches = []
        visited = 0
        for directory, dirs, names in os.walk(path):
            dirs[:] = [
                d
                for d in dirs
                if d not in {".git", ".venv", "node_modules", "__pycache__", ".cache"}
                and not (Path(directory) / d).is_symlink()
            ]
            for name in names:
                if not fnmatch.fnmatch(name, args.get("glob", "*")):
                    continue
                visited += 1
                try:
                    file = resolve(root, str(Path(directory) / name))
                    if file.stat().st_size > 1048576:
                        continue
                    with file.open(encoding="utf-8", newline="") as stream:
                        offset = 0
                        for line, text in enumerate(stream, 1):
                            if query in text.casefold():
                                matches.append(
                                    {
                                        "path": str(file.relative_to(root)),
                                        "line": line,
                                        "offset": offset,
                                        "text": text.rstrip()[:300],
                                    }
                                )
                            if len(matches) >= args.get("limit", 60):
                                return {"matches": matches, "truncated": True}
                            offset += len(text.encode("utf-8"))
                except (UnicodeError, PermissionError, OSError):
                    continue
                if visited >= 2000:
                    return {"matches": matches, "truncated": True}
        return {"matches": matches, "truncated": False}
    if operation == "patch":
        before = None
        if path.exists():
            with path.open("r", encoding="utf-8", newline="") as stream:
                before = stream.read()
        old_text, new_text = args["old_text"], args["new_text"]
        if before is not None and old_text and before.count(old_text) == 0 and "\r\n" in before and "\r\n" not in old_text:
            old_text = old_text.replace("\n", "\r\n")
            new_text = new_text.replace("\n", "\r\n")
        if before is not None and (not old_text or before.count(old_text) != 1):
            raise ValueError(
                "old_text must identify exactly one existing block; read the file again"
            )
        if before is None and old_text:
            raise ValueError("New files require empty old_text")
        after = (
            before.replace(old_text, new_text, 1)
            if before is not None
            else new_text
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8", newline="") as stream:
            stream.write(after)
        return {
            "path": str(path.relative_to(root)),
            "before": before,
            "after": after,
            "version": version(path),
        }
    raise ValueError("Unknown filesystem operation")


def read_npz_headers(path, *, allow_strings=False, max_rows=64, selected=None):
    """Single-pass bounded NPZ header inspector (never extracts members or unpickles objects).

    Kept inside `workspace_io.py` so standalone SSH deployment stays self-contained while
    `dataset_overview.py` reuses the exact same ZIP-bomb and pickle-rejection bounds.
    """
    from math import prod
    import numpy as np
    import zipfile

    with zipfile.ZipFile(path) as archive:
        members = archive.infolist()
        if len(members) > 1024 or sum(item.file_size for item in members) > 512 * 1024**2:
            raise ValueError("NPZ preview exceeds 1024 members or 512 MiB expanded data")
        names = [item.filename for item in members]
        if len(names) != len(set(names)) or any(
            not name.endswith(".npy")
            or Path(name).is_absolute()
            or ".." in Path(name).parts
            or "\\" in name
            for name in names
        ):
            raise ValueError("NPZ preview requires unique internal NPY members")
        lookup = {item.filename[:-4]: item for item in members}
        if selected and selected not in lookup:
            raise ValueError("Unknown NPZ dataset: " + selected)
        allowed_kinds = "biufcSU" if allow_strings else "biufc"
        allowed_versions = {(1, 0), (2, 0), (3, 0)} if allow_strings else {(1, 0), (2, 0)}
        datasets, chosen = [], None
        for name, item in lookup.items():
            if len(datasets) >= max_rows and name != selected:
                continue
            with archive.open(item) as stream:
                version = np.lib.format.read_magic(stream)
                if version not in allowed_versions:
                    raise ValueError(
                        "NPZ preview requires NPY format 1.0/2.0/3.0"
                        if allow_strings
                        else "NPZ preview requires NPY format 1.0 or 2.0"
                    )
                reader = (
                    np.lib.format.read_array_header_1_0
                    if version == (1, 0)
                    else np.lib.format.read_array_header_2_0
                )
                shape, _, dtype = reader(stream)
                if dtype.hasobject or dtype.kind not in allowed_kinds:
                    raise ValueError(
                        "NPZ preview does not support object/pickle arrays"
                        if allow_strings
                        else "NPZ preview requires numeric arrays; object/pickle data is not supported"
                    )
                if prod(shape) * dtype.itemsize != item.file_size - stream.tell():
                    raise ValueError("NPZ array shape does not match its member size")
                if len(datasets) < max_rows:
                    datasets.append({"name": name, "shape": list(shape), "dtype": str(dtype)})
                if name == selected:
                    chosen = item
        return {
            "format": "npz",
            "datasets": datasets,
            "datasets_truncated": len(members) > max_rows,
        }, chosen


def array_preview(path, args):
    """Read array headers and bounded values, never decode scientific files as text."""
    from math import prod
    import numpy as np

    offset, limit = args.get("offset", 0), min(args.get("limit", 64), 256)

    def describe(name, array):
        return {"name": name, "shape": list(array.shape) if array.shape is not None else None, "dtype": str(array.dtype)}

    def sample(array):
        size = prod(array.shape) if array.shape is not None else 0
        stop = min(size, offset + limit)
        values = []
        for index in range(offset, stop):
            value = array[np.unravel_index(index, array.shape)] if array.shape else array[()]
            if array.dtype.kind in "biuf" and np.isfinite(value):
                value = value.item()
            else:
                value = str(value)
            values.append(value)
        return {"values": values, "offset": offset, "offset_unit": "elements",
                "next_offset": stop, "has_more": stop < size}

    if path.suffix.lower() == ".npy":
        array = np.load(path, mmap_mode="r", allow_pickle=False)
        return {"format": "npy", "datasets": [describe("array", array)], **sample(array)}

    if path.suffix.lower() == ".npz":
        import zipfile
        # Never extract members to disk. Bound compressed expansion before reading
        # headers, and load values only for one explicitly selected small array.
        selected = args.get('dataset')
        result, chosen = read_npz_headers(path, allow_strings=False, max_rows=64, selected=selected)
        if chosen and chosen.file_size <= 16 * 1024**2:
            with zipfile.ZipFile(path) as archive, archive.open(chosen) as stream:
                result.update(dataset=selected, **sample(np.lib.format.read_array(stream, allow_pickle=False)))
        elif chosen:
            result.update(dataset=selected, preview_note='NPZ member exceeds 16 MiB; metadata only. Use NPY for bounded value previews.')
        return result

    import h5py
    if h5py.is_hdf5(path):
        with h5py.File(path, "r") as handle:
            datasets = []
            def visit(name, value):
                if isinstance(value, h5py.Dataset):
                    datasets.append(describe(name, value))
                if len(datasets) == 64:
                    return True
            truncated = bool(handle.visititems(visit))
            result = {"format": "hdf5", "datasets": datasets, "datasets_truncated": truncated}
            name = args.get("dataset")
            if name:
                # Following external/virtual datasets would escape the selected file.
                group = handle
                for part in name.strip("/").split("/"):
                    if not isinstance(group.get(part, getlink=True), h5py.HardLink):
                        raise ValueError("Array preview requires an internal dataset")
                    group = group[part]
                if not isinstance(group, h5py.Dataset) or group.is_virtual or group.external:
                    raise ValueError("Array preview requires an internal dataset")
                result.update(dataset=name, **sample(group))
            return result

    # Classic MAT files do not support reliable bounded element reads. Inspect
    # variable headers only; use NPY or MATLAB v7.3/HDF5 for sliced previews.
    variables = _whosmat(path)
    return {"format": "mat", "datasets": [
        {"name": name, "shape": list(shape), "dtype": dtype}
        for name, shape, dtype in variables[:64]], "datasets_truncated": len(variables) > 64,
        "preview_note": "Classic MAT: metadata only. Use NPY or MATLAB v7.3/HDF5 for bounded value previews."}


_MAT5_CLASSES = {
    1: "cell", 2: "struct", 3: "object", 4: "char", 5: "sparse",
    6: "double", 7: "single", 8: "int8", 9: "uint8", 10: "int16",
    11: "uint16", 12: "int32", 13: "uint32", 14: "int64", 15: "uint64",
    16: "function", 17: "opaque",
}
_MAT4_TYPES = {0: ("double", 8), 1: ("single", 4), 2: ("int32", 4), 3: ("int16", 2), 4: ("uint16", 2), 5: ("uint8", 1)}


def _mat5_subelement(buf, offset, endian):
    import struct
    if offset + 8 > len(buf):
        raise ValueError("Truncated MAT v5 subelement")
    dtype, nbytes = struct.unpack_from(endian + "II", buf, offset)
    if dtype >> 16:
        small_bytes = (dtype >> 16) & 0xFFFF
        small_type = dtype & 0xFFFF
        return small_type, buf[offset + 4:offset + 4 + small_bytes], offset + 8
    start = offset + 8
    end = start + nbytes
    if end > len(buf):
        raise ValueError("Truncated MAT v5 subelement payload")
    return dtype, buf[start:end], end + ((8 - (nbytes % 8)) % 8)


def _mat5_matrix_header(buf, offset, endian):
    import struct
    if offset + 8 > len(buf):
        return None
    dtype, _ = struct.unpack_from(endian + "II", buf, offset)
    if dtype != 14:  # miMATRIX
        return None
    pos = offset + 8
    _, flags_raw, pos = _mat5_subelement(buf, pos, endian)
    if len(flags_raw) < 4:
        return None
    flags_class = struct.unpack_from(endian + "I", flags_raw, 0)[0]
    mx_class = flags_class & 0xFF
    if mx_class == 17:  # miOPAQUE / subsystem metadata
        return None
    _, dims_raw, pos = _mat5_subelement(buf, pos, endian)
    ndims = len(dims_raw) // 4
    shape = tuple(struct.unpack_from(f"{endian}{ndims}i", dims_raw, 0))
    _, name_raw, _ = _mat5_subelement(buf, pos, endian)
    name = name_raw.rstrip(b"\x00").decode("utf-8", errors="replace")
    if mx_class == 4 and len(shape) >= 2:
        shape = shape[:-1]
    return name, shape, _MAT5_CLASSES.get(mx_class, "unknown")


def _whosmat(path):
    """Self-contained MATLAB v4/v5 header reader (works over SSH without scipy)."""
    import struct
    import zlib

    size = path.stat().st_size
    if size < 20:
        raise ValueError("Not a valid MATLAB MAT file")
    with path.open("rb") as handle:
        head = handle.read(128)
        if len(head) == 128 and head[126:128] in (b"IM", b"MI") and any(head[:4]):
            endian = "<" if head[126:128] == b"IM" else ">"
            version = struct.unpack_from(endian + "H", head, 124)[0]
            if version == 0x0100:
                variables = []
                pos = 128
                while pos + 8 <= size:
                    handle.seek(pos)
                    tag = handle.read(8)
                    if len(tag) < 8:
                        break
                    dtype, nbytes = struct.unpack(endian + "II", tag)
                    if dtype >> 16:
                        pos += 8
                        continue
                    if dtype == 15:  # miCOMPRESSED
                        decomp = zlib.decompressobj()
                        buf = bytearray()
                        remaining = nbytes
                        while remaining > 0 and len(buf) < 4096:
                            chunk = handle.read(min(remaining, 4096))
                            if not chunk:
                                break
                            remaining -= len(chunk)
                            buf.extend(decomp.decompress(chunk, 4096 - len(buf)))
                        entry = _mat5_matrix_header(bytes(buf), 0, endian)
                        if entry and entry[0]:
                            variables.append(entry)
                        pos += 8 + nbytes
                    else:
                        if dtype == 14:  # miMATRIX
                            buf = tag + handle.read(min(nbytes, 4096))
                            entry = _mat5_matrix_header(buf, 0, endian)
                            if entry and entry[0]:
                                variables.append(entry)
                        pos += 8 + nbytes + ((8 - (nbytes % 8)) % 8)
                return variables

        # MATLAB Level 4 format fallback
        handle.seek(0)
        endian = None
        for candidate in ("<", ">"):
            mopt, mrows, ncols, imagf, namlen = struct.unpack_from(candidate + "5i", head, 0)
            m, o, p, t = mopt // 1000, (mopt // 100) % 10, (mopt // 10) % 10, mopt % 10
            if m in (0, 1) and o == 0 and p in _MAT4_TYPES and t in (0, 1, 2) and imagf in (0, 1) and 1 <= namlen <= 1024 and mrows >= 0 and ncols >= 0:
                if (m == 0 and candidate == "<") or (m == 1 and candidate == ">"):
                    endian = candidate
                    break
        if endian is None:
            raise ValueError("Not a valid MATLAB MAT file")
        variables = []
        pos = 0
        while pos + 20 <= size:
            handle.seek(pos)
            header = handle.read(20)
            if len(header) < 20:
                break
            mopt, mrows, ncols, imagf, namlen = struct.unpack(endian + "5i", header)
            p, t = (mopt // 10) % 10, mopt % 10
            if p not in _MAT4_TYPES or namlen <= 0 or mrows < 0 or ncols < 0:
                raise ValueError("Malformed MATLAB v4 variable header")
            raw_name = handle.read(namlen)
            name = raw_name.rstrip(b"\x00").decode("utf-8", errors="replace")
            dtype_name, itemsize = _MAT4_TYPES[p]
            if t == 1:
                dtype_name = "char"
            elif t == 2:
                dtype_name = "sparse"
            variables.append((name, (mrows, ncols), dtype_name))
            pos += 20 + namlen + mrows * ncols * itemsize * (2 if imagf else 1)
        return variables
