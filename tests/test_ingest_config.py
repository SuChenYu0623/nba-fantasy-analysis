from ingest.config import load_settings


def test_yahoo_settings_default_to_empty(monkeypatch):
    # 不讓本機 .env 裡已填的 Yahoo 值影響結果
    monkeypatch.setattr("ingest.config.load_dotenv", lambda: None)
    for key in ("PG_HOST", "PG_USER", "PG_PASSWORD", "PG_DB", "PG_TEST_DB", "ESPN_BASE_URL", "ESPN_CORE_BASE_URL"):
        monkeypatch.setenv(key, "x")
    monkeypatch.setenv("PG_PORT", "1")
    for key in ("YAHOO_USERNAME", "YAHOO_PASSWORD", "YAHOO_ROSTERS_URL"):
        monkeypatch.delenv(key, raising=False)
    s = load_settings()
    assert (s.yahoo_username, s.yahoo_password, s.yahoo_rosters_url) == ("", "", "")


def test_yahoo_settings_read_env(monkeypatch):
    monkeypatch.setenv("YAHOO_USERNAME", "u")
    monkeypatch.setenv("YAHOO_PASSWORD", "p")
    monkeypatch.setenv("YAHOO_ROSTERS_URL", "https://example.test/r")
    s = load_settings()
    assert (s.yahoo_username, s.yahoo_password, s.yahoo_rosters_url) == ("u", "p", "https://example.test/r")
