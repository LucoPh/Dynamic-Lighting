"""Shared test setup."""

import pathlib

import pytest


@pytest.fixture(autouse=True)
def custom_integrations(enable_custom_integrations):
    """Let Home Assistant load the integration."""


@pytest.fixture(autouse=True)
def storage(hass_storage):
    """Keep stored data in memory."""


@pytest.fixture
def hass_config_dir():
    """Use the repository as the configuration folder."""
    return str(pathlib.Path(__file__).parent.parent)


@pytest.fixture(name="mock_bluetooth_adapters")
def no_bluetooth():
    """Skip the Bluetooth setup of the test kit, which is not needed here."""
