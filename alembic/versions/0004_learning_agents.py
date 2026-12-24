"""Durable supervisor/subagent runs and independent assessments."""
from alembic import op
from sqlalchemy.schema import CreateTable,CreateIndex,DropTable
from backend.db.schema_v4 import NEW_TABLES
revision='0004_learning_agents'
down_revision='0003_pdf_page_range'
branch_labels=None
depends_on=None

def upgrade():
    for table in NEW_TABLES:
        op.execute(CreateTable(table))
        for index in table.indexes:op.execute(CreateIndex(index))

def downgrade():
    for table in reversed(NEW_TABLES):op.execute(DropTable(table))
