"""Frozen additions for auditable estimates, learning records and bounded summaries."""
import sqlalchemy as sa
from . import schema_v5 as previous
from .schema_v1 import ID,TEXT,c,pk,fk
metadata=sa.MetaData(naming_convention=previous.metadata.naming_convention)
for table in previous.metadata.tables.values():table.to_metadata(metadata)
for name,value in vars(previous).copy().items():
    if isinstance(value,sa.Table):globals()[name]=metadata.tables[value.name]
def table(name,*columns):return sa.Table(name,metadata,*columns,mysql_engine='InnoDB',mysql_charset='utf8mb4')

duration_forecasts=table('duration_forecasts',pk(),fk('learner_id','learners.id'),fk('conversation_id','conversations.id'),
    c('result',sa.JSON,nullable=False),c('created_ms',sa.BigInteger,nullable=False))
learning_records=table('learning_records',pk(),fk('learner_id','learners.id'),fk('conversation_id','conversations.id'),
    fk('check_id','agent_checks.id'),c('topic_id',sa.String(200),nullable=False),c('goal',TEXT,nullable=False),
    c('topic',sa.String(1000),nullable=False),c('task_kind',sa.String(30),nullable=False),c('specification',sa.JSON),
    c('difficulty',sa.String(30)),c('elapsed_seconds',sa.Double),c('effective_seconds',sa.Double),
    c('elapsed_duration',sa.Double),c('effective_duration',sa.Double),c('timing_basis',sa.String(60)),
    c('timing_valid',sa.Boolean,nullable=False),c('completed',sa.Boolean,nullable=False),c('eligible',sa.Boolean,nullable=False),
    c('disputed',sa.Boolean,nullable=False),c('answer',TEXT,nullable=False),c('assessment',sa.JSON,nullable=False),
    c('created_ms',sa.BigInteger,nullable=False),sa.UniqueConstraint('check_id'))
sa.Index('ix_learning_records_history',learning_records.c.learner_id,learning_records.c.eligible,learning_records.c.created_ms)
context_summaries=table('context_summaries',pk(),fk('learner_id','learners.id'),fk('conversation_id','conversations.id'),
    c('covered_from',sa.Integer,nullable=False),c('covered_through',sa.Integer,nullable=False),
    c('source_digest',sa.String(64),nullable=False),c('content',sa.JSON,nullable=False),c('updated_ms',sa.BigInteger,nullable=False),
    sa.UniqueConstraint('conversation_id'))
NEW_TABLES=[duration_forecasts,learning_records,context_summaries]
