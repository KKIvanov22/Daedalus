"""SQLAdmin view registrations."""

import secrets

from pwdlib import PasswordHash
from sqladmin import Admin, ModelView
from sqladmin.authentication import AuthenticationBackend

from server.core.config import settings
from server.database import engine
from server.models import Project, ProjectFile, StorageCleanupJob, User


class AdminAuthentication(AuthenticationBackend):
    """Password-hash backed session authentication for SQLAdmin."""

    _password_hash = PasswordHash.recommended()

    async def login(self, request) -> bool:
        form = await request.form()
        username = form.get("username", "")
        password = form.get("password", "")
        if not isinstance(username, str) or not isinstance(password, str):
            return False
        try:
            password_valid = self._password_hash.verify(password, settings.admin_password_hash or "")
        except Exception:
            return False
        if not secrets.compare_digest(username, settings.admin_username or "") or not password_valid:
            return False
        request.session.update({"admin_authenticated": True})
        return True

    async def logout(self, request) -> bool:
        request.session.clear()
        return True

    async def authenticate(self, request) -> bool:
        return request.session.get("admin_authenticated") is True


class UserAdmin(ModelView, model=User):
    column_list = [User.user_id, User.email, User.username, User.display_name, User.created_at]
    column_searchable_list = [User.email, User.username, User.display_name]
    column_sortable_list = [User.created_at]
    form_excluded_columns = [User.password_hash, User.refresh_tokens]


class ProjectAdmin(ModelView, model=Project):
    column_list = [Project.project_id, Project.owner_user_id, Project.name, Project.created_at]
    column_searchable_list = [Project.name]
    column_sortable_list = [Project.created_at]
    column_default_sort = [(Project.created_at, True)]
    form_excluded_columns = [Project.owner]


class ProjectFileAdmin(ModelView, model=ProjectFile):
    column_list = [ProjectFile.file_id, ProjectFile.project_id, ProjectFile.original_filename, ProjectFile.content_type, ProjectFile.size_bytes, ProjectFile.status, ProjectFile.created_at, ProjectFile.uploaded_at]
    column_searchable_list = [ProjectFile.original_filename]
    column_sortable_list = [ProjectFile.created_at, ProjectFile.uploaded_at, ProjectFile.size_bytes]
    column_default_sort = [(ProjectFile.created_at, True)]
    form_excluded_columns = [ProjectFile.project, ProjectFile.object_key]


class StorageCleanupJobAdmin(ModelView, model=StorageCleanupJob):
    can_create = False
    can_edit = False
    column_list = [StorageCleanupJob.job_id, StorageCleanupJob.target_type, StorageCleanupJob.target_key, StorageCleanupJob.status, StorageCleanupJob.attempts, StorageCleanupJob.available_at, StorageCleanupJob.completed_at, StorageCleanupJob.last_error]
    column_sortable_list = [StorageCleanupJob.available_at, StorageCleanupJob.completed_at, StorageCleanupJob.attempts]
    column_default_sort = [(StorageCleanupJob.available_at, True)]


def register_admin(app) -> Admin | None:
    if not settings.admin_enabled:
        return None
    admin = Admin(app=app, engine=engine, authentication_backend=AdminAuthentication(secret_key=settings.admin_session_secret or ""))
    admin.add_view(UserAdmin)
    admin.add_view(ProjectAdmin)
    admin.add_view(ProjectFileAdmin)
    admin.add_view(StorageCleanupJobAdmin)
    return admin
