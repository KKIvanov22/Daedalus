"""SQLAdmin view registrations."""

from sqladmin import Admin, ModelView

from server.database import engine
from server.models import User


class UserAdmin(ModelView, model=User):
    column_list = [User.user_id, User.email, User.username, User.display_name, User.created_at]
    column_searchable_list = [User.email, User.username, User.display_name]
    column_sortable_list = [User.created_at]
    form_excluded_columns = [User.password_hash, User.refresh_tokens]


def register_admin(app) -> Admin:
    admin = Admin(app=app, engine=engine)
    admin.add_view(UserAdmin)
    return admin
