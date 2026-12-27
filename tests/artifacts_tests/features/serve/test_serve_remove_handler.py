"""serve_remove: the app stops being one, its approval goes, and the journal says who did it."""

import pytest

from backend.features.serve import remove as handler


class Apps:
    def __init__(self, error=None):
        self.removed, self.error = [], error

    def remove(self, name):
        if self.error:
            raise self.error
        self.removed.append(name)


class Approvals:
    def __init__(self):
        self.dropped = []

    def drop(self, names):
        self.dropped.append(names)


@pytest.mark.parametrize("by_panel, line", [(False, "dash quitada"), (True, "dash quitada desde el panel")])
def test_remove_drops_the_approval_and_says_who_did_it(by_panel, line):
    apps, approvals, journal = Apps(), Approvals(), []
    handler.remove(apps, approvals, "dash", lambda kind, text: journal.append((kind, text)), by_panel=by_panel)
    assert apps.removed == ["dash"] and approvals.dropped == [["dash"]] and journal == [("apps", line)]


def test_a_refusal_leaves_the_approval_and_the_journal_alone():
    approvals, journal = Approvals(), []
    with pytest.raises(ValueError, match="not vetted"):
        handler.remove(Apps(ValueError("not vetted")), approvals, "dash", lambda kind, text: journal.append(text))
    assert approvals.dropped == [] and journal == []
