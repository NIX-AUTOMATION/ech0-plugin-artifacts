"""serve_status: the listing is the manager's rows, each decorated by the caller; the logs are the manager's."""

from backend.features.serve import status as handler


class Apps:
    def list_apps(self):
        return [{"name": "a", "path": "/apps/a/", "command": "c", "cwd": "/x", "port": 1, "strip_prefix": False, "mode": "always",
                 "running": False, "listening": False, "exit_code": 3}]

    def logs(self, name, lines):
        if name == "nobody":
            raise ValueError("no such app")
        return f"{name}:{lines}"


def test_each_row_is_decorated_and_keeps_its_keys_in_order():
    rows = handler.listing(Apps(), lambda row: {**row, "urls": "stub"})
    assert rows == [{"name": "a", "path": "/apps/a/", "command": "c", "cwd": "/x", "port": 1, "strip_prefix": False, "mode": "always",
                     "running": False, "listening": False, "exit_code": 3, "urls": "stub"}]
    assert list(rows[0])[-2:] == ["exit_code", "urls"]


def test_the_logs_are_the_managers_and_a_name_that_is_no_app_is_a_value_error():
    assert handler.logs(Apps(), "a", 5) == "a:5"
    try:
        handler.logs(Apps(), "nobody", 5)
    except ValueError as err:
        assert str(err) == "no such app"
    else:
        raise AssertionError("a name that is no app must raise")
