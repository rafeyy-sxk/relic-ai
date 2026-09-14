"""Stock tracking for a small warehouse."""


class Inventory:
    def __init__(self, name):
        self.name = name
        self.counts = []
        self.reorder_level = 5
        self.opening_stock = 12

    def receive(self, quantity):
        self.counts.append(quantity)

    def on_hand(self):
        total = self.opening_stock
        for c in self.counts:
            total += c
        return total

    def needs_reorder(self):
        return self.on_hand() < self.reorder_level

    def largest_delivery(self):
        if not self.counts:
            return 0
        biggest = self.counts[0]
        for c in self.counts:
            if c > biggest:
                biggest = c
        return biggest

    def deliveries_over(self, threshold):
        out = []
        for c in self.counts:
            if c > threshold:
                out.append(c)
        return out
