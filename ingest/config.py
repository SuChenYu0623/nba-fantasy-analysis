import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    pg_host: str
    pg_port: int
    pg_user: str
    pg_password: str
    pg_db: str
    pg_test_db: str
    espn_base_url: str
    espn_core_base_url: str
    yahoo_username: str
    yahoo_password: str
    yahoo_rosters_url: str

    def dsn(self, db: str | None = None) -> str:
        return (
            f"host={self.pg_host} port={self.pg_port} user={self.pg_user} "
            f"password={self.pg_password} dbname={db or self.pg_db}"
        )

    def sqlalchemy_url(self, db: str | None = None) -> str:
        return (
            f"postgresql+psycopg://{self.pg_user}:{self.pg_password}"
            f"@{self.pg_host}:{self.pg_port}/{db or self.pg_db}"
        )


def load_settings() -> Settings:
    load_dotenv()
    env = os.environ
    return Settings(
        pg_host=env["PG_HOST"],
        pg_port=int(env["PG_PORT"]),
        pg_user=env["PG_USER"],
        pg_password=env["PG_PASSWORD"],
        pg_db=env["PG_DB"],
        pg_test_db=env["PG_TEST_DB"],
        espn_base_url=env["ESPN_BASE_URL"],
        espn_core_base_url=env["ESPN_CORE_BASE_URL"],
        yahoo_username=env.get("YAHOO_USERNAME", ""),
        yahoo_password=env.get("YAHOO_PASSWORD", ""),
        yahoo_rosters_url=env.get("YAHOO_ROSTERS_URL", ""),
    )
