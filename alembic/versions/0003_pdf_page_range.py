"""Optional PDF page selection."""
from alembic import op
import sqlalchemy as sa
revision='0003_pdf_page_range'
down_revision='0002_material_imports'
branch_labels=None
depends_on=None

def upgrade():
    op.add_column('material_versions',sa.Column('page_start',sa.Integer,nullable=True))
    op.add_column('material_versions',sa.Column('page_end',sa.Integer,nullable=True))

def downgrade():
    op.drop_column('material_versions','page_end')
    op.drop_column('material_versions','page_start')
