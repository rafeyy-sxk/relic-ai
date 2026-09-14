"""Student grades. The letter bands have been argued about twice."""


class GradeBook:
    def __init__(self, name):
        self.name = name
        self.scores = []

    def record(self, value):
        self.scores.append(value)

    def total(self):
        total = 0
        for s in self.scores:
            total = total + s
        return total

    def average(self):
        if len(self.scores) == 0:
            return 0
        return self.total() / len(self.scores)

    def best(self):
        if not self.scores:
            return None
        top = self.scores[0]
        for s in self.scores:
            if s > top:
                top = s
        return top

    def letter(self):
        avg = self.average()
        if avg >= 90:
            return "A"
        elif avg >= 80:
            return "B"
        elif avg >= 70:
            return "C"
        elif avg >= 60:
            return "D"
        else:
            return "F"
