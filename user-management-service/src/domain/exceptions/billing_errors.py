class BillingUnavailableError(Exception):
    """Checkout is impossible because no payment provider is configured."""

    error_code = "BILLING_UNAVAILABLE"

    def __init__(self) -> None:
        super().__init__("Billing is unavailable")
