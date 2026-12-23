"""Fail closed when a history fixture unexpectedly starts a model."""

raise SystemExit("Only explicitly mocked providers are permitted in this fixture.")
