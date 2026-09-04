"""SQLAdmin view registrations."""

from sqladmin import Admin, ModelView

from server.database import engine
from server.models import Project, User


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


def register_admin(app) -> Admin:
    admin = Admin(app=app, engine=engine)
    admin.add_view(UserAdmin)
    admin.add_view(ProjectAdmin)
    return admin
