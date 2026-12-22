"""What a customer who pays by transfer needs to know."""
from __future__ import annotations

import os


def instructions(order_id: str) -> str:
    return f"À régler par virement sur le compte {os.environ['TRANSFER_IBAN']}, référence {order_id}."
