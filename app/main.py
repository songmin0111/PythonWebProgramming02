from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

app = FastAPI(title="덕팟")
app.mount("/static", StaticFiles(directory="app/static"), name="static")


@app.get("/health")
def health():
    return {"status": "ok"}
