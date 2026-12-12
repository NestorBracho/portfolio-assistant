"""The input guardrail's pure parts (AD-45): the named patterns that end an obvious attack before the model
(`patterns`), and the heuristic that tells the question's language (`language`).

Everything here is public by design and a second line, not a secret (NFR34): the prompt itself still holds Clio's
rules. Standard library only (AD-1). Every module of this package is under the guardrail's hash (`guard-vN`), so a
change to any of them needs a new version in `prompts/versions.json`.
"""
