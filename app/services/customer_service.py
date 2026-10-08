from collections import defaultdict
from typing import Any, Dict, List, Optional
from app.integrations.frappe.client import frappe_client
from app.services.signal_engine import (
    evaluate_customer,
    calculate_portfolio_value_percentiles,
)


class CustomerService:
    def __init__(self):
        self.client = frappe_client

    def get_portfolio_priority_queue(
        self,
        search: Optional[str] = None,
        risk_filter: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """
        Fetches all active loans and related operational signals from Frappe NBFC,
        groups them by customer/applicant, evaluates the deterministic Signal Engine,
        ranks them by Priority Score, and returns the Priority Queue.
        """
        # 1. Fetch all loans
        loan_fields = [
            "name",
            "applicant",
            "loan_amount",
            "disbursed_amount",
            "status",
            "days_past_due",
            "is_npa",
            "manual_npa",
            "loan_restructure_count",
            "written_off_amount",
            "loan_product",
            "posting_date",
            "rate_of_interest",
        ]
        loans = self.client.get_list(
            doctype="Loan",
            fields=loan_fields,
            limit_page_length=500,
            order_by="creation desc",
        )

        # 2. Group loans by applicant (Customer)
        loans_by_customer: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for loan in loans:
            applicant = loan.get("applicant")
            if applicant:
                loans_by_customer[applicant].append(loan)

        # 3. Fetch Customer records
        customer_fields = [
            "name",
            "customer_name",
            "customer_type",
            "customer_group",
            "territory",
            "market_segment",
            "industry",
        ]
        customer_list = self.client.get_list(
            doctype="Customer",
            fields=customer_fields,
            limit_page_length=500,
        )
        customer_map = {c.get("name"): c for c in customer_list if c.get("name")}

        # 4. Fetch overdue Loan Repayment Schedules
        schedules = self.client.get_list(
            doctype="Loan Repayment Schedule",
            fields=["name", "loan", "total_installments_overdue"],
            filters={"total_installments_overdue": [">", 0]},
            limit_page_length=500,
        )
        schedules_by_loan: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for sched in schedules:
            l_name = sched.get("loan")
            if l_name:
                schedules_by_loan[l_name].append(sched)

        # 5. Fetch outstanding Loan Demands
        demands = self.client.get_list(
            doctype="Loan Demand",
            fields=["name", "loan", "outstanding_amount", "demand_date"],
            filters={"outstanding_amount": [">", 0]},
            limit_page_length=500,
        )
        demands_by_loan: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for d in demands:
            l_name = d.get("loan")
            if l_name:
                demands_by_loan[l_name].append(d)

        # 6. Fetch open service tickets (Issues)
        issues = self.client.get_list(
            doctype="Issue",
            fields=["name", "customer", "status", "priority", "subject", "opening_date"],
            filters={"status": ["in", ["Open", "Replied"]]},
            limit_page_length=500,
        )
        issues_by_customer: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
        for iss in issues:
            c_name = iss.get("customer")
            if c_name:
                issues_by_customer[c_name].append(iss)

        # 7. Compute customer exposure & portfolio percentiles
        customers_exposure: Dict[str, float] = {}
        for cust_id, cust_loans in loans_by_customer.items():
            customers_exposure[cust_id] = sum(
                float(l.get("disbursed_amount") or l.get("loan_amount") or 0.0)
                for l in cust_loans
            )
        portfolio_percentiles = calculate_portfolio_value_percentiles(customers_exposure)

        # 8. Evaluate each customer via Signal Engine
        evaluated_queue: List[Dict[str, Any]] = []
        for cust_id, cust_loans in loans_by_customer.items():
            customer_doc = customer_map.get(
                cust_id,
                {"name": cust_id, "customer_name": cust_id}
            )

            # Gather related schedules and demands for this customer's loans
            cust_schedules: List[Dict[str, Any]] = []
            cust_demands: List[Dict[str, Any]] = []
            for l in cust_loans:
                lname = l.get("name")
                if lname:
                    cust_schedules.extend(schedules_by_loan.get(lname, []))
                    cust_demands.extend(demands_by_loan.get(lname, []))

            cust_issues = issues_by_customer.get(cust_id, [])

            eval_res = evaluate_customer(
                customer=customer_doc,
                loans=cust_loans,
                repayment_schedules=cust_schedules,
                demands=cust_demands,
                issues=cust_issues,
                portfolio_value_percentiles=portfolio_percentiles,
            )
            evaluated_queue.append(eval_res)

        # 9. Sort by Priority Score DESC, then Signal Score DESC, then Total Exposure DESC
        evaluated_queue.sort(
            key=lambda x: (
                x["priority_score"],
                x["signal_score"],
                x["total_exposure"],
            ),
            reverse=True,
        )

        # 10. Assign ordinal ranks
        for idx, item in enumerate(evaluated_queue, start=1):
            item["rank"] = idx

        # 11. Calculate summary KPIs for the dashboard
        total_customers = len(evaluated_queue)
        critical_count = sum(1 for x in evaluated_queue if x["risk_level"] == "Critical Risk")
        high_risk_count = sum(1 for x in evaluated_queue if x["risk_level"] == "High Risk")
        medium_risk_count = sum(1 for x in evaluated_queue if x["risk_level"] == "Medium Risk")
        low_risk_count = sum(1 for x in evaluated_queue if x["risk_level"] == "Low Risk")
        at_risk_exposure = sum(
            x["total_exposure"]
            for x in evaluated_queue
            if x["risk_level"] in ["Critical Risk", "High Risk"]
        )
        action_needed_count = sum(
            1 for x in evaluated_queue if x["urgency_level"] in ["IMMEDIATE", "HIGH"]
        )

        # Extract top 4 for live ticker
        live_signals = [
            {
                "customer_id": item["customer_id"],
                "customer_name": item["customer_name"],
                "primary_signal": item["primary_signal"],
                "urgency_level": item["urgency_level"],
                "risk_level": item["risk_level"],
                "action_label": item["recommended_action"]["label"],
                "timeframe": item["recommended_action"]["timeframe"],
                "loan_product": item["primary_loan"]["loan_product"] if item.get("primary_loan") else "General",
                "customer_group": item["customer_group"],
                "total_exposure": item["total_exposure"],
            }
            for item in evaluated_queue
            if item["urgency_level"] in ["IMMEDIATE", "HIGH"]
        ]

        # 12. Apply filters
        filtered_queue = evaluated_queue

        if risk_filter and risk_filter.lower() != "all":
            clean_filter = risk_filter.strip().lower()
            filtered_queue = [
                x for x in filtered_queue
                if clean_filter in x["risk_level"].lower()
            ]

        if search:
            query = search.strip().lower()
            filtered_queue = [
                x for x in filtered_queue
                if query in x["customer_name"].lower()
                or query in x["customer_id"].lower()
                or (x.get("primary_loan") and query in str(x["primary_loan"].get("name", "")).lower())
                or query in x.get("industry", "").lower()
            ]

        paginated_items = filtered_queue[offset : offset + limit]

        return {
            "total": len(filtered_queue),
            "unfiltered_total": total_customers,
            "limit": limit,
            "offset": offset,
            "summary_kpis": {
                "total_customers": total_customers,
                "action_needed_count": action_needed_count,
                "critical_risk_count": critical_count,
                "high_risk_count": high_risk_count,
                "medium_risk_count": medium_risk_count,
                "low_risk_count": low_risk_count,
                "at_risk_exposure": at_risk_exposure,
            },
            "live_signals": live_signals,
            "items": paginated_items,
        }

    def get_customer_quick_view(self, customer_id: str) -> Dict[str, Any]:
        """
        Returns full WHO / WHY / WHAT payload for a single customer drawer.
        """
        # 1. Fetch Customer
        try:
            customer_doc = self.client.get_doc(doctype="Customer", name=customer_id)
        except Exception:
            customers = self.client.get_list(
                doctype="Customer",
                filters={"name": customer_id},
                limit_page_length=1,
            )
            customer_doc = customers[0] if customers else {"name": customer_id, "customer_name": customer_id}

        # 2. Fetch Loans for this applicant
        loan_fields = [
            "name",
            "applicant",
            "loan_amount",
            "disbursed_amount",
            "status",
            "days_past_due",
            "is_npa",
            "manual_npa",
            "loan_restructure_count",
            "written_off_amount",
            "loan_product",
            "posting_date",
            "rate_of_interest",
            "monthly_repayment_amount",
            "repayment_periods",
            "company",
        ]
        loans = self.client.get_list(
            doctype="Loan",
            fields=loan_fields,
            filters={"applicant": customer_id},
            limit_page_length=50,
        )

        loan_names = [l["name"] for l in loans if l.get("name")]

        # 3. Fetch Schedules for these loans
        schedules: List[Dict[str, Any]] = []
        demands: List[Dict[str, Any]] = []
        if loan_names:
            schedules = self.client.get_list(
                doctype="Loan Repayment Schedule",
                fields=["name", "loan", "total_installments_overdue", "status", "monthly_repayment_amount"],
                filters={"loan": ["in", loan_names]},
                limit_page_length=200,
            )
            demands = self.client.get_list(
                doctype="Loan Demand",
                fields=["name", "loan", "outstanding_amount", "demand_date"],
                filters={"loan": ["in", loan_names]},
                limit_page_length=200,
            )

        # 4. Fetch Issues for this customer
        issues = self.client.get_list(
            doctype="Issue",
            fields=["name", "customer", "status", "priority", "subject", "opening_date", "description"],
            filters={"customer": customer_id},
            limit_page_length=50,
        )

        # 5. Evaluate via Signal Engine
        eval_res = evaluate_customer(
            customer=customer_doc,
            loans=loans,
            repayment_schedules=schedules,
            demands=demands,
            issues=issues,
        )

        return {
            "customer_id": customer_id,
            "who": {
                "customer_name": eval_res["customer_name"],
                "customer_type": eval_res["customer_type"],
                "customer_group": eval_res["customer_group"],
                "market_segment": eval_res["market_segment"],
                "territory": eval_res["territory"],
                "industry": eval_res["industry"],
                "total_exposure": eval_res["total_exposure"],
                "loan_count": eval_res["loan_count"],
                "primary_loan": eval_res["primary_loan"],
                "loans": loans,
            },
            "why": {
                "signals": eval_res["signals"],
                "primary_signal": eval_res["primary_signal"],
                "signals_count": eval_res["signals_count"],
                "health_score": eval_res["health_score"],
                "signal_score": eval_res["signal_score"],
                "risk_level": eval_res["risk_level"],
                "family_scores": eval_res["family_scores"],
                "issues": issues,
            },
            "what": {
                "recommended_action": eval_res["recommended_action"],
                "conversation_guidance": eval_res["conversation_guidance"],
            },
            "scores": {
                "priority_score": eval_res["priority_score"],
                "signal_score": eval_res["signal_score"],
                "value_score": eval_res["value_score"],
                "urgency_score": eval_res["urgency_score"],
                "health_score": eval_res["health_score"],
                "risk_level": eval_res["risk_level"],
                "urgency_level": eval_res["urgency_level"],
            },
        }

    def get_customer_full_profile(self, customer_id: str) -> Dict[str, Any]:
        """
        Returns complete customer dossier for the dedicated Full Profile Page.
        Aggregates customer profile, all loans, full repayment ledger, demands,
        schedules, service grievances, and AI Copilot guidance.
        """
        # 1. Fetch Customer
        try:
            customer_doc = self.client.get_doc(doctype="Customer", name=customer_id)
        except Exception:
            customers = self.client.get_list(
                doctype="Customer",
                fields=[
                    "name", "customer_name", "customer_type", "customer_group",
                    "territory", "market_segment", "industry", "mobile_no",
                    "email_id", "primary_address", "tax_id", "website", "creation"
                ],
                filters={"name": customer_id},
                limit_page_length=1,
            )
            customer_doc = customers[0] if customers else {"name": customer_id, "customer_name": customer_id}

        # 2. Fetch all loans for this customer
        loan_fields = [
            "name", "applicant", "loan_amount", "disbursed_amount", "status",
            "days_past_due", "is_npa", "manual_npa", "loan_restructure_count",
            "written_off_amount", "loan_product", "posting_date", "rate_of_interest",
            "monthly_repayment_amount", "repayment_periods", "repayment_frequency",
            "company",
        ]
        loans = self.client.get_list(
            doctype="Loan",
            fields=loan_fields,
            filters={"applicant": customer_id},
            limit_page_length=100,
            order_by="creation desc",
        )
        loan_names = [l["name"] for l in loans if l.get("name")]

        # 3. Fetch Schedules, Demands, and Repayments
        schedules: List[Dict[str, Any]] = []
        demands: List[Dict[str, Any]] = []
        repayments: List[Dict[str, Any]] = []

        if loan_names:
            try:
                schedules = self.client.get_list(
                    doctype="Loan Repayment Schedule",
                    fields=[
                        "name", "loan", "total_installments_paid", "total_installments_raised",
                        "total_installments_overdue", "status", "monthly_repayment_amount",
                        "repayment_start_date", "maturity_date"
                    ],
                    filters={"loan": ["in", loan_names]},
                    limit_page_length=200,
                )
            except Exception:
                schedules = []

            try:
                demands = self.client.get_list(
                    doctype="Loan Demand",
                    fields=[
                        "name", "loan", "applicant", "demand_date", "demand_type", "demand_subtype",
                        "demand_amount", "paid_amount", "waived_amount", "outstanding_amount"
                    ],
                    filters={"loan": ["in", loan_names]},
                    limit_page_length=200,
                    order_by="demand_date desc",
                )
            except Exception:
                demands = []

            try:
                repayments = self.client.get_list(
                    doctype="Loan Repayment",
                    fields=[
                        "name", "against_loan", "applicant", "posting_date",
                        "amount_paid", "principal_amount_paid", "total_interest_paid",
                        "shortfall_amount", "penalty_amount", "repayment_type"
                    ],
                    filters={"against_loan": ["in", loan_names]},
                    limit_page_length=200,
                    order_by="posting_date desc",
                )
            except Exception:
                repayments = []

        # 4. Fetch service issues
        try:
            issues = self.client.get_list(
                doctype="Issue",
                fields=["name", "customer", "status", "priority", "subject", "opening_date", "description"],
                filters={"customer": customer_id},
                limit_page_length=100,
                order_by="opening_date desc",
            )
        except Exception:
            issues = []

        # 5. Evaluate deterministic signals
        eval_res = evaluate_customer(
            customer=customer_doc,
            loans=loans,
            repayment_schedules=schedules,
            demands=demands,
            issues=issues,
        )

        # 6. Aggregate financials
        total_sanctioned = sum(float(l.get("loan_amount") or 0.0) for l in loans)
        total_disbursed = sum(float(l.get("disbursed_amount") or 0.0) for l in loans)
        total_outstanding_demand = sum(float(d.get("outstanding_amount") or 0.0) for d in demands)
        total_repaid = sum(float(r.get("amount_paid") or 0.0) for r in repayments)
        total_shortfall = sum(float(r.get("shortfall_amount") or 0.0) for r in repayments)

        return {
            "customer_id": customer_id,
            "customer": {
                "name": customer_doc.get("name") or customer_id,
                "customer_name": customer_doc.get("customer_name") or customer_id,
                "customer_type": customer_doc.get("customer_type") or "Company",
                "customer_group": customer_doc.get("customer_group") or "Commercial",
                "market_segment": customer_doc.get("market_segment") or "Middle Income",
                "territory": customer_doc.get("territory") or "India",
                "industry": customer_doc.get("industry") or "",
                "mobile_no": customer_doc.get("mobile_no") or "",
                "email_id": customer_doc.get("email_id") or "",
                "primary_address": customer_doc.get("primary_address") or "",
                "tax_id": customer_doc.get("tax_id") or "",
                "website": customer_doc.get("website") or "",
                "creation": customer_doc.get("creation") or "",
            },
            "financial_summary": {
                "total_sanctioned": total_sanctioned,
                "total_disbursed": total_disbursed,
                "total_outstanding_demand": total_outstanding_demand,
                "total_repaid": total_repaid,
                "total_shortfall": total_shortfall,
                "active_loans_count": len([l for l in loans if l.get("status") in ["Active", "Disbursed"]]),
                "total_loans_count": len(loans),
            },
            "loans": loans,
            "schedules": schedules,
            "demands": demands,
            "repayments": repayments,
            "issues": issues,
            "evaluation": eval_res,
        }


customer_service = CustomerService()
