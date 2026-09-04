from fastapi import FastAPI
import uvicorn

from server.admin import register_admin
from server.api.router import api_router

app = FastAPI()
admin = register_admin(app)
app.include_router(api_router)

@app.get("/")
def root():
    return {"message": "Hello from server"}


def run() -> None:
    uvicorn.run("server.main:app", host="127.0.0.1", port=8000, reload=True)


if __name__ == "__main__":
    run()
