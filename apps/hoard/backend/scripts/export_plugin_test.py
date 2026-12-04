"""Hoard's runtime declares its metrics where Hoard answers them, under the
name Hoard reads their token from."""

from __future__ import annotations

import export_plugin

from hoard.core.config import Settings
from seneschal_core import metrics


def test_its_metrics_are_declared_as_hoard_serves_them():
    declared = export_plugin.RUNTIME["metrics"]

    assert declared == {"path": "/api/v1/metrics", "tokenEnv": "METRICS_TOKEN"}
    assert declared["path"] == f"/api/v1{metrics.PATH}"
    assert Settings.model_fields["metrics_token"].validation_alias == declared["tokenEnv"]
