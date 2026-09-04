"""Single registration point for all application routers."""

from fastapi import APIRouter

from server.api.routers.auth import router as auth_router

api_router = APIRouter()
api_router.include_router(auth_router)
