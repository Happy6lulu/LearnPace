"""Persist bounded eval campaigns and pre-call budget reservations."""
from alembic import op
from sqlalchemy.schema import CreateTable,DropTable
from backend.db.schema_v10 import NEW_TABLES
revision='0010_eval_ledger'
down_revision='0009_context_versions'
branch_labels=None
depends_on=None
def upgrade():
    for table in NEW_TABLES:op.execute(CreateTable(table))
def downgrade():
    for table in reversed(NEW_TABLES):op.execute(DropTable(table))
