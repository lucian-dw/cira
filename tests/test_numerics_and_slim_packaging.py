"""Unit tests for pure-NumPy evaluation numerics, MAT/DOCX readers, and slim payload contracts."""
from __future__ import annotations

import io
import struct
import zipfile
import zlib

import numpy as np
import pytest

from cira import deployment_payload
from cira._numerics import binary_erosion_box, binary_propagation, structural_similarity
from cira.agent.attachments import AttachmentStore
from cira.agent.workspace_io import _whosmat


def _mat5_matrix(name: str, shape: tuple[int, ...], mx_class: int = 6, data: bytes = b"") -> bytes:
    flags = struct.pack("<II", 6, 8) + struct.pack("<II", mx_class, 0)
    dims_raw = struct.pack(f"<{len(shape)}i", *shape)
    dims = struct.pack("<II", 5, len(dims_raw)) + dims_raw + b"\x00" * ((8 - len(dims_raw) % 8) % 8)
    name_raw = name.encode("ascii")
    if len(name_raw) <= 4:
        name_elem = struct.pack("<HH", 1, len(name_raw)) + name_raw.ljust(4, b"\x00")
    else:
        name_elem = struct.pack("<II", 1, len(name_raw)) + name_raw + b"\x00" * ((8 - len(name_raw) % 8) % 8)
    real_elem = struct.pack("<II", 9, len(data)) + data + b"\x00" * ((8 - len(data) % 8) % 8)
    body = flags + dims + name_elem + real_elem
    return struct.pack("<II", 14, len(body)) + body


def test_structural_similarity_identities_and_full_map():
    rng = np.random.default_rng(7)
    ref = rng.uniform(1450.0, 1560.0, (24, 28))
    identical = structural_similarity(ref, ref, data_range=200.0, win_size=7)
    assert identical == pytest.approx(1.0, abs=1e-12)

    noisy = ref + rng.normal(0.0, 4.0, ref.shape)
    mean_val, ssim_map = structural_similarity(ref, noisy, data_range=200.0, win_size=7, full=True)
    assert ssim_map.shape == ref.shape
    assert 0.5 < mean_val < 1.0
    assert mean_val == pytest.approx(float(ssim_map[3:-3, 3:-3].mean()), abs=1e-12)

    pop_val = structural_similarity(ref, noisy, data_range=200.0, win_size=5, use_sample_covariance=False)
    assert 0.5 < pop_val < 1.0

    vol = rng.uniform(0.0, 1.0, (9, 11, 13))
    assert structural_similarity(vol, vol, data_range=1.0, win_size=5) == pytest.approx(1.0, abs=1e-12)


def test_binary_propagation_and_erosion_box():
    # Hollow box: exterior propagates around the wall, interior pocket stays unreached.
    mask = np.ones((11, 11), dtype=bool)
    mask[2:9, 2:9] = False
    mask[4:7, 4:7] = True
    seeds = np.zeros_like(mask)
    seeds[0, 0] = True
    reached = binary_propagation(seeds, mask)
    assert reached[0, 10] and reached[10, 0] and not reached[5, 5]

    # Box erosion shrinks a 7x7 True square to a single center pixel for window=7.
    square = np.zeros((13, 13), dtype=bool)
    square[3:10, 3:10] = True
    eroded = binary_erosion_box(square, 7)
    assert int(eroded.sum()) == 1 and bool(eroded[6, 6])


def test_whosmat_reads_v5_uncompressed_compressed_and_v4(tmp_path):
    header = b"MATLAB 5.0 MAT-file".ljust(116, b" ") + b"\x00" * 8 + struct.pack("<H", 0x0100) + b"IM"
    m1 = _mat5_matrix("sos", (8, 12), mx_class=6, data=np.zeros(96, dtype="<f8").tobytes())
    m2 = _mat5_matrix("field_3d", (2, 3, 4), mx_class=7, data=np.zeros(24, dtype="<f4").tobytes())

    raw_mat = tmp_path / "raw.mat"
    raw_mat.write_bytes(header + m1 + m2)
    assert _whosmat(raw_mat) == [("sos", (8, 12), "double"), ("field_3d", (2, 3, 4), "single")]

    comp_mat = tmp_path / "comp.mat"
    z1 = zlib.compress(m1)
    z2 = zlib.compress(m2)
    comp_mat.write_bytes(header + struct.pack("<II", 15, len(z1)) + z1 + struct.pack("<II", 15, len(z2)) + z2)
    assert _whosmat(comp_mat) == [("sos", (8, 12), "double"), ("field_3d", (2, 3, 4), "single")]

    v4_mat = tmp_path / "legacy.mat"
    name = b"grid\x00"
    v4_mat.write_bytes(struct.pack("<5i", 0, 3, 4, 0, len(name)) + name + np.zeros(12, dtype="<f8").tobytes())
    assert _whosmat(v4_mat) == [("grid", (3, 4), "double")]

    bad = tmp_path / "corrupt.mat"
    bad.write_bytes(b"not a mat file at all 1234567890")
    with pytest.raises(ValueError, match="MAT"):
        _whosmat(bad)


def test_docx_stdlib_extractor_handles_paragraphs_tables_and_linebreaks(tmp_path):
    store = AttachmentStore(tmp_path, "study-1")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
            '<w:p><w:r><w:t>Line 1</w:t><w:br/><w:t>Line 2</w:t></w:r></w:p>'
            '<w:tbl><w:tr>'
            '<w:tc><w:p><w:r><w:t>Method</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>PSNR</w:t></w:r></w:p></w:tc>'
            '</w:tr><w:tr>'
            '<w:tc><w:p><w:r><w:t>ADMM-TV</w:t></w:r></w:p></w:tc>'
            '<w:tc><w:p><w:r><w:t>34.2</w:t></w:r></w:p></w:tc>'
            '</w:tr></w:tbl>'
            '</w:body></w:document>',
        )
    import asyncio
    async def chunks():
        yield buf.getvalue()
    uploaded = asyncio.run(store.upload("report.docx", chunks()))
    text = store.read(uploaded["attachment_id"])["text"]
    assert "Line 1\nLine 2" in text
    assert "Method\tPSNR" in text
    assert "ADMM-TV\t34.2" in text


def test_bundled_payload_env_contract(tmp_path, monkeypatch):
    missing = tmp_path / "missing.zip"
    monkeypatch.setenv("CIRA_BUNDLED_PAYLOAD", str(missing))
    with pytest.raises(FileNotFoundError, match="Bundled server deployment"):
        deployment_payload.payload_path()
    existing = tmp_path / "server-payload.zip"
    existing.write_bytes(b"PK\x05\x06" + b"\x00" * 18)
    monkeypatch.setenv("CIRA_BUNDLED_PAYLOAD", str(existing))
    assert deployment_payload.payload_path() == existing
