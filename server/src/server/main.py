from fastapi import FastAPI
import uvicorn

app = FastAPI()

@app.get("/")
def root():
    return {"message": "Hello from server"}


def run() -> None:
    uvicorn.run("server.main:app", host="127.0.0.1", port=8000, reload=True)


if __name__ == "__main__":
    run()
