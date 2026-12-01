def calculate_total(items):
    return sum(float(item["quantity"]) * float(item["unit_price"]) for item in items)
