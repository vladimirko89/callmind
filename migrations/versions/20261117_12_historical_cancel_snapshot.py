"""Preserve historical report id after cancel/delete.

Revision ID: 20261117_12
Revises: 20261117_11
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect


revision = "20261117_12"
down_revision = "20261117_11"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    columns = {column["name"] for column in inspect(bind).get_columns("historical_report_orders")}
    if "report_id_snapshot" not in columns:
        op.add_column(
            "historical_report_orders",
            sa.Column("report_id_snapshot", sa.BigInteger(), nullable=False, server_default="0"),
        )
    op.execute(
        "UPDATE historical_report_orders "
        "SET report_id_snapshot=COALESCE(report_id,0) "
        "WHERE report_id_snapshot IS NULL OR report_id_snapshot=0"
    )
    indexes = {index["name"] for index in inspect(bind).get_indexes("historical_report_orders")}
    if "ix_historical_report_orders_report_snapshot" not in indexes:
        op.create_index(
            "ix_historical_report_orders_report_snapshot",
            "historical_report_orders",
            ["report_id_snapshot"],
            unique=False,
        )


def downgrade():
    bind = op.get_bind()
    columns = {column["name"] for column in inspect(bind).get_columns("historical_report_orders")}
    if "report_id_snapshot" not in columns:
        return
    detached = int(
        bind.exec_driver_sql(
            "SELECT COUNT(*) FROM historical_report_orders "
            "WHERE report_id IS NULL AND report_id_snapshot<>0"
        ).scalar_one()
        or 0
    )
    if detached:
        raise RuntimeError(
            "Downgrade 20261117_12 запрещён: существуют удалённые исторические отчёты, "
            "номер которых хранится только в report_id_snapshot."
        )
    indexes = {index["name"] for index in inspect(bind).get_indexes("historical_report_orders")}
    if "ix_historical_report_orders_report_snapshot" in indexes:
        op.drop_index("ix_historical_report_orders_report_snapshot", table_name="historical_report_orders")
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("historical_report_orders") as batch:
            batch.drop_column("report_id_snapshot")
    else:
        op.drop_column("historical_report_orders", "report_id_snapshot")
