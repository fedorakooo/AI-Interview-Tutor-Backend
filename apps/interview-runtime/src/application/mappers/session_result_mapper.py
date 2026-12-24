from contracts.assessment import SessionResultView

from src.domain.entities.session_state import SessionState


class SessionResultMapper:
    @staticmethod
    def to_view(state: SessionState) -> SessionResultView:
        return SessionResultView.model_validate(
            {
                "session_id": state.session_id,
                "template_version": state.template_version,
                "messages": [
                    {"seq": seq, "role": message.role, "text": message.text, "is_skipped": message.is_skipped}
                    for seq, message in sorted(state.messages.items())
                ],
                "evidence": [
                    {
                        "focus_id": item.focus_id,
                        "question_seq": item.question_seq,
                        "answer_seq": item.answer_seq,
                        "level": item.level.value,
                        "matched_signals": item.matched_signals,
                        "quotes": [
                            {"event_seq": quote.event_seq, "start": quote.start, "end": quote.end, "text": quote.text}
                            for quote in item.quotes
                        ],
                        "reasoning": item.reasoning,
                        "is_assisted": item.is_assisted,
                        "is_side": state.is_side_evidence(item),
                    }
                    for item in state.evidence
                ],
                "coverage": [
                    {"focus_id": item.focus_id, "covered_must_cover": item.covered_must_cover}
                    for item in state.coverage.values()
                ],
            }
        )
