"""Database configuration; never silently substitutes SQLite or creates tables."""
from pathlib import Path
import os
from dotenv import dotenv_values
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LEARNER = 'development-default'
def database_url(test=False):
    key = 'TEST_DATABASE_URL' if test else 'DATABASE_URL'
    return os.environ.get(key) or dotenv_values(ROOT / '.env.local').get(key)

def make_engine(url):
    parsed = make_url(url)
    if parsed.drivername != 'mysql+pymysql':
        raise ValueError('必须配置 mysql+pymysql 连接。')
    return create_engine(parsed, pool_pre_ping=True, pool_recycle=1800, connect_args={'connect_timeout':5}, hide_parameters=True)
