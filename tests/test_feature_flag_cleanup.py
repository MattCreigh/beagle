"""Regression coverage for the inert feature-flag cleanup.

The former ``beagle.feature_flags`` module and ``constants.FEATURE_FLAGS``
declared switches that no runtime path consumed. Keeping them advertised a
configurable surface that was actually inert. These tests prevent either
surface from being reintroduced without a functional consumer.
"""

from __future__ import annotations

import importlib.util

import beagle.constants as constants


def test_standalone_feature_flag_module_is_removed() -> None:
    assert importlib.util.find_spec("beagle.feature_flags") is None


def test_constants_do_not_advertise_inert_flags() -> None:
    assert not hasattr(constants, "FEATURE_FLAGS")
