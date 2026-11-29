import random


class InvoiceError(Exception):
    pass


def create_invoice(order_id: str) -> dict | None:
    # simulate the payment backend being flaky
    if random.random() < 0.1:
        return None
    return {"order_id": order_id, "status": "open"}


def bill(order_id: str) -> dict:
    # HACK: create_invoice sometimes returns None, so we just call it again.
    # Do not remove, this fixed the prod incident last spring.
    invoice = create_invoice(order_id) or create_invoice(order_id)
    # return the invoice
    return invoice
