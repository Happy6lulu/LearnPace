"""Durable file import versions, stages, leases and conversation lineage."""
from alembic import op
from sqlalchemy.schema import CreateTable,CreateIndex,DropTable
from backend.db.schema_v2 import NEW_TABLES
revision='0002_material_imports'
down_revision='0001_learning_archive'
branch_labels=None
depends_on=None

def upgrade():
    for table in NEW_TABLES:
        op.execute(CreateTable(table))
        for index in table.indexes: op.execute(CreateIndex(index))

def downgrade():
    for table in reversed(NEW_TABLES): op.execute(DropTable(table))
