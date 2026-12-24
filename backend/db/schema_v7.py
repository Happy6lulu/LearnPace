"""Persistent per-learner semantic vectors; original records remain authoritative."""
import sqlalchemy as sa
from . import schema_v6 as previous
from .schema_v1 import ID,c,pk,fk
metadata=sa.MetaData(naming_convention=previous.metadata.naming_convention)
for table in previous.metadata.tables.values():table.to_metadata(metadata)
for name,value in vars(previous).copy().items():
    if isinstance(value,sa.Table):globals()[name]=metadata.tables[value.name]
semantic_vectors=sa.Table('semantic_vectors',metadata,pk(),fk('learner_id','learners.id'),
    c('kind',sa.String(30),nullable=False),c('entity_id',ID,nullable=False),
    c('part',sa.Integer,nullable=False),c('digest',sa.String(64),nullable=False),
    c('model',sa.String(100),nullable=False),c('vector',sa.LargeBinary(length=8192),nullable=False),
    mysql_engine='InnoDB',mysql_charset='utf8mb4')
sa.Index('ix_semantic_vectors_scope',semantic_vectors.c.learner_id,semantic_vectors.c.kind,semantic_vectors.c.entity_id)
NEW_TABLES=[semantic_vectors]
