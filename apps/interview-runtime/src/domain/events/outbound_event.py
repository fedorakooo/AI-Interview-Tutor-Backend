from src.domain.events.assessment_completed import AssessmentCompleted
from src.domain.events.core_event import CoreEvent

# TEMP(step-5.12): AssessmentCompleted is the only message of the old path.
OutboundEvent = AssessmentCompleted | CoreEvent
