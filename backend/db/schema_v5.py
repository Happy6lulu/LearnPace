"""Frozen additions: user-paced learning workflow checkpoints and execution leases."""
import sqlalchemy as sa
from . import schema_v4 as previous
from .schema_v1 import ID,c,pk,fk
metadata=sa.MetaData(naming_convention=previous.metadata.naming_convention)
for table in previous.metadata.tables.values():table.to_metadata(metadata)
for name,value in vars(previous).copy().items():
    if isinstance(value,sa.Table):globals()[name]=metadata.tables[value.name]

learning_flows=sa.Table('learning_flows',metadata,pk(),fk('learner_id','learners.id'),
    fk('conversation_id','conversations.id'),c('state',sa.JSON),
    c('lease_token',ID),c('lease_until_ms',sa.BigInteger),c('updated_ms',sa.BigInteger,nullable=False),
    sa.UniqueConstraint('conversation_id'),mysql_engine='InnoDB',mysql_charset='utf8mb4')
NEW_TABLES=[learning_flows]
