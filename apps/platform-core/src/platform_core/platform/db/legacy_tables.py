# TEMP(step-5.12): tables of this database whose ORM models still live in user-management-service.
# Autogenerate ignores them. When a module moves to Core, remove its tables here in the same change.
LEGACY_TABLES = frozenset(
    {
        "admin_audit_logs",
        "assessment_cv_uploads",
        "assessment_outbox",
        "assessment_templates",
        "audit_log",
        "candidate_attempts",
        "candidate_invitations",
        "human_decision_history",
        "human_decisions",
        "notification_preferences",
        "organization_members",
        "organizations",
        "processed_events",
        "referral_codes",
        "user_cv_uploads",
        "users",
        "vacancies",
    }
)
