"""A small legacy module, kept for the README walkthrough.

Nothing here is wrong. It is just written the way code gets written when it
works and nobody goes back to it: manual accumulation, index-based iteration,
and a hand-rolled maximum.
"""


def calculate_total(items, discount=0):
    result = 0
    for item in items:
        result = result + item
    if discount > 0:
        result = result - (result * discount / 100)
    return result


def process_data(data):
    output = []
    for i in range(len(data)):
        if data[i] % 2 == 0:
            output.append(data[i] * 2)
        else:
            output.append(data[i])
    return output


def find_max(numbers):
    if not numbers:
        return None
    max_val = numbers[0]
    for n in numbers:
        if n > max_val:
            max_val = n
    return max_val


class DataProcessor:
    def __init__(self, name):
        self.name = name
        self.data = []

    def add(self, value):
        self.data.append(value)

    def get_sum(self):
        total = 0
        for x in self.data:
            total += x
        return total

    def get_average(self):
        if len(self.data) == 0:
            return 0
        return self.get_sum() / len(self.data)
