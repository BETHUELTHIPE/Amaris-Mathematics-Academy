"""Keep Lambda code separate for tests and package it inline for CloudFormation."""
import argparse
import textwrap
from pathlib import Path

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    output = parser.parse_args().output
    here = Path(__file__).parent
    template = (here / "stack.yml.in").read_text()
    marker = "          __HANDLER__"
    if template.count(marker) != 1:
        raise ValueError("Expected one verified Lambda insertion point")
    layout = here.parents[2] / "backend" / "amaris_cms" / "letterhead_layout.py"
    code = layout.read_text() + "\n\n" + (here / "archive.py").read_text()
    output.write_text(template.replace(marker, textwrap.indent(code, "          ").rstrip()))
