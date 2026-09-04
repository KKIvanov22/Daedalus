from fastapi import FastAPI
from sqladmin import Admin, ModelView
import uvicorn

from server.auth import router as auth_router
from server.database import engine
from server.models import User

app = FastAPI()
admin = Admin(app=app, engine=engine)


class UserAdmin(ModelView, model=User):
    column_list = [User.user_id, User.email, User.username, User.display_name, User.created_at]
    column_searchable_list = [User.email, User.username, User.display_name]
    column_sortable_list = [User.created_at]
    form_excluded_columns = [User.password_hash, User.refresh_tokens]


admin.add_view(UserAdmin)
app.include_router(auth_router)

@app.get("/")
def root():
    return {"message": "Hello from server"}


def run() -> None:
    uvicorn.run("server.main:app", host="127.0.0.1", port=8000, reload=True)


if __name__ == "__main__":
    run()
