from src.application.dtos.hint_message import HintMessage
from src.application.dtos.message_completed import MessageCompleted
from src.application.dtos.message_delta import MessageDelta
from src.application.dtos.session_finished import SessionFinished
from src.application.dtos.transcript_entry import TranscriptEntry

SessionOutput = MessageDelta | MessageCompleted | TranscriptEntry | HintMessage | SessionFinished
