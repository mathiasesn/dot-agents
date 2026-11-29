ORDERS = {
    42: [
        {"id": 1, "item": "book", "amount": 12.5},
        {"id": 2, "item": "pen", "amount": 1.2},
        {"id": 3, "item": "lamp", "amount": 30.0},
    ],
}


def fetch_rows(user_id):
    return ORDERS.get(user_id, [])
