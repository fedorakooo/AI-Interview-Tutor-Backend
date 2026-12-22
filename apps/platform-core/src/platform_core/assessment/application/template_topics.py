from shared_models.interview import InterviewContext, TrainingTemplateSnapshot

from platform_core.assessment.domain.scoring import Topic


def get_topics(context: InterviewContext) -> list[Topic]:
    template = context.template
    # TEMP(step-5.12): only the training template stays, and its topics have the same fields as the criteria.
    topics = template.topics if isinstance(template, TrainingTemplateSnapshot) else template.criteria
    return [
        Topic(
            id=topic.id,
            title=topic.skill,
            required=topic.required,
            weight=topic.weight,
            min_evidence=topic.min_evidence,
            must_cover=tuple(topic.must_cover),
            strong_signals=tuple(topic.strong_signals),
            weak_signals=tuple(topic.weak_signals),
        )
        for topic in topics
    ]


def get_reference_answers(context: InterviewContext) -> list[str]:
    return [item.reference_answer for item in context.template.custom_questions if item.reference_answer]
