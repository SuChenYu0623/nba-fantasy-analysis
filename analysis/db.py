import os

import psycopg
from dotenv import load_dotenv


def connect() -> psycopg.Connection:
    load_dotenv()
    env = os.environ
    return psycopg.connect(
        host=env["PG_HOST"], port=env["PG_PORT"], user=env["PG_USER"],
        password=env["PG_PASSWORD"], dbname=env["PG_DB"],
    )
