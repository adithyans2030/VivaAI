"""Was it the same voice all the way through? Compares a viva's answers with each other, after it ends.

There is no enrolled voice to compare with, and none is wanted: the answers are only compared among
themselves. The largest group of answers that sound alike is taken to be the student, so it still works
when the warm-up is the odd one out. It cannot tell whether that person is the enrolled student.

The thresholds come from simulated vivas built from public speech (see docs/proctoring-checks.md) and
deliberately miss some real changes rather than raise false alarms: a cold, a moved microphone or background
noise all lower the similarity. Everything here is advisory.
"""

from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from app.services.similarity import cosine, largest_group, similarity_matrix
from app.services.voice_print import SAMPLE_RATE, speech_only, speech_windows

Embed = Callable[[np.ndarray], Optional[np.ndarray]]

MIN_SPEECH_S = 3.0  # less speech than this in an answer is too little to judge
MAX_SPEECH_S = 20.0  # more adds time, not accuracy
GROUP_SIMILARITY = 0.40  # answers at least this alike (on average) count as one voice
DIFFERENT_BELOW = 0.28  # an answer less like the main voice than this is reported

# A second person talking during an answer: short windows, so a stricter threshold and several in a row.
WINDOW_S = 3.0
WINDOW_HOP_S = 1.5
WINDOW_BELOW = 0.20
WINDOWS_IN_A_ROW = 2


@dataclass
class Answer:
    turn_number: int
    samples: np.ndarray


@dataclass
class VoiceResult:
    compared: List[int] = field(default_factory=list)  # questions with enough speech to compare
    too_short: List[int] = field(default_factory=list)
    similarity: Dict[int, float] = field(default_factory=dict)  # each question vs the main voice
    different: List[int] = field(default_factory=list)  # a different voice gave the answer
    # question -> stretches (start, end in seconds into the recording) where another voice spoke
    second_voice: Dict[int, List[Tuple[float, float]]] = field(default_factory=dict)


def _other_voice(samples: np.ndarray, main: np.ndarray, embed: Embed) -> List[Tuple[float, float]]:
    found: List[Tuple[float, float]] = []
    run: List[Tuple[float, float]] = []

    def close() -> None:
        if len(run) >= WINDOWS_IN_A_ROW:
            found.append((round(run[0][0], 1), round(run[-1][1], 1)))
        run.clear()

    for start, end, speech in speech_windows(samples, WINDOW_S, WINDOW_HOP_S):
        vector = embed(speech)
        if vector is not None and cosine(vector, main) < WINDOW_BELOW:
            run.append((start, end))
        else:
            close()
    close()
    return found


def compare_voices(answers: Sequence[Answer], embed: Embed) -> VoiceResult:
    result = VoiceResult()
    vectors: List[np.ndarray] = []
    kept: List[Answer] = []
    for answer in answers:
        speech = speech_only(answer.samples)
        vector = None
        if len(speech) >= MIN_SPEECH_S * SAMPLE_RATE:
            vector = embed(speech[: int(MAX_SPEECH_S * SAMPLE_RATE)])
        if vector is None:
            result.too_short.append(answer.turn_number)
        else:
            kept.append(answer)
            vectors.append(vector)
    if len(kept) < 2:
        return result  # nothing to compare with

    sims = similarity_matrix(vectors)
    main_group = largest_group(sims, GROUP_SIMILARITY)
    for i, answer in enumerate(kept):
        # Compared with the rest of the main group, never with itself.
        others = [j for j in main_group if j != i]
        if not others:
            # No two answers sound alike; compare with everything else instead of calling one "the student".
            others = [j for j in range(len(kept)) if j != i]
        similarity = float(sims[i, others].mean())
        result.compared.append(answer.turn_number)
        result.similarity[answer.turn_number] = round(similarity, 2)
        if i not in main_group and similarity < DIFFERENT_BELOW:
            result.different.append(answer.turn_number)

    if len(main_group) >= 2:
        for i, answer in enumerate(kept):
            # Also the answers in between: a helper talking for half of one makes the whole sound like neither.
            if answer.turn_number in result.different:
                continue
            main = np.mean([vectors[j] for j in main_group if j != i], axis=0)
            stretches = _other_voice(answer.samples, main, embed)
            if stretches:
                result.second_voice[answer.turn_number] = stretches
    return result
