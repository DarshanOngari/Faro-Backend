import httpx
from typing import Any, Dict, List, Optional
from app.core.config import settings


class FrappeClient:
    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        api_secret: Optional[str] = None,
    ):
        self.base_url = (base_url or settings.FRAPPE_URL or "").rstrip("/")
        self.api_key = api_key or settings.FRAPPE_API_KEY
        self.api_secret = api_secret or settings.FRAPPE_API_SECRET

    @property
    def headers(self) -> Dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.api_key and self.api_secret:
            headers["Authorization"] = f"token {self.api_key}:{self.api_secret}"
        return headers

    def check_connection(self) -> Dict[str, Any]:
        """Verify connection to Frappe site."""
        try:
            with httpx.Client(timeout=10.0) as client:
                res = client.get(
                    f"{self.base_url}/api/method/frappe.auth.get_logged_user",
                    headers=self.headers,
                )
                if res.status_code == 200:
                    data = res.json()
                    return {
                        "connected": True,
                        "user": data.get("message"),
                        "frappe_url": self.base_url,
                    }
                return {
                    "connected": False,
                    "status_code": res.status_code,
                    "error": res.text,
                }
        except Exception as e:
            return {"connected": False, "error": str(e)}

    def get_list(
        self,
        doctype: str,
        fields: Optional[List[str]] = None,
        filters: Optional[Dict[str, Any]] = None,
        limit_page_length: int = 50,
        order_by: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Fetch list of documents from Frappe."""
        params: Dict[str, Any] = {
            "limit_page_length": limit_page_length,
        }
        import json
        if fields:
            params["fields"] = json.dumps(fields)
        if filters:
            params["filters"] = json.dumps(filters)
        if order_by:
            params["order_by"] = order_by

        with httpx.Client(timeout=15.0) as client:
            res = client.get(
                f"{self.base_url}/api/resource/{doctype}",
                headers=self.headers,
                params=params,
            )
            res.raise_for_status()
            data = res.json()
            return data.get("data", [])

    def get_doc(self, doctype: str, name: str) -> Dict[str, Any]:
        """Fetch a single document from Frappe."""
        with httpx.Client(timeout=15.0) as client:
            res = client.get(
                f"{self.base_url}/api/resource/{doctype}/{name}",
                headers=self.headers,
            )
            res.raise_for_status()
            data = res.json()
            return data.get("data", {})


frappe_client = FrappeClient()
