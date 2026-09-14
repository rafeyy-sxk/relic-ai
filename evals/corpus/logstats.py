"""Counting things in log lines. Predates anyone using a real parser."""


def severities(lines):
    out = []
    for line in lines:
        if ":" in line:
            out.append(line.split(":")[0])
        else:
            out.append("UNKNOWN")
    return out


def count_errors(lines):
    count = 0
    for line in lines:
        if line.startswith("ERROR"):
            count = count + 1
    return count


def longest_line(lines):
    if not lines:
        return ""
    longest = lines[0]
    for line in lines:
        if len(line) > len(longest):
            longest = line
    return longest


def total_length(lines):
    total = 0
    for line in lines:
        total += len(line)
    return total
