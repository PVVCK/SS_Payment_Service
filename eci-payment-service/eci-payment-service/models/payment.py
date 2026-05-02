from sqlalchemy import Column, Integer, String, Numeric, DateTime, JSON
from sqlalchemy.sql import func
from db.database import Base

class Payment(Base):
    __tablename__ = "payments"

    payment_id      = Column(Integer, primary_key=True, index=True)
    order_id        = Column(Integer, nullable=False, index=True)
    amount          = Column(Numeric(12, 2), nullable=False)
    method          = Column(String(20))
    status          = Column(String(20), default="PENDING")  # PENDING, SUCCESS, FAILED, REFUNDED
    reference       = Column(String(100))
    idempotency_key = Column(String(64), unique=True)
    created_at      = Column(DateTime(timezone=True), server_default=func.now())

class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"

    key          = Column(String(64), primary_key=True)
    response_body = Column(JSON)
    status_code  = Column(Integer)
    created_at   = Column(DateTime(timezone=True), server_default=func.now())
