import psycopg

from ingest.config import Settings, load_settings


def test_load_settings_reads_environment(monkeypatch):
    monkeypatch.setenv("PG_HOST", "example.host")
    monkeypatch.setenv("PG_PORT", "60000")
    monkeypatch.setenv("PG_USER", "u")
    monkeypatch.setenv("PG_PASSWORD", "p")
    monkeypatch.setenv("PG_DB", "main")
    monkeypatch.setenv("PG_TEST_DB", "main_test")
    monkeypatch.setenv("ESPN_BASE_URL", "https://espn.example/nba")
    monkeypatch.setenv("ESPN_CORE_BASE_URL", "https://core.example/nba")
    monkeypatch.setenv("YAHOO_USERNAME", "yu")
    monkeypatch.setenv("YAHOO_PASSWORD", "yp")
    monkeypatch.setenv("YAHOO_ROSTERS_URL", "https://yahoo.example/r")

    s = load_settings()

    assert s == Settings("example.host", 60000, "u", "p", "main", "main_test", "https://espn.example/nba", "https://core.example/nba", "yu", "yp", "https://yahoo.example/r")
    assert s.dsn() == "host=example.host port=60000 user=u password=p dbname=main"
    assert s.dsn("other") == "host=example.host port=60000 user=u password=p dbname=other"
    assert s.sqlalchemy_url("main_test") == "postgresql+psycopg://u:p@example.host:60000/main_test"


def test_can_connect_to_local_database():
    s = load_settings()
    with psycopg.connect(s.dsn()) as conn:
        assert conn.execute("select 1").fetchone() == (1,)
