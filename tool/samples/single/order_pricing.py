"""Order pricing for a small online shop (trial code for the refactoring tool).

Computes the subtotal, discounts, coupon, shipping and tax of an order and
formats an invoice and a receipt. Standard library only, no input or output.

Written on purpose in the style of generated code: long functions, deep
nesting, repeated blocks and magic numbers, so that it is something to refactor.
Every function is deterministic, so that characterization tests can pin it.
"""

from dataclasses import dataclass, field

TAX_RATES = {"TR": 0.20, "DE": 0.19, "FR": 0.20, "US": 0.0, "UK": 0.20}
REDUCED_TAX_RATES = {"TR": 0.10, "DE": 0.07, "FR": 0.055, "US": 0.0, "UK": 0.0}
CATEGORIES = ("book", "electronics", "clothing", "food", "toy")
TIERS = ("standard", "silver", "gold")


class PricingError(ValueError):
    """Raised when an order cannot be priced."""


@dataclass
class Product:
    sku: str
    name: str
    price: float
    category: str
    weight_kg: float = 0.5


@dataclass
class OrderLine:
    product: Product
    quantity: int


@dataclass
class Customer:
    name: str
    country: str
    tier: str = "standard"
    orders_count: int = 0


@dataclass
class Order:
    customer: Customer
    lines: list[OrderLine] = field(default_factory=list)
    coupon_code: str = ""
    express: bool = False


def validate_order(order: Order) -> list[str]:
    errors = []
    if order.customer is None:
        errors.append("customer is missing")
    else:
        if not order.customer.name or not order.customer.name.strip():
            errors.append("customer name is empty")
        if order.customer.country not in TAX_RATES:
            errors.append("country is not supported: " + str(order.customer.country))
        if order.customer.tier not in TIERS:
            errors.append("tier is not known: " + str(order.customer.tier))
        if order.customer.orders_count < 0:
            errors.append("orders_count is negative")
    if len(order.lines) == 0:
        errors.append("order has no lines")
    else:
        for i in range(len(order.lines)):
            line = order.lines[i]
            if line.quantity <= 0:
                errors.append("line " + str(i + 1) + ": quantity must be positive")
            if line.quantity > 100:
                errors.append("line " + str(i + 1) + ": quantity is above 100")
            if line.product.price < 0:
                errors.append("line " + str(i + 1) + ": price is negative")
            if line.product.category not in CATEGORIES:
                errors.append("line " + str(i + 1) + ": category is not known")
            if line.product.weight_kg < 0:
                errors.append("line " + str(i + 1) + ": weight is negative")
    return errors


def line_total(line: OrderLine) -> float:
    total = line.product.price * line.quantity
    if line.product.category == "book":
        if line.quantity >= 10:
            total = total * 0.85
        elif line.quantity >= 5:
            total = total * 0.9
    elif line.product.category == "food":
        if line.quantity >= 12:
            total = total * 0.88
        elif line.quantity >= 6:
            total = total * 0.95
    elif line.product.category == "clothing":
        if line.quantity >= 3:
            total = total * 0.9
    return round(total, 2)


def calculate_subtotal(order: Order) -> float:
    subtotal = 0.0
    for line in order.lines:
        subtotal = subtotal + line_total(line)
    return round(subtotal, 2)


def calculate_discount(order: Order, subtotal: float) -> float:
    discount = 0.0
    if order.customer.tier == "gold":
        if subtotal >= 500:
            discount = subtotal * 0.12
        elif subtotal >= 200:
            discount = subtotal * 0.08
        else:
            discount = subtotal * 0.05
    elif order.customer.tier == "silver":
        if subtotal >= 500:
            discount = subtotal * 0.08
        elif subtotal >= 200:
            discount = subtotal * 0.05
        else:
            discount = subtotal * 0.02
    else:
        if subtotal >= 500:
            discount = subtotal * 0.03
    if order.customer.orders_count == 0:
        discount = discount + 10
    elif order.customer.orders_count >= 50:
        discount = discount + subtotal * 0.02
    if discount > subtotal * 0.25:
        discount = subtotal * 0.25
    return round(discount, 2)


def apply_coupon(code: str, amount: float, order: Order) -> float:
    if code is None or code == "":
        return 0.0
    code = code.strip().upper()
    if code == "WELCOME10":
        if order.customer.orders_count == 0:
            return round(min(amount * 0.10, 30.0), 2)
        return 0.0
    elif code == "BOOKS15":
        book_total = 0.0
        for line in order.lines:
            if line.product.category == "book":
                book_total = book_total + line_total(line)
        return round(book_total * 0.15, 2)
    elif code == "FLAT25":
        if amount >= 150:
            return 25.0
        return 0.0
    elif code == "FREESHIP":
        return 0.0
    else:
        raise PricingError("coupon is not known: " + code)


def total_weight(order: Order) -> float:
    weight = 0.0
    for line in order.lines:
        weight = weight + line.product.weight_kg * line.quantity
    return round(weight, 3)


