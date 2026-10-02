from alembic import context
from sqlalchemy import create_engine

from ingest.config import load_settings

config = context.config
url = config.get_main_option("sqlalchemy.url") or load_settings().sqlalchemy_url()

engine = create_engine(url)
with engine.connect() as connection:
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()
