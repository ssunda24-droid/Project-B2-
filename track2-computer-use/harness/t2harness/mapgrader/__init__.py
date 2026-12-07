"""Application-map coverage grader (Project B1). See docs/20-map-schema.md section 6."""

from t2harness.mapgrader.load import (
    AnswerKey,
    Submission,
    element_key,
    key_to_submission,
    load_key,
    load_submission,
    normalize_name,
    role_class,
)
from t2harness.mapgrader.report import grade

__all__ = [
    "AnswerKey",
    "Submission",
    "element_key",
    "grade",
    "key_to_submission",
    "load_key",
    "load_submission",
    "normalize_name",
    "role_class",
]
