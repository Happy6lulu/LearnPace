"""Diagnostic traces; no foreign keys so logging never creates business entities."""
import sqlalchemy as sa
from . import schema_v7 as previous
from .schema_v1 import ID, c, pk

metadata = sa.MetaData(naming_convention=previous.metadata.naming_convention)
for table in previous.metadata.tables.values():
    table.to_metadata(metadata)
for name, value in vars(previous).copy().items():
    if isinstance(value, sa.Table):
        globals()[name] = metadata.tables[value.name]

agent_traces = sa.Table('agent_traces', metadata, pk(), c('learner_id', ID, nullable=False),
    c('conversation_id', ID), c('started_ms', sa.BigInteger, nullable=False),
    c('ended_ms', sa.BigInteger), c('status', sa.String(30), nullable=False),
    c('data', sa.JSON, nullable=False), mysql_engine='InnoDB', mysql_charset='utf8mb4')
sa.Index('ix_agent_traces_owner_time', agent_traces.c.learner_id, agent_traces.c.started_ms)
NEW_TABLES = [agent_traces]
