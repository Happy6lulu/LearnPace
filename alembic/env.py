from alembic import context
from sqlalchemy import schema
from backend.db import database_url, make_engine
from backend.db.schema import metadata

url = context.config.attributes.get('database_url') or database_url()
if not url:
    raise RuntimeError('缺少 DATABASE_URL；请配置 MySQL 并先运行 Alembic 迁移。')
if context.is_offline_mode():
    context.configure(url=url, target_metadata=metadata, literal_binds=True, dialect_opts={'paramstyle':'named'})
    with context.begin_transaction(): context.run_migrations()
else:
    engine = make_engine(url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=metadata, compare_type=True)
        with context.begin_transaction(): context.run_migrations()
    engine.dispose()
