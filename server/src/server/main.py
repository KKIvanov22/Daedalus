from fastapi import FastAPI
from sqladmin import Admin
import uvicorn

from server.database import engine

app = FastAPI()
admin = Admin(app=app, engine=engine)

@app.get("/")
def root():
    return {"message": "Hello from server"}


def run() -> None:
    uvicorn.run("server.main:app", host="127.0.0.1", port=8000, reload=True)


if __name__ == "__main__":
    run()
