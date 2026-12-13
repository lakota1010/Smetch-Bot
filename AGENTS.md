# Maintaining Smetch Bot

Smetch Bot serves the Smetch Rat Social Club. Read README.md, CONTRIBUTING.md and docs/ARCHITECTURE.md. Keep community features in separate modules under app/modules and list reviewed modules in app/modules/__init__.py.

Use synthetic data, temporary storage and mocked Discord interactions. Never add tokens, private server data or league records. Avoid live startup and guild sync during offline validation.

Run the core tests with `python -m pytest -q --ignore=tests/ccl`. For shared or league changes, install the league requirements and run `python -m pytest -q`. Run `python -m ruff check .` and `python -m ruff format --check .`. Document changes and follow-up work.

Keep CCL code under app/modules/ccl. Preserve pairing rules and random call order, session ownership, version checks and publication reservations. Never automatically resend an uncertain announcement.
