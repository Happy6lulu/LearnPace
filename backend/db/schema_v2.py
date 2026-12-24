"""Frozen additions for migration 0002; v1 tables are copied, never mutated."""
import sqlalchemy as sa
from . import schema_v1 as v1

metadata = sa.MetaData(naming_convention=v1.metadata.naming_convention)
for name, value in vars(v1).items():
    if isinstance(value, sa.Table): globals()[name] = value.to_metadata(metadata)
ID, TEXT = v1.ID, v1.TEXT
c, pk, fk = v1.c, v1.pk, v1.fk

def table(name,*columns):
    return sa.Table(name,metadata,*columns,mysql_engine='InnoDB',mysql_charset='utf8mb4')

versions = table('material_versions',pk(),fk('learner_id','learners.id'),fk('material_id','materials.id'),
    fk('origin_session_id','conversations.id'),c('filename',sa.String(255),nullable=False),c('extension',sa.String(10),nullable=False),
    c('file_key',sa.String(100),nullable=False,unique=True),c('sha256',sa.String(64),nullable=False),c('size_bytes',sa.Integer,nullable=False),
    c('title',sa.String(500)),c('summary',TEXT),c('text',TEXT),c('parsed_ms',sa.BigInteger),c('ready_ms',sa.BigInteger),c('created_ms',sa.BigInteger,nullable=False))
version_chunks = table('material_version_chunks',pk(),fk('version_id','material_versions.id'),c('ordinal',sa.Integer,nullable=False),
    c('page',sa.Integer),c('section',sa.String(500)),c('start_char',sa.Integer,nullable=False),c('end_char',sa.Integer,nullable=False),
    c('content',TEXT,nullable=False),sa.UniqueConstraint('version_id','ordinal'))
import_jobs = table('import_jobs',pk(),fk('learner_id','learners.id'),fk('version_id','material_versions.id'),
    c('submission_id',sa.String(100),nullable=False),c('request_hash',sa.String(64),nullable=False),
    c('status',sa.String(30),nullable=False),c('stage',sa.String(20),nullable=False),c('state_version',sa.BigInteger,nullable=False),
    c('attempts',sa.Integer,nullable=False),c('stage_attempts',sa.Integer,nullable=False),c('retry_count',sa.Integer,nullable=False),
    c('error',sa.String(500)),c('lease_token',sa.String(64)),c('lease_until_ms',sa.BigInteger),c('available_ms',sa.BigInteger,nullable=False),
    c('created_ms',sa.BigInteger,nullable=False),c('updated_ms',sa.BigInteger,nullable=False),
    sa.UniqueConstraint('learner_id','submission_id'),sa.UniqueConstraint('version_id'))
sa.Index('ix_import_jobs_claim',import_jobs.c.status,import_jobs.c.available_ms,import_jobs.c.created_ms)
sa.Index('ix_import_jobs_owner',import_jobs.c.learner_id,import_jobs.c.created_ms,import_jobs.c.id)
material_uses = table('material_uses',pk(),fk('version_id','material_versions.id'),fk('conversation_id','conversations.id'),sa.UniqueConstraint('conversation_id'))
NEW_TABLES = [versions,version_chunks,import_jobs,material_uses]
