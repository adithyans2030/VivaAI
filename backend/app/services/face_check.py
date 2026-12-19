"""Is it the same, single person in every photo? Checks a viva's random photos with each other, after it ends.

As with voices (services/voice_check.py) there is no enrolled face: photos are compared only among
themselves, and the largest group of alike faces is taken to be the student. Face vectors are biometric
data; they exist only in memory while this runs, and only the resulting similarity figures are returned.

Detection is YuNet and comparison is SFace, both small networks run by OpenCV on the CPU. Thresholds are
set to miss rather than over-report (see docs/proctoring-checks.md). Face comparison is known to be less
accurate for some groups of people than others, which is one more reason its output is advisory.
"""

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Protocol, Sequence

import numpy as np

from app.services.similarity import largest_group, similarity_matrix

MIN_CONFIDENCE = 0.8
# Faces narrower than this share of the picture are posters, photos on a wall or people far behind.
MIN_FACE_WIDTH = 0.07
# Below this many pixels a face can be counted but not compared reliably.
MIN_COMPARE_PX = 60
GROUP_SIMILARITY = 0.36
DIFFERENT_BELOW = 0.20


@dataclass
class Photo:
    id: str
    data: bytes


@dataclass
class Seen:
    faces: int
    vector: Optional[np.ndarray]  # of the face, when there is exactly one and it is large enough


class FaceReader(Protocol):
    def read(self, data: bytes) -> Optional[Seen]: ...


@dataclass
class FaceResult:
    faces: Dict[str, Optional[int]] = field(default_factory=dict)  # photo -> faces seen (None: unreadable)
    similarity: Dict[str, float] = field(default_factory=dict)
    different: List[str] = field(default_factory=list)  # a different face from the rest of the viva
    repeated: List[str] = field(default_factory=list)  # byte-for-byte the same picture as an earlier one
    reference: Optional[str] = None  # the photo most like the others: the one worth keeping


class OpenCVFaceReader:
    """Loads both networks once. Not shared between threads while in use."""

    def __init__(self, detector_path: Path, recogniser_path: Path) -> None:
        import cv2

        self._cv2: Any = cv2
        self._detector: Any = cv2.FaceDetectorYN.create(str(detector_path), "", (320, 240), MIN_CONFIDENCE)
        self._recogniser: Any = cv2.FaceRecognizerSF.create(str(recogniser_path), "")

    def read(self, data: bytes) -> Optional[Seen]:
        image = self._cv2.imdecode(np.frombuffer(data, np.uint8), self._cv2.IMREAD_COLOR)
        if image is None:
            return None
        height, width = image.shape[:2]
        self._detector.setInputSize((width, height))
        _, found = self._detector.detect(image)
        faces = [f for f in (found if found is not None else []) if f[2] >= MIN_FACE_WIDTH * width]
        if len(faces) != 1 or faces[0][2] < MIN_COMPARE_PX:
            return Seen(len(faces), None)
        aligned = self._recogniser.alignCrop(image, faces[0])
        return Seen(1, np.asarray(self._recogniser.feature(aligned), dtype=np.float64).reshape(-1))


def compare_faces(photos: Sequence[Photo], reader: FaceReader) -> FaceResult:
    result = FaceResult()
    vectors: Dict[str, np.ndarray] = {}
    hashes = set()
    for photo in photos:
        # A live camera never produces the same bytes twice (sensor noise); a still picture does.
        digest = hashlib.sha256(photo.data).digest()
        if digest in hashes:
            result.repeated.append(photo.id)
        hashes.add(digest)
        seen = reader.read(photo.data)
        result.faces[photo.id] = seen.faces if seen else None
        if seen and seen.vector is not None:
            vectors[photo.id] = seen.vector
    if not vectors:
        return result

    ids = list(vectors)
    sims = similarity_matrix(list(vectors.values()))
    main = largest_group(sims, GROUP_SIMILARITY)
    result.reference = ids[max(main, key=lambda i: float(sims[i, main].mean()))]
    if len(ids) < 2:
        return result

    for i, photo_id in enumerate(ids):
        others = [j for j in main if j != i] or [j for j in range(len(ids)) if j != i]
        similarity = float(sims[i, others].mean())
        result.similarity[photo_id] = round(similarity, 2)
        if i not in main and similarity < DIFFERENT_BELOW:
            result.different.append(photo_id)
    return result
