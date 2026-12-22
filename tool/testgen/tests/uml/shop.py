"""A shop that follows tool/umlgen/samples/shop.puml: the reference code of the UML conformance tests (#296)."""

from __future__ import annotations


class Product:
    def __init__(self, sku: str, price: float, stock: int = 0):
        self.sku = sku
        self.price = price
        self.stock = stock

    def reserve(self, quantity: int) -> bool:
        if quantity <= 0 or quantity > self.stock:
            return False
        self.stock -= quantity
        return True


class DigitalProduct(Product):
    def __init__(self, sku: str, price: float, download_url: str):
        super().__init__(sku, price, stock=10**9)
        self.download_url = download_url


class Cart:
    def __init__(self):
        self.items: dict[str, tuple[Product, int]] = {}

    def add(self, product: Product, quantity: int) -> None:
        if not product.reserve(quantity):
            raise ValueError(f"not enough {product.sku}")
        old = self.items.get(product.sku, (product, 0))[1]
        self.items[product.sku] = (product, old + quantity)

    def total(self) -> float:
        return round(sum(p.price * n for p, n in self.items.values()), 2)


class Order:
    def __init__(self, cart: Cart):
        self.cart = cart
        self.status = "open"

    def pay(self, amount: float) -> bool:
        if self.status != "open" or amount < self.cart.total():
            return False
        self.status = "paid"
        return True

    def cancel(self) -> None:
        self.status = "cancelled"
