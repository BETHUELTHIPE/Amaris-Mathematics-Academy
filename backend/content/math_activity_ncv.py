"""Original NC(V) practice. Official guides inform the skill, not the question text."""


def power_of_power(n, m, _rng):
    answer = -n * m
    question = f"For a ≠ 0, write (a^(-{n}))^{m} as a single power of a. Write only the exponent."
    steps = [
        "When raising a power to another power, multiply the exponents.",
        f"The exponent is (-{n}) × {m} = {answer}.",
    ]
    return question, answer, steps


def factorised_roots(n, m, _rng):
    high = n + m
    total, product = n + high, n * high
    question = f"Solve x² - {total}x + {product} = 0. Write the larger root only."
    steps = [
        f"The roots sum to {total} and multiply to {product}: the factors are (x - {n})(x - {high}).",
        f"Set each factor to zero to get x = {n} or x = {high}. The larger root is {high}.",
    ]
    return question, high, steps


def complex_product(n, m, rng):
    a, b = rng.randrange(2, 7), rng.randrange(2, 8)
    real, imagined = n * m - a * b, n * b + m * a
    question = f"Multiply ({n} + {a}i)({m} + {b}i), where i² = -1. Write the coefficient of i only."
    steps = [
        f"Expand: {n*m} + {n*b}i + {a*m}i + {a*b}i². Replace i² by -1.",
        f"The real part is {real}. The coefficient of i is {n*b} + {a*m} = {imagined}.",
    ]
    return question, imagined, steps


def fencing(n, m, _rng):
    length, width, gate = n + 10, m + 6, 2 + n % 3
    answer = 2 * (length + width) - gate
    question = (
        f"A rectangular garden is {length} m long and {width} m wide. A {gate} m gate opening needs no fence. "
        "How many metres of fencing are needed to enclose the rest?"
    )
    steps = [
        f"Find the full perimeter: 2 × ({length} + {width}) = {2*(length+width)} m.",
        f"Subtract the gate opening: {2*(length+width)} - {gate} = {answer} m.",
    ]
    return question, answer, steps


def workshop_profit(n, m, rng):
    items, sale, unit_cost, rent = 2 * n, 30 + 2 * m, 15 + m, 10 * rng.randrange(5, 12)
    income = items * sale
    costs = items * unit_cost + rent
    answer = income - costs
    question = (
        f"A workshop makes and sells {items} plant stands at R{sale} each. Materials cost R{unit_cost} per stand "
        f"and the stall costs R{rent} in total. These are its only costs. Find the profit in rand."
    )
    steps = [
        f"Sales income is {items} × R{sale} = R{income}.",
        f"Total costs are {items} × R{unit_cost} + R{rent} = R{costs}.",
        f"Profit is income minus costs: R{income} - R{costs} = R{answer}.",
    ]
    return question, answer, steps


def delivery_median(n, m, rng):
    middle = n + 12
    ordered = [middle - m - 2, middle - 3, middle - 1, middle, middle + 2, middle + 4, middle + m + 20]
    shuffled = ordered[:]
    rng.shuffle(shuffled)
    data = ", ".join(map(str, shuffled))
    question = f"Seven deliveries took {data} minutes. Find the median delivery time in minutes."
    steps = [
        "Put the times in ascending order: " + ", ".join(map(str, ordered)) + ".",
        f"With seven values the middle is the fourth, so the median time is {middle} minutes.",
    ]
    return question, middle, steps


PRACTICE = {
    ("ncv-mathematics", "2"): ("power-of-a-power", power_of_power),
    ("ncv-mathematics", "3"): ("factorising-quadratics", factorised_roots),
    ("ncv-mathematics", "4"): ("complex-number-products", complex_product),
    ("ncv-mathematical-literacy", "2"): ("fencing-and-perimeter", fencing),
    ("ncv-mathematical-literacy", "3"): ("workshop-profit", workshop_profit),
    ("ncv-mathematical-literacy", "4"): ("median-delivery-time", delivery_median),
}


def make_ncv_items(rng, band, exercise):
    """Sample distinct lead values so worksheets never repeat the same prompt."""
    numbers = rng.sample(range(6 + band, 24 + 3 * band), k=5)
    items = []
    for number, lead in enumerate(numbers, start=1):
        question, answer, steps = exercise(lead, rng.randrange(3, 10 + band), rng)
        items.append({"number": number, "question": question, "answer": answer, "steps": steps})
    return items
