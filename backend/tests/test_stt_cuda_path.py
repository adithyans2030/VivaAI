"""The backend puts pip-installed CUDA DLL folders on PATH so Whisper can use the GPU on Windows."""

import os
import sys
import types
from pathlib import Path

import pytest

from app.services import stt


def _fake_nvidia(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    spec = types.SimpleNamespace(submodule_search_locations=[str(root)])
    monkeypatch.setattr("importlib.util.find_spec", lambda name: spec if name == "nvidia" else None)


def test_cuda_bin_folders_are_prepended_to_path_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "cublas" / "bin").mkdir(parents=True)
    (tmp_path / "cudnn" / "bin").mkdir(parents=True)
    (tmp_path / "cuda_nvrtc").mkdir()  # no bin folder: ignored
    _fake_nvidia(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "platform", "win32")
    # No drive letter: on a Linux CI runner os.pathsep is ":", which would split "C:\Windows" in two.
    existing = str(tmp_path / "system")
    monkeypatch.setenv("PATH", existing)

    added = stt.expose_pip_cuda_libraries()

    assert added == [str(tmp_path / "cublas" / "bin"), str(tmp_path / "cudnn" / "bin")]
    assert os.environ["PATH"].split(os.pathsep) == [*added, existing]
    assert stt.expose_pip_cuda_libraries() == []  # already there: PATH does not grow on reload


def test_no_change_without_pip_cuda_or_off_windows(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PATH", "C:\\Windows")
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    assert stt.expose_pip_cuda_libraries() == []

    (tmp_path / "cublas" / "bin").mkdir(parents=True)
    _fake_nvidia(monkeypatch, tmp_path)
    monkeypatch.setattr(sys, "platform", "linux")
    assert stt.expose_pip_cuda_libraries() == []
    assert os.environ["PATH"] == "C:\\Windows"
