from dataclasses import replace
from uuid import UUID

from shared_models.assessment import CvPolicy as ContractCvPolicy
from shared_models.interview import InterviewContext as ContractInterviewContext
from shared_models.interview import InterviewLevel as ContractInterviewLevel
from shared_models.interview import TrainingTemplateSnapshot

from src.domain.enums.cv_policy import CvPolicy
from src.domain.enums.interview_level import InterviewLevel
from src.domain.value_objects.interview_context import InterviewContext
from src.infrastructure.documents.interview_context_document import InterviewContextDocument
from src.infrastructure.mappers.candidate_cv_mapper import CandidateCvMapper
from src.infrastructure.mappers.interview_template_mapper import InterviewTemplateMapper


class InterviewContextMapper:
    @staticmethod
    def to_domain(context: ContractInterviewContext) -> InterviewContext:
        if isinstance(context.template, TrainingTemplateSnapshot):
            template = InterviewTemplateMapper.training_to_domain(context.template)
        else:
            template = InterviewTemplateMapper.to_domain(context.template)
        # The language of the session wins, and the prompts read it from the template.
        template = replace(template, language=context.language)
        return InterviewContext(
            session_id=context.session_id,
            workspace_id=context.workspace_id,
            template=template,
            template_version=context.template_version,
            level=InterviewLevel(context.level.value) if context.level else None,
            cv_policy=CvPolicy(context.cv_policy.value),
            cv=CandidateCvMapper.snapshot_to_domain(context.cv) if context.cv else None,
            language=context.language,
            start_deadline=context.start_deadline,
            locale=context.locale,
        )

    @staticmethod
    def to_model(context: InterviewContext) -> InterviewContextDocument:
        return InterviewContextDocument(
            workspace_id=context.workspace_id,
            template=InterviewTemplateMapper.to_contract(context.template),
            template_version=context.template_version,
            level=ContractInterviewLevel(context.level.value) if context.level else None,
            cv_policy=ContractCvPolicy(context.cv_policy.value),
            cv=CandidateCvMapper.to_snapshot(context.cv) if context.cv else None,
            language=context.language,
            start_deadline=context.start_deadline,
            locale=context.locale,
            source_reference=dict(context.source_reference) if context.source_reference is not None else None,
        )

    @staticmethod
    def model_to_domain(session_id: UUID, document: InterviewContextDocument) -> InterviewContext:
        return InterviewContext(
            session_id=session_id,
            workspace_id=document.workspace_id,
            template=InterviewTemplateMapper.to_domain(document.template),
            template_version=document.template_version,
            level=InterviewLevel(document.level.value) if document.level else None,
            cv_policy=CvPolicy(document.cv_policy.value),
            cv=CandidateCvMapper.snapshot_to_domain(document.cv) if document.cv else None,
            language=document.language,
            start_deadline=document.start_deadline,
            locale=document.locale,
            source_reference=document.source_reference,
        )
