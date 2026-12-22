from src.domain.events.interview_abandoned import InterviewAbandoned
from src.domain.events.interview_completed import InterviewCompleted
from src.domain.events.interview_failed import InterviewFailed
from src.domain.events.interview_started import InterviewStarted
from src.domain.events.model_usage_recorded import ModelUsageRecorded

CoreEvent = InterviewStarted | InterviewCompleted | InterviewAbandoned | InterviewFailed | ModelUsageRecorded
