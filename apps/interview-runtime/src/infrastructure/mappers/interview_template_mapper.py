from shared_models.assessment import AssessmentMode as ContractAssessmentMode
from shared_models.assessment import CvPolicy as ContractCvPolicy
from shared_models.assessment import FocusMethod as ContractFocusMethod
from shared_models.interview import TrainingTemplateSnapshot

from src.domain.enums.assessment_mode import AssessmentMode
from src.domain.enums.cv_policy import CvPolicy
from src.domain.enums.focus_method import FocusMethod
from src.domain.value_objects.custom_question import CustomQuestion
from src.domain.value_objects.focus_area import FocusArea
from src.domain.value_objects.interview_template import InterviewTemplate
from src.infrastructure.documents.interview_template_document import (
    CustomQuestionDocument,
    FocusAreaDocument,
    InterviewTemplateDocument,
)


class InterviewTemplateMapper:
    @staticmethod
    def to_document(template: InterviewTemplate) -> InterviewTemplateDocument:
        return InterviewTemplateDocument(
            mode=ContractAssessmentMode(template.mode.value),
            question_count=template.question_count,
            duration_minutes=template.duration_minutes,
            criteria=[
                FocusAreaDocument(
                    id=focus.id,
                    skill=focus.skill,
                    required=focus.required,
                    weight=focus.weight,
                    expected_level=focus.expected_level,
                    guidance=focus.guidance,
                    what_to_learn=focus.what_to_learn,
                    method=ContractFocusMethod(focus.method.value),
                    strong_signals=list(focus.strong_signals),
                    weak_signals=list(focus.weak_signals),
                    must_cover=list(focus.must_cover),
                    min_evidence=focus.min_evidence,
                    max_questions=focus.max_questions,
                )
                for focus in template.criteria
            ],
            skip=list(template.skip),
            custom_questions=[
                CustomQuestionDocument(
                    focus_id=question.focus_id,
                    text=question.text,
                    reference_answer=question.reference_answer,
                    required=question.required,
                )
                for question in template.custom_questions
            ],
            language=template.language,
            cv_policy=ContractCvPolicy(template.cv_policy.value),
        )

    @staticmethod
    def to_domain(template: TrainingTemplateSnapshot) -> InterviewTemplate:
        return InterviewTemplate(
            mode=AssessmentMode(template.mode.value),
            question_count=template.question_count,
            duration_minutes=template.duration_minutes,
            criteria=tuple(
                FocusArea(
                    id=topic.id,
                    skill=topic.skill,
                    required=topic.required,
                    weight=topic.weight,
                    expected_level=template.level.value,
                    guidance=topic.guidance,
                    what_to_learn=topic.what_to_learn,
                    method=FocusMethod(topic.method.value),
                    strong_signals=tuple(topic.strong_signals),
                    weak_signals=tuple(topic.weak_signals),
                    must_cover=tuple(topic.must_cover),
                    min_evidence=topic.min_evidence,
                    max_questions=topic.max_questions,
                )
                for topic in template.topics
            ),
            skip=tuple(template.skip),
            custom_questions=tuple(
                CustomQuestion(
                    focus_id=question.focus_id,
                    text=question.text,
                    reference_answer=question.reference_answer,
                    required=question.required,
                )
                for question in template.custom_questions
            ),
            language=template.language.value,
            cv_policy=CvPolicy(template.cv_policy.value),
        )

    @staticmethod
    def document_to_domain(template: InterviewTemplateDocument) -> InterviewTemplate:
        return InterviewTemplate(
            mode=AssessmentMode(template.mode.value),
            question_count=template.question_count,
            duration_minutes=template.duration_minutes,
            criteria=tuple(
                FocusArea(
                    id=focus.id,
                    skill=focus.skill,
                    required=focus.required,
                    weight=focus.weight,
                    expected_level=focus.expected_level,
                    guidance=focus.guidance,
                    what_to_learn=focus.what_to_learn,
                    method=FocusMethod(focus.method.value),
                    strong_signals=tuple(focus.strong_signals),
                    weak_signals=tuple(focus.weak_signals),
                    must_cover=tuple(focus.must_cover),
                    min_evidence=focus.min_evidence,
                    max_questions=focus.max_questions,
                )
                for focus in template.criteria
            ),
            skip=tuple(template.skip),
            custom_questions=tuple(
                CustomQuestion(
                    focus_id=question.focus_id,
                    text=question.text,
                    reference_answer=question.reference_answer,
                    required=question.required,
                )
                for question in template.custom_questions
            ),
            language=template.language,
            cv_policy=CvPolicy(template.cv_policy.value),
        )
