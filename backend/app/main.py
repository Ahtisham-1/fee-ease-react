from datetime import datetime, timezone

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.database import create_db_and_tables
from app.models.pending_registration import PendingRegistration
from app.models.phone_otp import PhoneOTP
from app.models.rate_limit import RateLimitEvent
from app.models.school import School
from app.routes import auth, fees, parents, payments, students

app = FastAPI()


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={
            "detail": "An internal server error occurred. Please try again later."
        },
    )


origins = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "https://fee-ease-react-green.vercel.app",
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def read_root():
    return {"message": "Clean start successful!"}


@app.get("/health")
def health_check():
    health_data: dict[str, str] = {
        "status": "ok",
        "service": "FeeEase API",
    }
    health_data["checked_at"] = datetime.now(timezone.utc).isoformat()
    return health_data


# Create Database Tables on Startup
@app.on_event("startup")
def on_startup():
    create_db_and_tables()


app.include_router(parents.router)
app.include_router(students.router)
app.include_router(fees.router)
app.include_router(payments.router)
app.include_router(auth.router)
