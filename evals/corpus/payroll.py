"""Payroll. Overtime was bolted on in 2019 and never revisited."""

OVERTIME_THRESHOLD = 40
OVERTIME_MULTIPLIER = 1.5


def base_pay(hours, rate):
    if hours > OVERTIME_THRESHOLD:
        normal = OVERTIME_THRESHOLD * rate
        extra = (hours - OVERTIME_THRESHOLD) * rate * OVERTIME_MULTIPLIER
        return normal + extra
    return hours * rate


def total_hours(entries):
    total = 0
    for e in entries:
        total = total + e
    return total


def overtime_entries(entries):
    out = []
    for e in entries:
        if e > OVERTIME_THRESHOLD:
            out.append(e)
    return out


def busiest_week(entries):
    if not entries:
        return 0
    busiest = entries[0]
    for e in entries:
        if e > busiest:
            busiest = e
    return busiest


def deduct(amount, percent):
    if percent <= 0:
        return amount
    if percent >= 100:
        return 0
    return amount - (amount * percent / 100)
