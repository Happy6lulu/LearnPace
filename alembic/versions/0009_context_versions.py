"""Version summaries and persist learning state before compression."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.schema import CreateTable, DropTable
from backend.db.schema_v9 import NEW_TABLES
revision = '0009_context_versions'
down_revision = '0008_agent_traces'
branch_labels = None
depends_on = None
def upgrade():
    op.add_column('context_summaries', sa.Column('version',sa.Integer,nullable=False,server_default='1'))
    for table in NEW_TABLES: op.execute(CreateTable(table))
def downgrade():
    for table in reversed(NEW_TABLES): op.execute(DropTable(table))
    op.drop_column('context_summaries','version')
