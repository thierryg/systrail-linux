"""Tests of systrail.alerting.voices (Piper voice catalog and offline-tested downloader)."""

from __future__ import annotations

import io
import json
import os
import subprocess
from pathlib import Path

import pytest

from systrail.alerting import voices
from systrail.errors import TTSError
from systrail.i18n import LANGUAGES

ROOT = Path(__file__).resolve().parents[1]


class Response(io.BytesIO):
    def __init__(self, data: bytes, length: int = 0) -> None:
        super().__init__(data)
        self.headers = {"Content-Length": str(length or len(data))}


def opener_for(files):
    calls = []

    def opener(url):
        calls.append(url)
        for suffix, data in files.items():
            if url.endswith(suffix):
                if isinstance(data, Exception):
                    raise data
                return Response(data)
        raise OSError("404")
    opener.calls = calls
    return opener


def test_every_language_has_an_entry():
    assert set(voices.PIPER_VOICES) == set(LANGUAGES)


def test_table_matches_the_installer_shell_table():
    script = ROOT / "scripts" / "lib" / "voices.sh"
    out = subprocess.run(["bash", "-c", f'source "{script}"; for k in "${{!PIPER_VOICES[@]}}"; '
                          'do printf "%s=%s\\n" "$k" "${PIPER_VOICES[$k]}"; done'],
                         capture_output=True, text=True, check=True).stdout
    assert dict(line.split("=", 1) for line in out.splitlines()) == voices.PIPER_VOICES


def test_names_and_urls():
    spec = voices.piper_voice_spec("fr")
    assert voices.piper_voice_name(spec) == "fr_FR-siwis-medium"
    model, config = voices.piper_voice_urls(spec)
    assert model == ("https://huggingface.co/rhasspy/piper-voices/resolve/main/"
                     "fr/fr_FR/siwis/medium/fr_FR-siwis-medium.onnx")
    assert config == model + ".json"
    assert voices.piper_voice_spec("ko") == ""


def test_download_writes_both_files(tmp_path):
    opener = opener_for({".onnx": b"model-bytes", ".onnx.json": b'{"language": {"code": "fr_FR"}}'})
    seen = []
    path = voices.download_piper_voice("fr", str(tmp_path), opener,
                                       progress=lambda done, total: seen.append((done, total)) or True,
                                       size_probe=True)
    assert path == str(tmp_path / "piper" / "fr_FR-siwis-medium.onnx")
    assert Path(path).read_bytes() == b"model-bytes"
    assert json.loads(Path(path + ".json").read_text())["language"]["code"] == "fr_FR"
    assert seen and seen[-1][0] > len(b"model-bytes") and seen[0][1] == len(b"model-bytes")
    assert not list((tmp_path / "piper").glob("*.part"))


def test_download_cancel_removes_files(tmp_path):
    opener = opener_for({".onnx": b"x" * 10, ".onnx.json": b"{}"})
    with pytest.raises(voices.DownloadCancelled):
        voices.download_piper_voice("de", str(tmp_path), opener, progress=lambda d, t: False)
    assert list((tmp_path / "piper").iterdir()) == []


def test_download_invalid_json_and_network_errors(tmp_path):
    with pytest.raises(TTSError, match="invalid voice configuration"):
        voices.download_piper_voice("fr", str(tmp_path), opener_for({".onnx": b"m", ".onnx.json": b"{broken"}))
    assert list((tmp_path / "piper").iterdir()) == []
    with pytest.raises(TTSError, match="download failed"):
        voices.download_piper_voice("fr", str(tmp_path), opener_for({".onnx": OSError("offline")}))
    with pytest.raises(TTSError, match="empty"):
        voices.download_piper_voice("fr", str(tmp_path), opener_for({".onnx": b"", ".onnx.json": b"{}"}))


def test_download_language_without_voice(tmp_path):
    with pytest.raises(TTSError):
        voices.download_piper_voice("ja", str(tmp_path), opener_for({}))
    assert not (tmp_path / "piper").exists()


def test_unwritable_directory(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(TTSError):
        voices.download_piper_voice("fr", str(blocker), opener_for({}))
