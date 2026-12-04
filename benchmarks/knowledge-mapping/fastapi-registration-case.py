from fastapi import APIRouter, FastAPI

app = FastAPI()
router = APIRouter(prefix="/router")
app.include_router(router, prefix="/early")

@router.get("/first")
def first():
    pass

app.include_router(router, prefix="/middle")

@router.get("/second")
def second():
    pass

app.include_router(router, prefix="/late")

@router.get("/unmounted")
def unmounted():
    pass

options = {"prefix": "/runtime"}
configured = APIRouter(**options)

@configured.get("/dynamic")
def dynamic():
    pass

app.include_router(configured, prefix="/mount")
