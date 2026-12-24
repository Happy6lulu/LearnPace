"""Versioned context summaries and independent learning checkpoints."""
import sqlalchemy as sa
from . import schema_v8 as previous
from .schema_v1 import c, pk, fk
metadata = sa.MetaData(naming_convention=previous.metadata.naming_convention)
for table in previous.metadata.tables.values():
    table.to_metadata(metadata)
for name, value in vars(previous).copy().items():
    if isinstance(value, sa.Table):
        globals()[name] = metadata.tables[value.name]
context_summaries.append_column(c('version', sa.Integer, nullable=False, server_default='1'))
learning_checkpoints = sa.Table('learning_checkpoints', metadata, pk(),
    fk('learner_id','learners.id'), fk('conversation_id','conversations.id'),
    c('state',sa.JSON,nullable=False), c('created_ms',sa.BigInteger,nullable=False),
    mysql_engine='InnoDB',mysql_charset='utf8mb4')
NEW_TABLES = [learning_checkpoints]
