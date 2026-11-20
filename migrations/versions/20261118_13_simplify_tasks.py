"""Simplify the task workflow and enforce one open task per client.

Revision ID: 20261118_13
Revises: 20261117_12
"""

import re

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect


revision = "20261118_13"
down_revision = "20261117_12"
branch_labels = None
depends_on = None


OPEN_STATUSES = ("active", "new", "planned", "in_progress", "pending_confirmation", "cancel_requested")


def _canonical_phone(value):
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    return digits if 7 <= len(digits) <= 15 else ""


def upgrade():
    bind = op.get_bind()
    columns = {column["name"] for column in inspect(bind).get_columns("tasks")}
    if "evidence" not in columns:
        op.add_column("tasks", sa.Column("evidence", sa.Text(), nullable=False, server_default=""))
    if "closure_reason" not in columns:
        op.add_column("tasks", sa.Column("closure_reason", sa.String(length=50), nullable=False, server_default=""))

    rows = bind.execute(sa.text("SELECT id,phone,phone_normalized FROM tasks")).mappings().all()
    for row in rows:
        normalized = _canonical_phone(row["phone_normalized"] or row["phone"])
        if normalized != (row["phone_normalized"] or ""):
            bind.execute(
                sa.text("UPDATE tasks SET phone_normalized=:phone WHERE id=:id"),
                {"phone": normalized, "id": row["id"]},
            )

    placeholders = ",".join(f"'{status}'" for status in OPEN_STATUSES)
    open_rows = bind.execute(sa.text(
        "SELECT id,phone_normalized,status FROM tasks "
        f"WHERE phone_normalized<>'' AND status IN ({placeholders}) "
        "ORDER BY phone_normalized,created_at DESC,id DESC"
    )).mappings().all()
    kept_by_phone = {}
    for row in open_rows:
        keep_id = kept_by_phone.setdefault(row["phone_normalized"], row["id"])
        if keep_id == row["id"]:
            continue
        bind.execute(sa.text(
            "INSERT INTO task_status_history "
            "(task_id,user_id,actor_name,from_status,to_status,source,comment,related_call_id,created_at) "
            "VALUES (:task_id,NULL,'Система',:from_status,'cancelled','migration_duplicate',:comment,NULL,CURRENT_TIMESTAMP)"
        ), {
            "task_id": row["id"],
            "from_status": row["status"],
            "comment": f"Объединено с открытой задачей #{keep_id} после нормализации номера.",
        })
        bind.execute(sa.text(
            "UPDATE tasks SET status='cancelled',closure_reason='merged_duplicate',"
            "completion_source='migration_duplicate',updated_at=CURRENT_TIMESTAMP WHERE id=:id"
        ), {"id": row["id"]})

    bind.execute(sa.text(
        "UPDATE tasks SET closure_reason=CASE "
        "WHEN completion_source IN ('system_call','historical_cleanup_call') THEN 'contact_occurred' "
        "WHEN completion_source='analyst_completed' THEN 'analyst_completed' "
        "ELSE 'completed' END "
        "WHERE status='done' AND COALESCE(closure_reason,'')=''"
    ))
    bind.execute(sa.text(
        "UPDATE tasks SET closure_reason='cancelled' "
        "WHERE status='cancelled' AND COALESCE(closure_reason,'')=''"
    ))
    bind.execute(sa.text(
        "UPDATE tasks SET evidence=COALESCE((SELECT h.comment FROM task_status_history h "
        "WHERE h.task_id=tasks.id AND h.source IN ('ai_created','ai_obligation_updated','duplicate_updated') "
        "ORDER BY h.created_at DESC,h.id DESC LIMIT 1),'') "
        "WHERE COALESCE(evidence,'')=''"
    ))
    op.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_tasks_one_open_phone ON tasks (phone_normalized) "
        "WHERE phone_normalized<>'' AND status IN "
        "('active','new','planned','in_progress','pending_confirmation','cancel_requested')"
    )


def downgrade():
    bind = op.get_bind()
    op.execute("DROP INDEX IF EXISTS uq_tasks_one_open_phone")
    columns = {column["name"] for column in inspect(bind).get_columns("tasks")}
    removable = [name for name in ("closure_reason", "evidence") if name in columns]
    if not removable:
        return
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("tasks") as batch:
            for name in removable:
                batch.drop_column(name)
    else:
        for name in removable:
            op.drop_column("tasks", name)
