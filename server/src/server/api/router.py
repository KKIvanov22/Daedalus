"""Single registration point for all application routers."""

from fastapi import APIRouter

from server.api.routers.auth import router as auth_router
from server.api.routers.projects import router as projects_router
from server.api.routers.project_files import router as project_files_router
from server.api.routers.pcb import router as pcb_router
from server.api.routers.assistant import router as assistant_router
from server.api.routers.analyses import router as analyses_router
from server.api.routers.documents import router as documents_router
from server.api.routers.document_parses import router as document_parses_router
from server.api.routers.component_catalog import router as component_catalog_router
from server.api.routers.proposals import router as proposals_router

api_router = APIRouter()
api_router.include_router(auth_router)
api_router.include_router(projects_router)
api_router.include_router(project_files_router)
api_router.include_router(pcb_router)
api_router.include_router(assistant_router)
api_router.include_router(analyses_router)
api_router.include_router(documents_router)
api_router.include_router(document_parses_router)
api_router.include_router(component_catalog_router)
api_router.include_router(proposals_router)
