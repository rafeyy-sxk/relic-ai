"""Sensor readings from the plant floor."""


def to_celsius(readings):
    out = []
    for r in readings:
        out.append((r - 32) * 5 / 9)
    return out


def average(readings):
    if len(readings) == 0:
        return 0
    total = 0
    for r in readings:
        total += r
    return total / len(readings)


def coldest(readings):
    if not readings:
        return None
    lowest = readings[0]
    for r in readings:
        if r < lowest:
            lowest = r
    return lowest


def hottest(readings):
    if not readings:
        return None
    highest = readings[0]
    for r in readings:
        if r > highest:
            highest = r
    return highest


def out_of_range(readings, low, high):
    out = []
    for r in readings:
        if r < low or r > high:
            out.append(r)
    return out
