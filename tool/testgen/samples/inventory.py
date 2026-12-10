"""Small stock-keeping module used to try test generation (Week 8, stage 0).

Standard library only. Written on purpose in the style of the generated code
(long functions, repeated checks), so that it is also something to refactor.
"""

from dataclasses import dataclass, field


class StockError(ValueError):
    """Raised when a stock operation is not allowed."""


@dataclass
class Item:
    sku: str
    name: str
    price: float
    quantity: int = 0
    tags: list[str] = field(default_factory=list)


class Inventory:
    def __init__(self, max_items: int = 100):
        if max_items <= 0:
            raise StockError("max_items must be positive")
        self.max_items = max_items
        self.items: dict[str, Item] = {}
        self.history: list[tuple[str, str, int]] = []

    def add_item(self, sku: str, name: str, price: float, quantity: int = 0) -> Item:
        if not sku or not sku.strip():
            raise StockError("sku is empty")
        if sku in self.items:
            raise StockError("sku exists: " + sku)
        if price < 0:
            raise StockError("price is negative")
        if quantity < 0:
            raise StockError("quantity is negative")
        if len(self.items) >= self.max_items:
            raise StockError("inventory is full")
        item = Item(sku.strip(), name.strip(), round(price, 2), quantity)
        self.items[item.sku] = item
        self.history.append(("add", item.sku, quantity))
        return item

    def receive(self, sku: str, amount: int) -> int:
        if sku not in self.items:
            raise StockError("unknown sku: " + sku)
        if amount <= 0:
            raise StockError("amount must be positive")
        self.items[sku].quantity = self.items[sku].quantity + amount
        self.history.append(("receive", sku, amount))
        return self.items[sku].quantity

    def ship(self, sku: str, amount: int) -> int:
        if sku not in self.items:
            raise StockError("unknown sku: " + sku)
        if amount <= 0:
            raise StockError("amount must be positive")
        if self.items[sku].quantity < amount:
            raise StockError("not enough stock")
        self.items[sku].quantity = self.items[sku].quantity - amount
        self.history.append(("ship", sku, amount))
        return self.items[sku].quantity

    def total_value(self) -> float:
        total = 0.0
        for sku in self.items:
            item = self.items[sku]
            total = total + item.price * item.quantity
        return round(total, 2)

    def low_stock(self, limit: int = 5) -> list[str]:
        result = []
        for sku in sorted(self.items):
            if self.items[sku].quantity <= limit:
                result.append(sku)
        return result


def price_with_discount(price: float, quantity: int, member: bool = False) -> float:
    if price < 0 or quantity < 0:
        raise StockError("negative input")
    total = price * quantity
    if quantity >= 100:
        total = total * 0.85
    elif quantity >= 50:
        total = total * 0.9
    elif quantity >= 10:
        total = total * 0.95
    if member:
        if total > 1000:
            total = total - 50
        else:
            total = total * 0.98
    return round(total, 2)


def parse_line(line: str) -> tuple[str, int]:
    """Parse 'SKU:quantity' into (sku, quantity)."""
    if ":" not in line:
        raise StockError("missing ':'")
    sku, _, number = line.partition(":")
    sku = sku.strip()
    number = number.strip()
    if not sku:
        raise StockError("sku is empty")
    if not number.lstrip("-").isdigit():
        raise StockError("quantity is not a number")
    return sku, int(number)
