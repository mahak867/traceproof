"""Mule-account detection: rules baseline vs gradient-boosted graph features."""
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import average_precision_score

from .features import OWN


def rule_score(F):
    """Typical hand-written AML rule: fast pass-through of money."""
    return ((F.pass_ratio > 0.8) & (F.med_hold_min < 180)).astype(float) + 0.01 * F.pass_ratio


def train(F, y, cols, seed=0):
    m = HistGradientBoostingClassifier(max_iter=300, learning_rate=0.05, random_state=seed)
    m.fit(F[cols], y)
    return m


def recall_at_k(y_true, score, k):
    idx = np.argsort(-np.asarray(score))[:k]
    return np.asarray(y_true)[idx].sum() / max(1, np.sum(y_true))


def precision_at_k(y_true, score, k):
    idx = np.argsort(-np.asarray(score))[:k]
    return np.asarray(y_true)[idx].mean()


def evaluate(y, s, k):
    return dict(pr_auc=round(float(average_precision_score(y, s)), 3),
                recall_at_k=round(float(recall_at_k(y, s, k)), 3),
                precision_at_k=round(float(precision_at_k(y, s, k)), 3))

ALL = None  # set by caller: OWN + nb_ columns
