import uuid
import structlog
from contextlib import asynccontextmanager
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from starlette.responses import Response
from db.database import engine, Base
from models.payment import Payment, IdempotencyKey  # noqa
from routers.payments import router as payments_router

structlog.configure(
    processors=[structlog.processors.TimeStamper(fmt="iso"), structlog.processors.JSONRenderer()]
)
log = structlog.get_logger()

@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    log.info("payment_service_started")
    yield

app = FastAPI(title="ECI Payment Service", version="1.0.0",
              docs_url="/v1/docs", openapi_url="/v1/openapi.json", lifespan=lifespan)

@app.middleware("http")
async def correlation_middleware(request: Request, call_next):
    cid = request.headers.get("X-Correlation-ID", str(uuid.uuid4()))
    request.state.correlation_id = cid
    response = await call_next(request)
    response.headers["X-Correlation-ID"] = cid
    return response

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    return JSONResponse(status_code=500, content={
        "code": "INTERNAL_ERROR", "message": str(exc),
        "correlationId": getattr(request.state, "correlation_id", "")
    })

app.include_router(payments_router)

@app.get("/health")
def health():
    return {"status": "healthy", "service": "payment-service"}

@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
