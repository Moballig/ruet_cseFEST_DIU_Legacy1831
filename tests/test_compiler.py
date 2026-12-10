"""Compiler unit tests (plan §11): compile the R-1 and R-2 texts and compare with
the §1.7 reference JSON exactly; add paraphrased variants that must compile equal.

Run: pytest tests/test_compiler.py
"""
from __future__ import annotations

REFERENCE_R1: dict = {}
REFERENCE_R2: dict = {}
