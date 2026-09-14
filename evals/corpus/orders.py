"""Order routing. Every branch here was added by a different person."""


def route(kind, priority, express):
    if kind == "standard":
        if priority > 5:
            return "warehouse-fast"
        elif express:
            return "warehouse-express"
        else:
            return "warehouse"
    elif kind == "fragile":
        if priority > 5:
            return "handling-fast"
        return "handling"
    elif kind == "digital":
        return "download"
    else:
        return "manual-review"


def priorities(orders):
    out = []
    for o in orders:
        out.append(o * 2)
    return out


def urgent_count(orders, threshold):
    count = 0
    for o in orders:
        if o > threshold:
            count += 1
    return count


def total_weight(weights):
    total = 0
    for w in weights:
        total = total + w
    return total