def calculate_shipping(order: Order, amount: float) -> float:
    if order.coupon_code and order.coupon_code.strip().upper() == "FREESHIP":
        return 0.0
    weight = total_weight(order)
    country = order.customer.country
    if country == "TR":
        if amount >= 300 and not order.express:
            return 0.0
        cost = 4.99
        if weight > 5:
            cost = cost + (weight - 5) * 0.8
    elif country == "DE" or country == "FR":
        if amount >= 400 and not order.express:
            return 0.0
        cost = 9.99
        if weight > 5:
            cost = cost + (weight - 5) * 1.5
    else:
        cost = 19.99
        if weight > 5:
            cost = cost + (weight - 5) * 2.5
    if order.express:
        cost = cost * 1.75 + 5
    return round(cost, 2)


def calculate_tax(order: Order, discount_rate: float) -> float:
    country = order.customer.country
    tax = 0.0
    for line in order.lines:
        amount = line_total(line) * (1 - discount_rate)
        if line.product.category == "book" or line.product.category == "food":
            tax = tax + amount * REDUCED_TAX_RATES[country]
        else:
            tax = tax + amount * TAX_RATES[country]
    return round(tax, 2)


def calculate_order_total(order: Order) -> dict:
    errors = validate_order(order)
    if len(errors) > 0:
        raise PricingError("; ".join(errors))
    subtotal = calculate_subtotal(order)
    discount = calculate_discount(order, subtotal)
    coupon = apply_coupon(order.coupon_code, subtotal - discount, order)
    if discount + coupon > subtotal:
        coupon = round(subtotal - discount, 2)
    net = round(subtotal - discount - coupon, 2)
    if subtotal > 0:
        discount_rate = (discount + coupon) / subtotal
    else:
        discount_rate = 0.0
    shipping = calculate_shipping(order, net)
    tax = calculate_tax(order, discount_rate)
    total = round(net + shipping + tax, 2)
    return {
        "subtotal": subtotal,
        "discount": discount,
        "coupon": coupon,
        "net": net,
        "shipping": shipping,
        "tax": tax,
        "total": total,
    }


def format_invoice(order: Order) -> str:
    totals = calculate_order_total(order)
    text = "INVOICE\n"
    text = text + "Customer: " + order.customer.name + " (" + order.customer.country + ")\n"
    text = text + "-" * 40 + "\n"
    for line in order.lines:
        name = line.product.name
        if len(name) > 20:
            name = name[:17] + "..."
        text = text + name.ljust(20) + str(line.quantity).rjust(4) + ("%.2f" % line_total(line)).rjust(12) + "\n"
    text = text + "-" * 40 + "\n"
    text = text + "Subtotal".ljust(24) + ("%.2f" % totals["subtotal"]).rjust(12) + "\n"
    if totals["discount"] > 0:
        text = text + "Discount".ljust(24) + ("-%.2f" % totals["discount"]).rjust(12) + "\n"
    if totals["coupon"] > 0:
        text = text + "Coupon".ljust(24) + ("-%.2f" % totals["coupon"]).rjust(12) + "\n"
    text = text + "Shipping".ljust(24) + ("%.2f" % totals["shipping"]).rjust(12) + "\n"
    text = text + "Tax".ljust(24) + ("%.2f" % totals["tax"]).rjust(12) + "\n"
    text = text + "TOTAL".ljust(24) + ("%.2f" % totals["total"]).rjust(12) + "\n"
    return text


def format_receipt(order: Order) -> str:
    totals = calculate_order_total(order)
    text = "RECEIPT\n"
    text = text + "-" * 40 + "\n"
    for line in order.lines:
        name = line.product.name
        if len(name) > 20:
            name = name[:17] + "..."
        text = text + name.ljust(20) + str(line.quantity).rjust(4) + ("%.2f" % line_total(line)).rjust(12) + "\n"
    text = text + "-" * 40 + "\n"
    saved = totals["discount"] + totals["coupon"]
    if saved > 0:
        text = text + "You saved".ljust(24) + ("%.2f" % saved).rjust(12) + "\n"
    text = text + "TOTAL".ljust(24) + ("%.2f" % totals["total"]).rjust(12) + "\n"
    return text


def parse_order_text(text: str, catalog: dict[str, Product], customer: Customer) -> Order:
    order = Order(customer=customer)
    if text is None:
        raise PricingError("text is empty")
    for raw in text.splitlines():
        row = raw.strip()
        if row == "" or row.startswith("#"):
            continue
        if row.lower().startswith("coupon:"):
            order.coupon_code = row[7:].strip()
            continue
        if row.lower() == "express":
            order.express = True
            continue
        parts = row.rsplit("x", 1)
        if len(parts) != 2:
            raise PricingError("cannot read line: " + row)
        sku = parts[0].strip()
        if sku not in catalog:
            raise PricingError("sku is not in the catalog: " + sku)
        try:
            quantity = int(parts[1].strip())
        except ValueError:
            raise PricingError("quantity is not a number: " + parts[1].strip())
        found = False
        for line in order.lines:
            if line.product.sku == sku:
                line.quantity = line.quantity + quantity
                found = True
        if not found:
            order.lines.append(OrderLine(product=catalog[sku], quantity=quantity))
    return order

