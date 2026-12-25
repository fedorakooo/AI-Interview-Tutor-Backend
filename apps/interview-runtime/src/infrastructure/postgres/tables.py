from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    MetaData,
    SmallInteger,
    String,
    Table,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB

SCHEMA = "interview"

metadata = MetaData(schema=SCHEMA)

# One row per session that a client has opened. Every write of the journal locks it, so the writes of a session never
# overlap.
sessions = Table(
    "sessions",
    metadata,
    Column("session_id", Uuid, primary_key=True),
    # Empty for the sessions of the old path.
    Column("workspace_id", Uuid),
    # Grows with every new connection, so that a write of a replaced connection can be refused.
    Column("connection_epoch", BigInteger, nullable=False, server_default=text("0")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    # The row outlives its data, so that a late write or a new connection cannot bring the session back.
    Column("erased_at", DateTime(timezone=True)),
    # These tell the state of a session without its journal. The writes of the journal keep them up to date.
    Column("first_answer_at", DateTime(timezone=True)),
    Column("finished_at", DateTime(timezone=True)),
    # The failed attempts to reply since the last message of the interviewer.
    Column("reply_failures", Integer, nullable=False, server_default=text("0")),
    Column("failing_since", DateTime(timezone=True)),
    Index(
        "ix_sessions_open_updated_at",
        "updated_at",
        postgresql_where=text("first_answer_at IS NOT NULL AND finished_at IS NULL AND workspace_id IS NOT NULL"),
    ),
)

session_events = Table(
    "session_events",
    metadata,
    Column(
        "session_id",
        Uuid,
        ForeignKey(f"{SCHEMA}.sessions.session_id", name="fk_session_events_session_id_sessions"),
        primary_key=True,
    ),
    Column("seq", Integer, primary_key=True),
    Column("event_id", Uuid, nullable=False),
    Column("event_type", String(64), nullable=False),
    Column("schema_version", SmallInteger, nullable=False),
    Column("payload", JSONB, nullable=False),
    Column("occurred_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("event_id", name="uq_session_events_event_id"),
    CheckConstraint("seq >= 1", name="ck_session_events_seq"),
)

# Holds every kind of message that the Runtime sends. It has the same columns as the outbox of Platform Core, without
# those for secrets.
outbox_messages = Table(
    "outbox_messages",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("message_id", Uuid, nullable=False),
    Column("message_type", String(96), nullable=False),
    # The default exchange has an empty name and delivers to the queue that is named in the routing key.
    Column("exchange", String(128), nullable=False),
    Column("routing_key", String(255), nullable=False),
    Column("body", JSONB, nullable=False),
    Column("attempts", Integer, nullable=False, server_default=text("0")),
    Column("last_error", String(128)),
    Column("next_attempt_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("published_at", DateTime(timezone=True)),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    UniqueConstraint("exchange", "routing_key", "message_id", name="uq_outbox_messages_destination_message"),
    Index("ix_outbox_messages_pending", "id", postgresql_where=text("published_at IS NULL")),
    Index("ix_outbox_messages_published_at", "published_at", postgresql_where=text("published_at IS NOT NULL")),
)

# TEMP(step-5.12): reports, reviews and feedback of the old path.
assessments = Table(
    "assessments",
    metadata,
    Column("session_id", Uuid, primary_key=True),
    Column("payload", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

# TEMP(step-5.12): Only the legacy hiring flow stores review entries in Runtime.
assessment_reviews = Table(
    "assessment_reviews",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("review_id", Uuid, nullable=False),
    Column("session_id", Uuid, nullable=False),
    Column("focus_id", String(64), nullable=False),
    Column("payload", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("review_id", name="uq_assessment_reviews_review_id"),
    Index("ix_assessment_reviews_session_id_created_at", "session_id", "created_at"),
)

# TEMP(step-5.12): Only the legacy hiring flow stores feedback in Runtime.
feedback = Table(
    "feedback",
    metadata,
    Column("session_id", Uuid, primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("payload", JSONB, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)
