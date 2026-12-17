from src.application.dtos.hint_message import HintMessage
from src.application.dtos.session_finished import SessionFinished
from src.application.dtos.transcript_entry import TranscriptEntry

SessionEntry = TranscriptEntry | HintMessage | SessionFinished
