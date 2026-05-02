import uuid
import random
import time
import structlog
from decimal import Decimal
from fastapi import APIRouter, Depends, HTTPException, Header, Query
from sqlalchemy.orm import Session
from typing import Optional
from pydantic import BaseModel

from db.database import get_db
from models.payment import Payment, IdempotencyKey
from prometheus_client import Counter
from messaging import publish_event

log = structlog.get_logger()
PAYMENTS_FAILED = Counter("payments_failed_total", "Failed payments", ["method"])

router = APIRouter(prefix="/v1/payments", tags=["payments"])

class ChargeRequest(BaseModel):
    order_id: int
    amount: Decimal
    method: str = "CARD"
    idempotency_key: Optional[str] = None

class RefundRequest(BaseModel):
    reason: Optional[str] = "customer_request"

def _simulate_charge(method: str, amount: Decimal) -> str:
    """Simulate payment gateway — 90% success for CARD/UPI, 100% for COD."""
    if method == "COD":
        return "SUCCESS"
    return "SUCCESS" if random.random() < 0.9 else "FAILED"

def _retry_with_jitter(fn, retries=3):
    for attempt in range(retries):
        try:
            return fn()
        except Exception as e:
            if attempt == retries - 1:
                raise
            time.sleep((2 ** attempt) + random.uniform(0, 1))

@router.post("/charge", status_code=200)
def charge(
    payload: ChargeRequest,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    db: Session = Depends(get_db)
):
    key = idempotency_key or payload.idempotency_key or str(uuid.uuid4())

    # Idempotency
    cached = db.query(IdempotencyKey).filter(IdempotencyKey.key == key).first()
    if cached:
        return cached.response_body

    def do_charge():
        return _simulate_charge(payload.method, payload.amount)

    status = _retry_with_jitter(do_charge)
    reference = f"REF-{uuid.uuid4().hex[:12].upper()}"

    payment = Payment(
        order_id=payload.order_id, amount=payload.amount,
        method=payload.method, status=status,
        reference=reference, idempotency_key=key
    )
    db.add(payment)

    response_body = {"payment_id": None, "order_id": payload.order_id,
                     "amount": str(payload.amount), "status": status, "reference": reference}

    idem = IdempotencyKey(key=key, response_body=response_body, status_code=200)
    db.add(idem)
    db.commit()
    db.refresh(payment)
    response_body["payment_id"] = payment.payment_id

    if status == "FAILED":
        PAYMENTS_FAILED.labels(payload.method).inc()
        publish_event("PAYMENT_FAILED", 0, {
            "order_id": payload.order_id, "amount": str(payload.amount), "method": payload.method
        })

    log.info("payment_charged", order_id=payload.order_id, status=status, method=payload.method)
    return response_body

@router.post("/{payment_id}/refund", status_code=200)
def refund(
    payment_id: int,
    payload: RefundRequest,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    db: Session = Depends(get_db)
):
    key = idempotency_key or f"refund-{payment_id}"
    cached = db.query(IdempotencyKey).filter(IdempotencyKey.key == key).first()
    if cached:
        return cached.response_body

    payment = db.query(Payment).filter(Payment.payment_id == payment_id).first()
    if not payment:
        raise HTTPException(status_code=404, detail={"code": "PAYMENT_NOT_FOUND"})
    if payment.status == "REFUNDED":
        return {"payment_id": payment_id, "status": "REFUNDED", "message": "Already refunded"}
    if payment.status != "SUCCESS":
        raise HTTPException(status_code=422, detail={"code": "CANNOT_REFUND", "message": f"Payment is {payment.status}"})

    payment.status = "REFUNDED"
    response_body = {"payment_id": payment_id, "order_id": payment.order_id, "status": "REFUNDED", "amount": str(payment.amount)}
    idem = IdempotencyKey(key=key, response_body=response_body, status_code=200)
    db.add(idem)
    db.commit()
    log.info("payment_refunded", payment_id=payment_id, order_id=payment.order_id)
    publish_event("PAYMENT_REFUNDED", 0, {"order_id": payment.order_id, "amount": str(payment.amount)})
    return response_body

@router.post("/order/{order_id}/refund", status_code=200)
def refund_by_order(
    order_id: int,
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    db: Session = Depends(get_db)
):
    payment = db.query(Payment).filter(Payment.order_id == order_id, Payment.status == "SUCCESS").first()
    if not payment:
        return {"message": "No successful payment to refund", "order_id": order_id}
    key = idempotency_key or f"refund-order-{order_id}"
    cached = db.query(IdempotencyKey).filter(IdempotencyKey.key == key).first()
    if cached:
        return cached.response_body
    payment.status = "REFUNDED"
    response_body = {"payment_id": payment.payment_id, "order_id": order_id, "status": "REFUNDED"}
    db.add(IdempotencyKey(key=key, response_body=response_body, status_code=200))
    db.commit()
    return response_body

@router.get("/{payment_id}", response_model=dict)
def get_payment(payment_id: int, db: Session = Depends(get_db)):
    p = db.query(Payment).filter(Payment.payment_id == payment_id).first()
    if not p:
        raise HTTPException(status_code=404, detail={"code": "PAYMENT_NOT_FOUND"})
    return {"payment_id": p.payment_id, "order_id": p.order_id, "amount": str(p.amount),
            "method": p.method, "status": p.status, "reference": p.reference}

@router.get("", response_model=dict)
def list_payments(
    order_id: Optional[int] = None,
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db)
):
    query = db.query(Payment)
    if order_id:
        query = query.filter(Payment.order_id == order_id)
    total = query.count()
    items = query.offset((page - 1) * limit).limit(limit).all()
    return {"data": [{"payment_id": p.payment_id, "order_id": p.order_id, "amount": str(p.amount),
                      "method": p.method, "status": p.status} for p in items],
            "meta": {"page": page, "limit": limit, "total": total}}
