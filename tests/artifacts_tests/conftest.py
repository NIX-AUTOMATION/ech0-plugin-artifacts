"""The engine's own tests: the public/private registry the migration reaches is nix-publish's. Here its stand-in is
registry_fake.RegistryFile, over the same visibility.json with the same shapes, bound for every test as plugin.py binds
the real peer."""

import pytest


@pytest.fixture(autouse=True)
def publications_registry():
    from artifacts_tests.registry_fake import RegistryFile
    from backend.adapters import publications_binding

    publications_binding.bind(RegistryFile)
    yield
    publications_binding.bind(None)
