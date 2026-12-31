"""Helpers for the tests of the service: a bundle made without MLflow, and its test client."""

import zipfile

import pandas as pd
import skops.io
from fastapi.testclient import TestClient

from elec_mlops import bundle
from elec_mlops.service import create_app

HOLIDAYS = "holiday_date,holiday_name\n2025-01-01,1er janvier\n2031-12-25,Noël\n"


def make_bundle(folder, recipe, model, hours, check_day, holidays=HOLIDAYS):
    """The same files as the export command, for any recipe and model."""
    content = skops.io.dumps(model, compression=zipfile.ZIP_DEFLATED)
    facts = {"model_version": 7, "last_training_day": "2025-03-15", "data_commit": "d" * 40}
    example = bundle.example(recipe, model, hours, pd.Timestamp(check_day))
    bundle.write(folder, recipe, facts, content, holidays.encode(), example)
    return folder


def client_of(folder) -> TestClient:
    """Use it in a `with` block: the bundle is loaded at the start."""
    # An unexpected error must be seen as the caller sees it, not raised in the test.
    return TestClient(create_app(folder), raise_server_exceptions=False)
