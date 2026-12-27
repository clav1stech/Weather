# -*- coding: utf-8 -*-
"""Rattache les tests Node du planificateur (tools/scheduler/) à la suite."""

import os
import shutil
import subprocess

import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.mark.skipif(shutil.which("node") is None, reason="Node absent")
def test_planificateur_cloudflare():
    res = subprocess.run(
        ["node", "--test", "tools/scheduler/scheduler.test.mjs"], cwd=_ROOT,
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    assert res.returncode == 0, res.stdout + res.stderr
