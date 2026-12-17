"""Offline review queue prototype. Only opaque comment references are stored."""
from services.streaming.irony_policy import sampled


def enqueue(db, item, *, rate=0.0, seed=42):
    source, rid, revision = (item[k] for k in ("source", "id", "revision"))
    if not sampled(source, rid, revision, rate=rate, seed=seed):
        return 0
    with db:
        db.execute("""CREATE TABLE IF NOT EXISTS irony_audit (
            source TEXT NOT NULL, comment_id TEXT NOT NULL, revision INTEGER NOT NULL,
            probability REAL NOT NULL, model_version TEXT NOT NULL,
            reason TEXT NOT NULL, reviewed INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (source, comment_id, revision)
        )""")
        return db.execute("""INSERT INTO irony_audit
            (source, comment_id, revision, probability, model_version, reason)
            VALUES (?, ?, ?, ?, ?, 'random_audit')
            ON CONFLICT (source, comment_id, revision) DO NOTHING""",
                          (source, rid, revision, rate, item["model_version"])).rowcount


def resolve(db, source, comment_id, revision, *, current_revision):
    if revision != current_revision:
        return False
    with db:
        return bool(db.execute("""UPDATE irony_audit SET reviewed = 1
            WHERE source = ? AND comment_id = ? AND revision = ? AND reviewed = 0
              AND revision = (SELECT max(revision) FROM irony_audit WHERE source = ? AND comment_id = ?)
        """, (source, comment_id, revision, source, comment_id)).rowcount)
