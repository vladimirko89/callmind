"""Group microphone fragments into conversations and analyze once.

Revision ID: 20261201_23
Revises: 20261201_22
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect, text


revision='20261201_23'
down_revision='20261201_22'
branch_labels=None
depends_on=None


def _index_names(bind,table):
    return {row['name'] for row in inspect(bind).get_indexes(table)}


def upgrade():
    bind=op.get_bind(); inspector=inspect(bind); tables=set(inspector.get_table_names())
    if 'microphone_conversations' not in tables:
        op.create_table('microphone_conversations',
            sa.Column('id',sa.Integer(),primary_key=True),
            sa.Column('point_id',sa.Integer(),sa.ForeignKey('microphone_points.id',ondelete='RESTRICT'),nullable=False),
            sa.Column('started_at',sa.DateTime(),nullable=False),
            sa.Column('ended_at',sa.DateTime(),nullable=False),
            sa.Column('duration',sa.Integer(),nullable=False,server_default='0'),
            sa.Column('fragment_count',sa.Integer(),nullable=False,server_default='0'),
            sa.Column('transcript',sa.Text(),nullable=False,server_default=''),
            sa.Column('segments_json',sa.Text(),nullable=False,server_default='[]'),
            sa.Column('summary',sa.Text(),nullable=False,server_default=''),
            sa.Column('topic',sa.String(200),nullable=False,server_default=''),
            sa.Column('sentiment',sa.String(30),nullable=False,server_default='neutral'),
            sa.Column('analysis_json',sa.Text(),nullable=False,server_default='{}'),
            sa.Column('status',sa.String(30),nullable=False,server_default='collecting'),
            sa.Column('progress',sa.Integer(),nullable=False,server_default='0'),
            sa.Column('stage',sa.String(240),nullable=False,server_default='Собираем фрагменты'),
            sa.Column('error',sa.Text(),nullable=False,server_default=''),
            sa.Column('transcript_characters',sa.Integer(),nullable=False,server_default='0'),
            sa.Column('analyzed_characters',sa.Integer(),nullable=False,server_default='0'),
            sa.Column('billable_characters',sa.Integer(),nullable=False,server_default='0'),
            sa.Column('price_per_1000_characters',sa.Numeric(14,6),nullable=False,server_default='0'),
            sa.Column('charged_amount',sa.Numeric(14,6),nullable=False,server_default='0'),
            sa.Column('billing_status',sa.String(30),nullable=False,server_default='pending'),
            sa.Column('created_at',sa.DateTime(),nullable=False),
            sa.Column('updated_at',sa.DateTime(),nullable=False),
            sa.Column('processed_at',sa.DateTime(),nullable=True))
        for name,columns in (
            ('ix_microphone_conversations_point_id',['point_id']),('ix_microphone_conversations_started_at',['started_at']),
            ('ix_microphone_conversations_ended_at',['ended_at']),('ix_microphone_conversations_status',['status']),
            ('ix_microphone_conversations_billing_status',['billing_status']),('ix_microphone_conversations_created_at',['created_at']),
            ('ix_microphone_conversations_updated_at',['updated_at'])):
            op.create_index(name,'microphone_conversations',columns)
        tables.add('microphone_conversations')
    recording_columns={column['name'] for column in inspect(bind).get_columns('microphone_recordings')}
    if 'conversation_id' not in recording_columns:
        op.add_column('microphone_recordings',sa.Column('conversation_id',sa.Integer(),nullable=True))
        if bind.dialect.name!='sqlite':
            op.create_foreign_key('fk_microphone_recordings_conversation_id','microphone_recordings','microphone_conversations',['conversation_id'],['id'],ondelete='CASCADE')
    if 'ix_microphone_recordings_conversation_id' not in _index_names(bind,'microphone_recordings'):
        op.create_index('ix_microphone_recordings_conversation_id','microphone_recordings',['conversation_id'])
    if 'microphone_conversation_jobs' not in tables:
        op.create_table('microphone_conversation_jobs',
            sa.Column('id',sa.Integer(),primary_key=True),
            sa.Column('conversation_id',sa.Integer(),sa.ForeignKey('microphone_conversations.id',ondelete='CASCADE'),nullable=False,unique=True),
            sa.Column('status',sa.String(30),nullable=False,server_default='queued'),
            sa.Column('attempts',sa.Integer(),nullable=False,server_default='0'),
            sa.Column('available_at',sa.DateTime(),nullable=False),
            sa.Column('created_at',sa.DateTime(),nullable=False),
            sa.Column('updated_at',sa.DateTime(),nullable=False),
            sa.Column('last_error',sa.Text(),nullable=False,server_default=''))
        op.create_index('ix_microphone_conversation_jobs_conversation_id','microphone_conversation_jobs',['conversation_id'],unique=True)
        op.create_index('ix_microphone_conversation_jobs_status','microphone_conversation_jobs',['status'])
        op.create_index('ix_microphone_conversation_jobs_available_at','microphone_conversation_jobs',['available_at'])
    for key,value in (
        ('microphones_enabled','1'),('microphone_conversation_gap_seconds','20'),('microphone_speech_end_silence_seconds','4')):
        bind.execute(text("INSERT INTO settings(key,value) SELECT :key,:value WHERE NOT EXISTS (SELECT 1 FROM settings WHERE key=:key)"),{'key':key,'value':value})


def downgrade():
    bind=op.get_bind(); tables=set(inspect(bind).get_table_names())
    if 'microphone_conversation_jobs' in tables: op.drop_table('microphone_conversation_jobs')
    columns={column['name'] for column in inspect(bind).get_columns('microphone_recordings')}
    if 'conversation_id' in columns:
        if 'ix_microphone_recordings_conversation_id' in _index_names(bind,'microphone_recordings'):
            op.drop_index('ix_microphone_recordings_conversation_id',table_name='microphone_recordings')
        if bind.dialect.name!='sqlite':
            foreign_keys={fk.get('name') for fk in inspect(bind).get_foreign_keys('microphone_recordings')}
            if 'fk_microphone_recordings_conversation_id' in foreign_keys:
                op.drop_constraint('fk_microphone_recordings_conversation_id','microphone_recordings',type_='foreignkey')
        with op.batch_alter_table('microphone_recordings') as batch:
            batch.drop_column('conversation_id')
    if 'microphone_conversations' in tables: op.drop_table('microphone_conversations')
    bind.execute(text("DELETE FROM settings WHERE key IN ('microphones_enabled','microphone_conversation_gap_seconds','microphone_speech_end_silence_seconds')"))

