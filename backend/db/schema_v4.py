"""Frozen schema for durable role runs and immutable pre-answer rubrics."""
import sqlalchemy as sa
from . import schema_v3 as previous
from .schema_v1 import ID,TEXT,c,pk,fk
metadata=sa.MetaData(naming_convention=previous.metadata.naming_convention)
for table in previous.metadata.tables.values():table.to_metadata(metadata)
for name,value in vars(previous).copy().items():
    if isinstance(value,sa.Table):globals()[name]=metadata.tables[value.name]

def table(name,*columns):return sa.Table(name,metadata,*columns,mysql_engine='InnoDB',mysql_charset='utf8mb4')
agent_runs=table('agent_runs',pk(),fk('learner_id','learners.id'),fk('conversation_id','conversations.id'),
    c('parent_id',ID),c('role',sa.String(30),nullable=False),c('status',sa.String(30),nullable=False),
    c('request_hash',sa.String(64),nullable=False),c('model',sa.String(100),nullable=False),c('prompt_version',sa.String(60),nullable=False),
    c('input',sa.JSON,nullable=False),c('result',sa.JSON),c('trace',sa.JSON),c('error',TEXT),
    c('lease_token',sa.String(64)),c('lease_until_ms',sa.BigInteger),c('created_ms',sa.BigInteger,nullable=False),c('updated_ms',sa.BigInteger,nullable=False))
sa.Index('ix_agent_runs_conversation',agent_runs.c.learner_id,agent_runs.c.conversation_id,agent_runs.c.created_ms)
agent_checks=table('agent_checks',pk(),fk('learner_id','learners.id'),fk('conversation_id','conversations.id'),
    c('topic_id',sa.String(200),nullable=False),c('source_hash',sa.String(64),nullable=False),
    c('question',TEXT,nullable=False),c('criteria',sa.JSON,nullable=False),c('source_quote',TEXT,nullable=False),
    c('hinted',sa.Boolean,nullable=False),c('status',sa.String(30),nullable=False),c('answer_hash',sa.String(64)),
    c('answer',TEXT),c('result',sa.JSON),c('lease_token',sa.String(64)),c('lease_until_ms',sa.BigInteger),
    c('created_ms',sa.BigInteger,nullable=False),c('updated_ms',sa.BigInteger,nullable=False))
NEW_TABLES=[agent_runs,agent_checks]
