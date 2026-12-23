"""Deterministic, original practice items; published curriculum sources are not bundled."""

from random import Random

from .math_activity_ncv import PRACTICE as NCV_PRACTICE
from .math_activity_ncv import make_ncv_items

_CAPS_PRACTICE = {
    "caps-mathematics": {
        "7": "rectangle-perimeter",
        "8": "pythagoras",
        "9": "straight-line-gradient",
        "10": "exponent-laws",
        "11": "compound-growth",
        "12": "derivative-at-a-point",
    },
    "caps-mathematical-literacy": {
        "10": "unit-prices",
        "11": "painting-and-area",
        "12": "map-scales",
    },
}


def tracks():
    return {
        "caps-mathematics": [str(n) for n in range(7, 13)],
        "caps-mathematical-literacy": ["10", "11", "12"],
        "ncv-mathematics": ["2", "3", "4"],
        "ncv-mathematical-literacy": ["2", "3", "4"],
    }


def topics(track, level):
    if level not in tracks().get(track, []):
        return []
    if track.endswith("-literacy"):
        core = ["percentages", "budgeting"]
    elif track == "caps-mathematics" and level in ("7", "8", "9"):
        core = ["number-patterns", "linear-equations"]
    else:
        core = ["linear-equations", "quadratic-roots"]
    if (ncv := NCV_PRACTICE.get((track, level))) is not None:
        return [*core, ncv[0]]
    extra = _CAPS_PRACTICE.get(track, {}).get(level)
    return core + [extra] if extra else core


