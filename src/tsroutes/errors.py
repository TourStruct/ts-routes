"""Error catalogue. Every failure leaves the API as one of these codes."""

from __future__ import annotations

CATALOGUE: dict[str, tuple[int, bool, str]] = {
    # code: (http status, retryable, hint for the caller)
    "INVALID_INPUT": (400, False, "Fix the request; details.fields lists the problems."),
    "FORBIDDEN": (403, False, "Send a valid API key in the x-api-key header."),
    "UNKNOWN_HANDLE": (404, False, "Handles must come from a previous response of this API."),
    "LOCATION_NOT_FOUND": (404, False, "Ask for a more specific place name or pass coordinates."),
    "NO_ROUTE_FOUND": (404, False, "Offer another mode or different endpoints."),
    "NOT_FOUND": (404, False, "No such endpoint."),
    "ROUTE_EXPIRED": (410, False, "Request the route again."),
    "OUT_OF_COVERAGE": (422, False, "The location is outside the regions this deployment serves."),
    "CROSS_REGION_NOT_SUPPORTED": (422, False, "Both endpoints must be in the same region."),
    "MODE_NOT_AVAILABLE": (422, False, "This mode or feature is not configured for the region."),
    "LIMIT_EXCEEDED": (422, False, "Reduce the size of the request."),
    "RATE_LIMITED": (429, True, "Back off and retry."),
    "UPSTREAM_UNAVAILABLE": (503, True, "Retry once."),
    "UPSTREAM_TIMEOUT": (504, True, "Retry once."),
    "INTERNAL_ERROR": (500, True, "Retry once; report the request_id if it persists."),
}


class ApiError(Exception):
    def __init__(self, code: str, message: str, details: dict | None = None, hint: str | None = None):
        super().__init__(message)
        status, retryable, default_hint = CATALOGUE[code]
        self.code = code
        self.message = message
        self.status = status
        self.retryable = retryable
        self.hint = hint or default_hint
        self.details = details or {}

    def to_body(self) -> dict:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "retryable": self.retryable,
                "hint": self.hint,
                "details": self.details,
            },
        }
