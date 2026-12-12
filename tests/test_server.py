"""Server helpers."""
def test_access_key_is_redacted_from_access_log():
    import logging
    from omega.server import RedactKey
    rec = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', (
        "127.0.0.1:5", "GET", "/api/figures/a.png?key=s3cret&x=1", "1.1", 200), None)
    RedactKey().filter(rec)
    assert "s3cret" not in rec.getMessage() and "key=***&x=1" in rec.getMessage()