def make_items(track, level, topic, attempt_id):
    if topic not in topics(track, level):
        raise ValueError("Unsupported activity topic for this level")
    rng = Random(attempt_id.int)
    band = (int(level) - 7) if track.startswith("caps") else (int(level) - 2)
    if (ncv := NCV_PRACTICE.get((track, level))) is not None and topic == ncv[0]:
        return make_ncv_items(rng, band, ncv[1])
    items = []
    distinct_x = None
    if _CAPS_PRACTICE.get(track, {}).get(level) == topic:
        distinct_x = rng.sample(range(6 + band, 20 + 3 * band), k=5)
    for i in range(1, 6):
        x = rng.randrange(2 + band, 12 + 3 * band) + i
        if distinct_x is not None:
            x = distinct_x[i - 1]
        y = rng.randrange(2, 7 + band) + i
        if topic == "number-patterns":
            target = rng.randrange(5 + band, 10 + band)
            numbers = ", ".join(str(x + d * y) for d in range(3))
            question, answer = f"Find term {target} of the pattern {numbers}, ...", x + (target - 1) * y
            steps = [
                f"Subtract consecutive terms to find the common difference, {y}.",
                f"Use a(n) = first term + (n - 1) × difference: {x} + ({target} - 1) × {y} = {answer}.",
            ]
        elif topic == "linear-equations":
            rhs = y * x + i
            question, answer = f"Solve {y}x + {i} = {rhs} for x.", x
            steps = [
                f"Subtract {i} from both sides to get {y}x = {rhs - i}.",
                f"Divide both sides by {y}: x = {answer}.",
            ]
        elif topic == "quadratic-roots":
            question, answer = f"Find the positive root of x² - {x*x} = 0.", x
            steps = [
                f"Add {x*x} to both sides to get x² = {x*x}.",
                f"The two square roots are ±{x}. Only {x} is positive.",
            ]
        elif topic == "percentages":
            total, rate = 20 * x, 5 * y
            question, answer = (
                f"An item costs R{total}. Find a {rate}% discount in rand, not the sale price.",
                total * rate // 100,
            )
            steps = [
                f"Convert {rate}% to the fraction {rate}/100.",
                f"Multiply R{total} by {rate}/100. The discount is R{answer}.",
            ]
        elif topic == "budgeting":
            budget, expense, saving = 80 * x, 10 * y, 15 * i
            question, answer = (
                f"You have R{budget}. You spend R{expense} and set aside R{saving}. How many rand remain available?",
                budget - expense - saving,
            )
            steps = [
                f"Add spending and the amount set aside: {expense} + {saving} = {expense + saving} rand.",
                f"Subtract this amount from the budget: {budget} - {expense + saving} = R{answer}.",
            ]
        elif topic == "rectangle-perimeter":
            question = f"A rectangle is {x} cm long and {y} cm wide. Find its perimeter in centimetres."
            answer = 2 * (x + y)
            steps = [
                f"Add the lengths of one pair of adjacent sides: {x} + {y} = {x + y} cm.",
                f"There are two sides of each length, so the perimeter is 2 × {x + y} = {answer} cm.",
            ]
        elif topic == "pythagoras":
            a, b = 3 * x, 4 * x
            question = (
                f"The two shorter sides of a right triangle are {a} cm and {b} cm. Find the hypotenuse in centimetres."
            )
            answer = 5 * x
            steps = [
                f"Pythagoras gives c² = {a}² + {b}² = {a*a + b*b}.",
                f"Take the positive square root: c = {answer} cm.",
            ]
        elif topic == "straight-line-gradient":
            slope = y if i % 2 else -y
            x2, y2 = x + i, y + i * slope
            question = (
                f"Find the gradient of the line through ({x}, {y}) and ({x2}, {y2}). Include a minus sign if needed."
            )
            answer = slope
            steps = [
                f"Change in y: {y2} − {y} = {i * slope}. Change in x: {x2} − {x} = {i}.",
                f"Divide the change in y by the change in x: {i * slope} ÷ {i} = {answer}.",
            ]
        elif topic == "exponent-laws":
            numerator, denominator = x + y, y
            question = f"Simplify a^{numerator} ÷ a^{denominator} for a ≠ 0. Write only the resulting exponent."
            answer = x
            steps = [
                f"For powers with the same non-zero base, subtract the denominator exponent: {numerator} − "
                f"{denominator}.",
                f"The power is a^{answer}, so the resulting exponent is {answer}.",
            ]
        elif topic == "compound-growth":
            principal = 100 * x
            rate = (5, 10, 15, 20, 25)[(i - 1) % 5]
            # At 10% and 20% a multiple of R100 yields a whole-rand two-year balance;
            # a multiple of R400 does so for 5%, 15%, and 25% as well.
            if rate % 10:
                principal *= 4
            year_one = principal * (100 + rate) // 100
            answer = year_one * (100 + rate) // 100
            question = (
                f"R{principal} earns {rate}% interest per year, compounded annually. "
                "With no deposits or withdrawals, find the balance after two years in rand."
            )
            steps = [
                f"Multiply the starting balance by (100 + {rate})/100 to get R{year_one} after year one.",
                f"Multiply the new balance by the same factor for year two: R{year_one} × {100 + rate}/100 = "
                f"R{answer}.",
            ]
        elif topic == "derivative-at-a-point":
            point = i - 3
            answer = 2 * x * point + y
            question = f"Given f(x) = {x}x² + {y}x + {i}, find the value of f'({point})."
            steps = [
                f"Differentiate term by term using the power rule: f'(x) = {2*x}x + {y}.",
                f"Substitute x = {point}: {2*x} × ({point}) + {y} = {answer}.",
            ]
        elif topic == "unit-prices":
            quantity, cost = x, x * y
            question = f"{quantity} identical exercise books cost R{cost} in total. Find the cost per book in rand."
            answer = y
            steps = [
                f"Unit price means the cost for one book. Divide the total cost by {quantity}.",
                f"R{cost} ÷ {quantity} = R{answer} per book.",
            ]
        elif topic == "painting-and-area":
            door_width, door_height = i, 2
            answer = x * y - door_width * door_height
            question = (
                f"A rectangular wall is {x} m wide and {y} m high, including a rectangular unpainted panel "
                f"{door_width} m wide by {door_height} m high. Find the painted area in square metres."
            )
            steps = [
                f"The whole wall has area {x} × {y} = {x*y} m². The panel is {door_width} × {door_height} = "
                f"{2*door_width} m².",
                f"Subtract the unpainted area: {x*y} − {2*door_width} = {answer} m².",
            ]
        elif topic == "map-scales":
            factor = 100_000 * i
            answer = i * x
            question = (
                f"On a map with scale 1:{factor}, a route measures {x} cm. Find the real route length in kilometres."
            )
            steps = [
                f"Each centimetre on the map represents {factor} cm in reality. Multiply: {factor} × {x} = "
                f"{factor*x} cm.",
                f"Divide by 100 000 centimetres per kilometre: {factor*x} ÷ 100 000 = {answer} km.",
            ]
        else:
            raise ValueError("Unsupported activity topic")
        items.append({"number": i, "question": question, "answer": answer, "steps": steps})
    return items


def grade_items(items, answers):
    """The model never awards marks. An unreadable cell must not reach here."""
    if len(items) != len(answers) or any(type(value) is not int for value in answers):
        raise ValueError("Each numbered final answer must be confirmed")
    return sum(item["answer"] == value for item, value in zip(items, answers, strict=True))


def passes(earned, possible):
    return possible > 0 and earned * 100 >= possible * 80
