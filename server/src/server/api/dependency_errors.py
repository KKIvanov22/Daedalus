"""Sanitized transient dependency failures; never bypass shared security state."""
from starlette.responses import JSONResponse


async def redis_unavailable(request, error):
    return JSONResponse({"detail": "Requests are temporarily unavailable. Please try again.", "code": "shared_request_state_unavailable"}, status_code=503, headers={"Retry-After": "5", "Cache-Control": "no-store"})
