from fastapi import APIRouter, Depends, Query, HTTPException
from typing import Optional
from app.api import deps
from app.models.user import User
from app.services.frappe_service import frappe_service

router = APIRouter()

@router.get("/dashboard/summary")
def get_dashboard_summary(
    current_user: User = Depends(deps.get_current_user),
):
    """
    Get live portfolio KPI rollup and recent loans for the Relationship Manager.
    """
    try:
        return frappe_service.get_dashboard_summary()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Frappe integration error: {str(exc)}")


@router.get("/loans")
def list_loans(
    status: Optional[str] = Query(None, description="Filter by loan status, e.g. Disbursed, Sanctioned"),
    search: Optional[str] = Query(None, description="Search by borrower name, loan account #, or product"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(deps.get_current_user),
):
    """
    List live loan accounts from Frappe NBFC Core.
    """
    try:
        return frappe_service.get_loans(
            status=status,
            search=search,
            limit=limit,
            offset=offset,
        )
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Frappe integration error: {str(exc)}")


@router.get("/loans/{loan_name}")
def get_loan_details(
    loan_name: str,
    current_user: User = Depends(deps.get_current_user),
):
    """
    Get complete loan record by document name (e.g. ACC-LOAN-2026-00101).
    """
    try:
        return frappe_service.get_loan_by_id(loan_name=loan_name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Frappe integration error: {str(exc)}")
