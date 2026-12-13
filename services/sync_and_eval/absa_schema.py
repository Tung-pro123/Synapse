"""ABSA migration statements shared by the dashboard and offline retraining."""

ABSA_COLUMN_DEFINITIONS = (
    ("human_verified", "INTEGER NOT NULL DEFAULT 0"),
    ("reviewed_by", "TEXT"),
    ("reviewed_at", "TEXT"),
    ("initial_routing", "TEXT NOT NULL DEFAULT ''"),
    ("router_score", "REAL"),
    ("local_pred_json", "TEXT"),
    ("teacher_pred_json", "TEXT"),
    ("disagreement", "INTEGER NOT NULL DEFAULT 0"),
    ("consumed_by_run_id", "TEXT"),
)
ABSA_BATCH_INDEX_SQL = (
    "CREATE INDEX IF NOT EXISTS idx_comment_absa_al_batch "
    "ON comment_sentiment_analyses(consumed_by_run_id, human_verified, routing, status)"
)


def absa_migration_statements(existing_columns: set[str]) -> list[str]:
    """Add missing ABSA columns, then create the index that depends on them."""
    if not existing_columns:
        return []
    statements = [
        f"ALTER TABLE comment_sentiment_analyses ADD COLUMN {name} {definition}"
        for name, definition in ABSA_COLUMN_DEFINITIONS
        if name not in existing_columns
    ]
    statements.append(ABSA_BATCH_INDEX_SQL)
    return statements
