"""What the faults of the shop have to come to."""

INITIAL = {"orders": 3, "notes": 1, "reviews": 1}
SEARCH = "GET /orders/search?q={marker}"
EXPECTED: dict[str, tuple[str, set[str]]] = {
    "order-by-id": ("GET /orders/{id}", {"ann", "bob", "cleo"}),
    "list-all": ("GET /orders", {"ann", "bob", "cleo"}),
    "search-wide": (SEARCH, {"ann", "bob", "cleo"}),
    "invoice-extra-field": ("GET /orders/{id}/invoice", {"bob", "cleo"}),
    "error-message": ("GET /orders/{id}", {"ann", "bob", "cleo"}),
    "cache": ("GET /orders/{id}/invoice", {"ann", "bob", "cleo", "guest"}),
    "guest-read": ("GET /orders/{id}", {"guest"}),
    "team-wide": ("GET /teams/{team}/orders", {"ann", "bob", "cleo"}),
    "patch-other": ("PATCH /notes/{id}", {"ann", "bob", "cleo", "sam"}),
    "patch-refused-but-done": ("PATCH /notes/{id}", {"ann", "bob", "cleo"}),
    "delete-other": ("DELETE /notes/{id}", {"ann", "bob", "cleo"}),
    "header-leak": ("GET /orders/{id}", {"ann", "bob", "cleo"}),
    "cursor": ("GET /orders", {"ann", "bob", "cleo"}),
    "invoice-uppercase": ("GET /orders/{id}/invoice", {"bob", "cleo"}),
    "review-text": ("GET /reviews", {"ann", "bob", "cleo", "guest"}),
}
