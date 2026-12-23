from shared_models.interview import InterviewContext

from platform_core.assessment.domain.scoring import Topic


def get_topics(context: InterviewContext) -> list[Topic]:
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
        for topic in context.template.topics
    ]


def get_reference_answers(context: InterviewContext) -> list[str]:
    return [item.reference_answer for item in context.template.custom_questions if item.reference_answer]
