"""Durable learning loop, pause/resume and per-conversation execution lease."""
from alembic import op
from sqlalchemy.schema import CreateTable,DropTable
from backend.db.schema_v5 import NEW_TABLES
revision='0005_learning_flow'
down_revision='0004_learning_agents'
branch_labels=None
depends_on=None

def upgrade():
    for table in NEW_TABLES:op.execute(CreateTable(table))

def downgrade():
    for table in reversed(NEW_TABLES):op.execute(DropTable(table))
