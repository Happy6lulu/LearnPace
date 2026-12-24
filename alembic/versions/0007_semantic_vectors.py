"""Persist scoped embedding vectors."""
from alembic import op
from sqlalchemy.schema import CreateTable,CreateIndex,DropTable
from backend.db.schema_v7 import NEW_TABLES
revision='0007_semantic_vectors'
down_revision='0006_learning_memory'
branch_labels=None
depends_on=None
def upgrade():
    for table in NEW_TABLES:
        op.execute(CreateTable(table))
        for index in table.indexes:op.execute(CreateIndex(index))
def downgrade():
    for table in reversed(NEW_TABLES):op.execute(DropTable(table))
