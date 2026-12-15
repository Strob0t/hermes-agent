import pytest

from hermes_cli.goals import manager as goals


@pytest.fixture(autouse=True)
def _close_goal_dbs(monkeypatch):
    # Tests drop goals._DB_CACHE without closing it; the leaked sqlite handles reach the 1024 fd
    # limit of the image build.
    opened = []
    acquire = goals._acquire_session_db

    def tracked(home):
        db = acquire(home)
        opened.append(db)
        return db

    monkeypatch.setattr(goals, "_acquire_session_db", tracked)
    yield
    for db in opened:
        goals._release_session_db(db)
