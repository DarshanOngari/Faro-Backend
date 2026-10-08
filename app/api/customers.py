from fastapi import APIRouter, Depends, Query, HTTPException
from typing import Optional, Dict, Any
from app.api import deps
from app.models.user import User
from app.services.customer_service import customer_service

router = APIRouter()

@router.get("/priority-queue")
def get_priority_queue(
    search: Optional[str] = Query(None, description="Search by customer name, id, loan #, or industry"),
    risk_level: Optional[str] = Query(None, description="Filter by risk level (Critical Risk, High Risk, Medium Risk, Low Risk)"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> Dict[str, Any]:
    """
    Returns ranked Priority Queue of customers for the Relationship Manager dashboard.
    Ranked by Priority Score (Signal Score 40%, Customer Value 35%, Urgency 25%).
    """
    try:
        return customer_service.get_portfolio_priority_queue(
            search=search,
            risk_filter=risk_level,
            limit=limit,
            offset=offset,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Frappe integration error: {str(exc)}")


@router.get("/{customer_id}/quick-view")
def get_customer_quick_view(
    customer_id: str,
) -> Dict[str, Any]:
    """
    Returns WHO / WHY / WHAT structured payload for the customer slide-over Quick View drawer.
    Includes active signals, health metrics, recommended action, and conversation guidance.
    """
    try:
        return customer_service.get_customer_quick_view(customer_id=customer_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Frappe integration error: {str(exc)}")


@router.get("/{customer_id}/profile")
def get_customer_profile(
    customer_id: str,
) -> Dict[str, Any]:
    """
    Returns comprehensive customer profile for the dedicated Full Profile Page.
    Includes customer profile, active and closed loans, repayment history ledger,
    dues & demands schedule, service grievances, and AI Copilot guidance.
    """
    try:
        return customer_service.get_customer_full_profile(customer_id=customer_id)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Frappe integration error: {str(exc)}")
