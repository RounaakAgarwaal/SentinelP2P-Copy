from app.schemas.health import HealthResponse
from src.persistence.mongodb import MongoUnavailableError, ping_mongodb


def get_health() -> HealthResponse:
    try:
        ping_mongodb()
    except MongoUnavailableError:
        return HealthResponse(status="degraded", message="SentinelP2P API is running; MongoDB is unavailable",
                              mongodb="unavailable")
    return HealthResponse(status="ok", message="SentinelP2P API is running", mongodb="connected")
