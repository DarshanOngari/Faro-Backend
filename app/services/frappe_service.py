from datetime import datetime, date
from typing import Any, Dict, List, Optional
from app.integrations.frappe.client import frappe_client


class FrappeService:
    def __init__(self):
        self.client = frappe_client

    def get_loans(
        self,
        status: Optional[str] = None,
        search: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """
        Fetch loans from Frappe with optional status filter and client-side or backend search.
        """
        fields = [
            "name",
            "applicant",
            "loan_amount",
            "disbursed_amount",
            "status",
            "loan_product",
            "rate_of_interest",
            "monthly_repayment_amount",
            "repayment_periods",
            "days_past_due",
            "is_npa",
            "posting_date",
            "company",
        ]

        filters: Dict[str, Any] = {}
        if status and status.lower() != "all":
            if status.lower() in ["disbursed", "active"]:
                filters["status"] = ["in", ["Active", "Disbursed"]]
            elif status.lower() == "sanctioned":
                filters["status"] = "Sanctioned"
            else:
                filters["status"] = status

        raw_loans = self.client.get_list(
            doctype="Loan",
            fields=fields,
            filters=filters if filters else None,
            limit_page_length=200,
            order_by="creation desc",
        )

        # Apply search filter if provided
        if search:
            query = search.strip().lower()
            filtered_loans = [
                loan
                for loan in raw_loans
                if query in str(loan.get("name", "")).lower()
                or query in str(loan.get("applicant", "")).lower()
                or query in str(loan.get("loan_product", "")).lower()
            ]
        else:
            filtered_loans = raw_loans

        total_count = len(filtered_loans)
        paginated_loans = filtered_loans[offset : offset + limit]

        return {
            "total": total_count,
            "limit": limit,
            "offset": offset,
            "items": paginated_loans,
        }

    def get_loan_by_id(self, loan_name: str) -> Dict[str, Any]:
        """Fetch complete loan details by Frappe document name along with linked records."""
        loan_doc = self.client.get_doc(doctype="Loan", name=loan_name)
        if not loan_doc:
            return {}

        # Fetch disbursements
        try:
            disbursements = self.client.get_list(
                doctype="Loan Disbursement",
                filters={"against_loan": loan_name},
                fields=["name", "posting_date", "disbursed_amount", "mode_of_payment", "reference_number", "status"],
                limit_page_length=20,
            )
        except Exception:
            disbursements = []

        # Fetch repayments
        try:
            repayments = self.client.get_list(
                doctype="Loan Repayment",
                filters={"against_loan": loan_name},
                fields=["name", "posting_date", "due_date", "amount_paid", "principal_amount_paid", "total_interest_paid", "penalty_amount", "mode_of_payment", "reference_number"],
                order_by="posting_date desc",
                limit_page_length=20,
            )
        except Exception:
            repayments = []

        # Fetch demands
        try:
            demands = self.client.get_list(
                doctype="Loan Demand",
                filters={"loan": loan_name},
                fields=["name", "demand_date", "demand_type", "demand_subtype", "demand_amount", "paid_amount", "outstanding_amount"],
                order_by="demand_date desc",
                limit_page_length=20,
            )
        except Exception:
            demands = []

        # Fetch repayment schedule
        repayment_schedule_entries = []
        try:
            schedules = self.client.get_list(
                doctype="Loan Repayment Schedule",
                filters={"loan": loan_name},
                fields=["name"],
                limit_page_length=1,
            )
            if schedules:
                sched_doc = self.client.get_doc("Loan Repayment Schedule", schedules[0]["name"])
                repayment_schedule_entries = sched_doc.get("repayment_schedule", [])
                total_paid = sched_doc.get("total_installments_paid", 0) or 0
                total_overdue = sched_doc.get("total_installments_overdue", 0) or 0
                loan_doc["total_installments_paid"] = total_paid
                loan_doc["total_installments_raised"] = sched_doc.get("total_installments_raised", 0) or 0
                loan_doc["total_installments_overdue"] = total_overdue

                is_closed = loan_doc.get("status") == "Closed"
                today_d = date.today()

                for entry in repayment_schedule_entries:
                    idx = entry.get("idx", 0)
                    p_date_raw = entry.get("payment_date")
                    p_date = None
                    if isinstance(p_date_raw, datetime):
                        p_date = p_date_raw.date()
                    elif isinstance(p_date_raw, date):
                        p_date = p_date_raw
                    elif isinstance(p_date_raw, str):
                        try:
                            clean_str = p_date_raw.strip().split(" ")[0]
                            p_date = datetime.strptime(clean_str, "%Y-%m-%d").date()
                        except Exception:
                            p_date = None

                    # True status resolution
                    if is_closed or idx <= total_paid:
                        entry["status"] = "Paid"
                    elif p_date and p_date < today_d:
                        entry["status"] = "Overdue"
                    elif entry.get("demand_generated"):
                        entry["status"] = "Raised"
                    else:
                        entry["status"] = "Pending"
        except Exception:
            repayment_schedule_entries = []

        loan_doc["disbursements"] = disbursements
        loan_doc["repayments"] = repayments
        loan_doc["demands"] = demands
        loan_doc["repayment_schedule"] = repayment_schedule_entries

        return loan_doc

    def get_dashboard_summary(self) -> Dict[str, Any]:
        """
        Roll up portfolio metrics from real Frappe Loan data.
        """
        fields = [
            "name",
            "applicant",
            "loan_amount",
            "disbursed_amount",
            "status",
            "days_past_due",
            "is_npa",
            "loan_product",
            "posting_date",
        ]

        loans = self.client.get_list(
            doctype="Loan",
            fields=fields,
            limit_page_length=200,
            order_by="creation desc",
        )

        total_loans = len(loans)
        active_loans = [l for l in loans if l.get("status") in ["Active", "Disbursed"]]
        sanctioned_loans = [l for l in loans if l.get("status") == "Sanctioned"]
        at_risk_loans = [
            l for l in loans if (l.get("days_past_due") or 0) > 0 or l.get("is_npa") == 1
        ]

        total_disbursed = sum(l.get("disbursed_amount", 0) or 0 for l in active_loans)
        total_sanctioned = sum(l.get("loan_amount", 0) or 0 for l in loans)

        unique_borrowers = {l.get("applicant") for l in loans if l.get("applicant")}

        return {
            "total_aum": total_disbursed,
            "total_sanctioned": total_sanctioned,
            "total_loans_count": total_loans,
            "active_loans_count": len(active_loans),
            "sanctioned_loans_count": len(sanctioned_loans),
            "at_risk_count": len(at_risk_loans),
            "total_borrowers_count": len(unique_borrowers),
            "recent_loans": loans[:5],
        }


frappe_service = FrappeService()
