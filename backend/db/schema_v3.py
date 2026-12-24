"""Current metadata with optional PDF page selection; previous schemas stay frozen."""
import sqlalchemy as sa
from . import schema_v2 as v2
metadata=sa.MetaData(naming_convention=v2.metadata.naming_convention)
for table in v2.metadata.tables.values():table.to_metadata(metadata)
for name,value in vars(v2).items():
    if isinstance(value,sa.Table):globals()[name]=metadata.tables[value.name]
versions.append_column(sa.Column('page_start',sa.Integer))
versions.append_column(sa.Column('page_end',sa.Integer))
