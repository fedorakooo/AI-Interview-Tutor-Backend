from shared_models.assessment import AssessmentMode as ContractAssessmentMode
from shared_models.assessment import AssessmentTemplateSnapshot
from shared_models.assessment import CustomQuestion as ContractCustomQuestion
from shared_models.assessment import CvPolicy as ContractCvPolicy
from shared_models.assessment import FocusArea as ContractFocusArea
from shared_models.assessment import FocusMethod as ContractFocusMethod
from shared_models.assessment.contracts import TEMPLATE_SCHEMA_VERSION
from shared_models.interview import TrainingTemplateSnapshot

from src.domain.enums.assessment_mode import AssessmentMode
from src.domain.enums.cv_policy import CvPolicy
from src.domain.enums.focus_method import FocusMethod
from src.domain.value_objects.custom_question import CustomQuestion
from src.domain.value_objects.focus_area import FocusArea
from src.domain.value_objects.interview_template import InterviewTemplate


class InterviewTemplateMapper:
    @staticmethod
    def to_contract(template: InterviewTemplate) -> AssessmentTemplateSnapshot:
        return AssessmentTemplateSnapshot(
            schema_version=TEMPLATE_SCHEMA_VERSION,
            mode=ContractAssessmentMode(template.mode.value),
            question_count=template.question_count,
            duration_minutes=template.duration_minutes,
            attempt_limit=template.attempt_limit,
            criteria=[
                ContractFocusArea(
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
            brief=template.brief,
            skip=list(template.skip),
            red_flags=list(template.red_flags),
            custom_questions=[
                ContractCustomQuestion(
                    focus_id=question.focus_id,
                    text=question.text,
                    reference_answer=question.reference_answer,
                    required=question.required,
                )
                for question in template.custom_questions
            ],
            language=template.language,
            candidate_feedback=template.candidate_feedback,
            cv_policy=ContractCvPolicy(template.cv_policy.value),
        )

    # TEMP(step-5.12): the domain and the journal still have the fields of the hiring template, so they get the values
    # that switch these fields off.
    @staticmethod
    def training_to_domain(template: TrainingTemplateSnapshot) -> InterviewTemplate:
        return InterviewTemplate(
            mode=AssessmentMode(template.mode.value),
            question_count=template.question_count,
            duration_minutes=template.duration_minutes,
            attempt_limit=1,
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
    def to_domain(template: AssessmentTemplateSnapshot) -> InterviewTemplate:
        return InterviewTemplate(
            mode=AssessmentMode(template.mode.value),
            question_count=template.question_count,
            duration_minutes=template.duration_minutes,
            attempt_limit=template.attempt_limit,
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
            brief=template.brief,
            skip=tuple(template.skip),
            red_flags=tuple(template.red_flags),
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
            candidate_feedback=template.candidate_feedback,
            cv_policy=CvPolicy(template.cv_policy.value),
        )
