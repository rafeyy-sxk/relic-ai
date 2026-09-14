"""Invoice maths, written years ago and never touched since."""


def line_total(prices, quantities):
    total = 0
    for i in range(len(prices)):
        total = total + prices[i] * quantities[i]
    return total


def apply_discount(amount, percent):
    if percent < 0:
        return amount
    if percent > 100:
        percent = 100
    return amount - (amount * percent / 100)


def with_tax(amount, rate):
    return amount + (amount * rate / 100)


def invoice_total(prices, quantities, percent, rate):
    subtotal = line_total(prices, quantities)
    discounted = apply_discount(subtotal, percent)
    return with_tax(discounted, rate)


def largest_line(prices):
    if not prices:
        return None
    biggest = prices[0]
    for p in prices:
        if p > biggest:
            biggest = p
    return biggest
