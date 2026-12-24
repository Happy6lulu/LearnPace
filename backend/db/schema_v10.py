"""Isolated evaluation campaign ledger."""
import sqlalchemy as sa
from . import schema_v9 as previous
from .schema_v1 import ID,c,pk
metadata=sa.MetaData(naming_convention=previous.metadata.naming_convention)
for table in previous.metadata.tables.values():table.to_metadata(metadata)
for name,value in vars(previous).copy().items():
    if isinstance(value,sa.Table):globals()[name]=metadata.tables[value.name]
eval_runs=sa.Table('eval_runs',metadata,pk(),c('config',sa.JSON,nullable=False),c('status',sa.String(24),nullable=False),c('created_ms',sa.BigInteger,nullable=False),mysql_engine='InnoDB',mysql_charset='utf8mb4')
eval_cases=sa.Table('eval_cases',metadata,pk(),c('run_id',ID,sa.ForeignKey('eval_runs.id'),nullable=False),c('case_id',sa.String(40),nullable=False),c('ordinal',sa.Integer,nullable=False),c('status',sa.String(24),nullable=False),c('context',sa.JSON),c('result',sa.JSON),sa.UniqueConstraint('run_id','case_id'),mysql_engine='InnoDB',mysql_charset='utf8mb4')
eval_calls=sa.Table('eval_calls',metadata,pk(),c('run_id',ID,sa.ForeignKey('eval_runs.id'),nullable=False),c('case_id',sa.String(40),nullable=False),c('attempt',sa.Integer,nullable=False),c('status',sa.String(24),nullable=False),c('reserved_usd',sa.Float,nullable=False),c('actual_usd',sa.Float),c('response',sa.JSON),c('payload_hash',sa.String(64),nullable=False),c('trace_id',sa.String(64)),sa.UniqueConstraint('run_id','case_id','attempt'),mysql_engine='InnoDB',mysql_charset='utf8mb4')
NEW_TABLES=[eval_runs,eval_cases,eval_calls]
