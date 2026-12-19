"""Comparing voice or face vectors: how alike two are, and which of several belong together."""

from typing import List

import numpy as np


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / max(float(np.linalg.norm(a) * np.linalg.norm(b)), 1e-9))


def similarity_matrix(vectors: List[np.ndarray]) -> np.ndarray:
    return np.array([[cosine(a, b) for b in vectors] for a in vectors])


def largest_group(sims: np.ndarray, threshold: float) -> List[int]:
    """Average-linkage grouping: the biggest group of items alike by at least `threshold` on average.

    On a tie, the group holding the earliest item.
    """
    groups: List[List[int]] = [[i] for i in range(len(sims))]
    while len(groups) > 1:
        linkage, i, j = max(
            (float(sims[np.ix_(groups[i], groups[j])].mean()), i, j) for j in range(len(groups)) for i in range(j)
        )
        if linkage < threshold:
            break
        groups[i] = sorted(groups[i] + groups.pop(j))
    return max(groups, key=lambda g: (len(g), -g[0]))
