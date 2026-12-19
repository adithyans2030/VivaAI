"""The network files behind the voice and photo checks: what they are and whether they are installed."""

import importlib.util
from dataclasses import dataclass
from pathlib import Path

from app.core.config import settings


@dataclass(frozen=True)
class ModelFile:
    filename: str
    url: str
    sha256: str

    @property
    def path(self) -> Path:
        return settings.IDENTITY_MODELS_PATH / self.filename


_OPENCV = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models"

# CAM++ speaker verification (3D-Speaker, Apache 2.0)
SPEAKER = ModelFile(
    "speaker_campplus.onnx",
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/speaker-recongition-models/"
    "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx",
    "53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b",
)
# YuNet face detection (MIT) and SFace face comparison (Apache 2.0), from the OpenCV model zoo
FACE_DETECTOR = ModelFile(
    "face_yunet.onnx",
    f"{_OPENCV}/face_detection_yunet/face_detection_yunet_2023mar.onnx",
    "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
)
FACE_RECOGNISER = ModelFile(
    "face_sface.onnx",
    f"{_OPENCV}/face_recognition_sface/face_recognition_sface_2021dec.onnx",
    "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
)
MODELS = (SPEAKER, FACE_DETECTOR, FACE_RECOGNISER)

SETUP_HINT = (
    "This server is not set up for voice and photo checks yet. An administrator needs to install "
    "requirements-ml.txt and run: python -m app.scripts.download_identity_models"
)


def models_ready() -> bool:
    """Are the networks and the libraries that run them installed on this server?"""
    return all(importlib.util.find_spec(name) for name in ("onnxruntime", "cv2")) and all(
        m.path.is_file() for m in MODELS
    )
