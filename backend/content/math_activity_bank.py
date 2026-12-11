"""Deterministic, original practice items; published curriculum sources are not bundled."""
from random import Random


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
        return ["percentages", "budgeting"]
    return ["number-patterns", "linear-equations"] if track == "caps-mathematics" and level in ("7", "8", "9") else [
        "linear-equations", "quadratic-roots",
    ]


def make_items(track, level, topic, attempt_id):
    rng = Random(attempt_id.int)
    band = (int(level) - 7) if track.startswith("caps") else (int(level) - 2)
    items = []
    for i in range(1, 6):
        x = rng.randrange(2 + band, 12 + 3 * band) + i
        y = rng.randrange(2, 7 + band) + i
        if topic == "number-patterns":
            target = rng.randrange(5 + band, 10 + band)
            numbers = ", ".join(str(x + d * y) for d in range(3))
            question, answer = f"Find term {target} of the pattern {numbers}, ...", x + (target - 1) * y
            steps = [f"Subtract consecutive terms to find the common difference, {y}.",
                     f"Use a(n) = first term + (n - 1) × difference: {x} + ({target} - 1) × {y} = {answer}."]
        elif topic == "linear-equations":
            rhs = y * x + i
            question, answer = f"Solve {y}x + {i} = {rhs} for x.", x
            steps = [f"Subtract {i} from both sides to get {y}x = {rhs - i}.",
                     f"Divide both sides by {y}: x = {answer}."]
        elif topic == "quadratic-roots":
            question, answer = f"Find the positive root of x² - {x*x} = 0.", x
            steps = [f"Add {x*x} to both sides to get x² = {x*x}.",
                     f"The two square roots are ±{x}. Only {x} is positive."]
        elif topic == "percentages":
            total, rate = 20 * x, 5 * y
            question, answer = f"An item costs R{total}. Find a {rate}% discount in rand, not the sale price.", total * rate // 100
            steps = [f"Convert {rate}% to the fraction {rate}/100.",
                     f"Multiply R{total} by {rate}/100. The discount is R{answer}."]
        elif topic == "budgeting":
            budget, expense, saving = 80 * x, 10 * y, 15 * i
            question, answer = f"You have R{budget}. You spend R{expense} and set aside R{saving}. How many rand remain available?", budget - expense - saving
            steps = [f"Add spending and the amount set aside: {expense} + {saving} = {expense + saving} rand.",
                     f"Subtract this amount from the budget: {budget} - {expense + saving} = R{answer}."]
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
