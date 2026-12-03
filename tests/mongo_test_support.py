"""Isolated in-memory MongoDB setup shared by persistence tests."""

def use_mongo_test_database():
    try:
        from mongomock import MongoClient
    except ImportError as exc:  # pragma: no cover - requirements-dev installs this
        raise RuntimeError("Install requirements-dev.txt to run Mongo persistence tests") from exc
    from src.persistence import mongodb

    if mongodb._client is not None:
        try:
            mongodb._client.close()
        except Exception:
            pass
    mongodb._client = MongoClient()
