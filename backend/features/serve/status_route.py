"""serve_status: its HTTP routes, adapters for `GET /apps` and `GET /apps/<name>/logs` in contexts/artifacts/routes.py,
through the `nix.artifacts` v1 contract."""

from __future__ import annotations

from ...lib import contracts


def get_apps(self) -> None:
    self._json(self._through_plugin(contracts.ARTIFACTS, "apps.list"))
    return


def get_app_logs(self, path) -> None:
    name = path[len("/apps/"):-len("/logs")]
    try:
        self._json(self._through_plugin(contracts.ARTIFACTS, "apps.logs", {"name": name}))
    except LookupError as err:
        self._json({"error": str(err)}, 404)
    return
