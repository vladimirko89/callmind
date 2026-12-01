"""Add independent microphone points, recordings and processing queue.

Revision ID: 20261201_22
Revises: 20261126_21
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect, text


revision='20261201_22'
down_revision='20261126_21'
branch_labels=None
depends_on=None


def upgrade():
    bind=op.get_bind(); tables=set(inspect(bind).get_table_names())
    if 'microphone_points' not in tables:
        op.create_table('microphone_points',
            sa.Column('id',sa.Integer(),primary_key=True),
            sa.Column('name',sa.String(160),nullable=False,unique=True),
            sa.Column('active',sa.Boolean(),nullable=False,server_default=sa.true()),
            sa.Column('activation_hash',sa.String(64),nullable=False,server_default=''),
            sa.Column('activation_expires_at',sa.DateTime(),nullable=True),
            sa.Column('token_id',sa.String(32),nullable=True,unique=True),
            sa.Column('token_hash',sa.String(64),nullable=False,server_default=''),
            sa.Column('device_id',sa.String(160),nullable=False,server_default=''),
            sa.Column('app_version',sa.String(40),nullable=False,server_default=''),
            sa.Column('last_seen_at',sa.DateTime(),nullable=True),
            sa.Column('created_at',sa.DateTime(),nullable=False),
            sa.Column('updated_at',sa.DateTime(),nullable=False))
        op.create_index('ix_microphone_points_active','microphone_points',['active'])
        op.create_index('ix_microphone_points_activation_hash','microphone_points',['activation_hash'])
        op.create_index('ix_microphone_points_token_id','microphone_points',['token_id'],unique=True)
        op.create_index('ix_microphone_points_last_seen_at','microphone_points',['last_seen_at'])
        op.create_index('ix_microphone_points_created_at','microphone_points',['created_at'])
    if 'microphone_recordings' not in tables:
        op.create_table('microphone_recordings',
            sa.Column('id',sa.Integer(),primary_key=True),
            sa.Column('point_id',sa.Integer(),sa.ForeignKey('microphone_points.id',ondelete='RESTRICT'),nullable=False),
            sa.Column('external_id',sa.String(160),nullable=False),
            sa.Column('started_at',sa.DateTime(),nullable=False),
            sa.Column('duration',sa.Integer(),nullable=False,server_default='0'),
            sa.Column('audio_path',sa.String(500),nullable=False,server_default=''),
            sa.Column('audio_size_bytes',sa.BigInteger(),nullable=False,server_default='0'),
            sa.Column('transcript',sa.Text(),nullable=False,server_default=''),
            sa.Column('segments_json',sa.Text(),nullable=False,server_default='[]'),
            sa.Column('summary',sa.Text(),nullable=False,server_default=''),
            sa.Column('topic',sa.String(200),nullable=False,server_default=''),
            sa.Column('sentiment',sa.String(30),nullable=False,server_default='neutral'),
            sa.Column('analysis_json',sa.Text(),nullable=False,server_default='{}'),
            sa.Column('status',sa.String(30),nullable=False,server_default='queued'),
            sa.Column('progress',sa.Integer(),nullable=False,server_default='0'),
            sa.Column('stage',sa.String(240),nullable=False,server_default='В очереди'),
            sa.Column('error',sa.Text(),nullable=False,server_default=''),
            sa.Column('transcript_characters',sa.Integer(),nullable=False,server_default='0'),
            sa.Column('analyzed_characters',sa.Integer(),nullable=False,server_default='0'),
            sa.Column('billable_characters',sa.Integer(),nullable=False,server_default='0'),
            sa.Column('price_per_1000_characters',sa.Numeric(14,6),nullable=False,server_default='0'),
            sa.Column('charged_amount',sa.Numeric(14,6),nullable=False,server_default='0'),
            sa.Column('billing_status',sa.String(30),nullable=False,server_default='pending'),
            sa.Column('created_at',sa.DateTime(),nullable=False),
            sa.Column('updated_at',sa.DateTime(),nullable=False),
            sa.Column('processed_at',sa.DateTime(),nullable=True),
            sa.UniqueConstraint('point_id','external_id',name='uq_microphone_recordings_point_external'))
        for name,columns in (
            ('ix_microphone_recordings_point_id',['point_id']),('ix_microphone_recordings_external_id',['external_id']),
            ('ix_microphone_recordings_started_at',['started_at']),('ix_microphone_recordings_status',['status']),
            ('ix_microphone_recordings_billing_status',['billing_status']),('ix_microphone_recordings_created_at',['created_at']),
            ('ix_microphone_recordings_updated_at',['updated_at'])):
            op.create_index(name,'microphone_recordings',columns)
    if 'microphone_processing_jobs' not in tables:
        op.create_table('microphone_processing_jobs',
            sa.Column('id',sa.Integer(),primary_key=True),
            sa.Column('recording_id',sa.Integer(),sa.ForeignKey('microphone_recordings.id',ondelete='CASCADE'),nullable=False,unique=True),
            sa.Column('status',sa.String(30),nullable=False,server_default='queued'),
            sa.Column('attempts',sa.Integer(),nullable=False,server_default='0'),
            sa.Column('available_at',sa.DateTime(),nullable=False),
            sa.Column('created_at',sa.DateTime(),nullable=False),
            sa.Column('updated_at',sa.DateTime(),nullable=False),
            sa.Column('last_error',sa.Text(),nullable=False,server_default=''))
        op.create_index('ix_microphone_processing_jobs_recording_id','microphone_processing_jobs',['recording_id'],unique=True)
        op.create_index('ix_microphone_processing_jobs_status','microphone_processing_jobs',['status'])
        op.create_index('ix_microphone_processing_jobs_available_at','microphone_processing_jobs',['available_at'])
    bind.execute(text("INSERT INTO settings(key,value) SELECT 'microphone_price_per_1000_characters','0' WHERE NOT EXISTS (SELECT 1 FROM settings WHERE key='microphone_price_per_1000_characters')"))


def downgrade():
    bind=op.get_bind(); tables=set(inspect(bind).get_table_names())
    for table in ('microphone_processing_jobs','microphone_recordings','microphone_points'):
        if table in tables: op.drop_table(table)
    bind.execute(text("DELETE FROM settings WHERE key='microphone_price_per_1000_characters'"))

