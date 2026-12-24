"""Initial normalized learning archive. V1 schema is frozen, never use runtime create_all."""
from alembic import op
from sqlalchemy.schema import CreateTable, CreateIndex, DropTable
from backend.db.schema_v1 import metadata
revision = '0001_learning_archive'
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    for table in metadata.sorted_tables:
        op.execute(CreateTable(table))
        for index in table.indexes: op.execute(CreateIndex(index))

def downgrade():
    for table in reversed(metadata.sorted_tables): op.execute(DropTable(table))
