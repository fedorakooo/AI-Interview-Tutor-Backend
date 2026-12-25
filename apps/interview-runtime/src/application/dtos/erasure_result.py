from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True)
class ErasureResult:
    session_id: UUID
    # The number of the deleted rows by their kind.
    deleted: dict[str, int]
