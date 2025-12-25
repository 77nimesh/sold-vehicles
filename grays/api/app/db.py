import os
from psycopg import Connection
from psycopg.rows import dict_row
from dotenv import load_dotenv

load_dotenv("/opt/grays/api/.env")

DATABASE_URL = os.environ["DATABASE_URL"]

def get_conn() -> Connection:
    # dict_row returns rows as dicts (nice for JSON APIs)
    return Connection.connect(DATABASE_URL, row_factory=dict_row)

