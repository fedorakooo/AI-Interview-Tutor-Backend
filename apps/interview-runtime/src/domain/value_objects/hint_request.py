from dataclasses import dataclass


# It names everything that the hint may be based on. The reference answer, the signals and the topics that the rubric
# checks stay out, so a model cannot repeat them.
@dataclass(frozen=True)
class HintRequest:
    language: str
    skill: str
    expected_level: str
    question_text: str
    operation_id: str | None = None
