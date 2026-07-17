import uuid

from fastapi import HTTPException


def parse_uuid(value, what: str = "id") -> uuid.UUID:
    """Turn an invalid client-supplied id into a 400 instead of a 500."""
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=400, detail=f"Invalid {what}")
