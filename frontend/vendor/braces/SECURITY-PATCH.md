# Amaris private backport

Based on the MIT-licensed braces 3.0.3 source (tag 3.0.3 at micromatch/braces). Version 3.0.4-amaris.1 is a private backport, not an upstream release. The npm override directs every consumer to this folder.

GHSA-vfj7-8cjw-p6xm is mitigated by limiting combined brace/parenthesis parsing to 64 nested blocks, before recursive work. Compile, stringify and expand walkers separately limit direct AST inputs to depth 65. Excessive nesting raises a controlled SyntaxError; normal glob syntax, quoting and expansion retain the upstream implementation. Other source files and the license are unchanged.

Tests cover adversarial inputs below the upstream length limit, direct AST inputs, supported boundary, normal matching and resolution from micromatch. Replace with a verified upstream fix when available; do not remove the override merely because the audit is clean.
