import pytest

from chronotrace.errors import ChronoTraceError
from chronotrace.git import run_git
from chronotrace.impact import impact
from chronotrace.load import load
from chronotrace.sample import SAMPLE_DIR, build_sample_repo

FILES = {
    "src/app/__init__.py": "from .core import run\n",
    "src/app/core.py": """
import os
from app import helpers as h

LIMIT = 3

def run():
    return h.clean(LIMIT)

def unused():
    clean = os.path.join
    return clean("a", "b")

class Base:
    def save(self):
        return self.check()
    def check(self):
        return True

class Child(Base):
    def go(self):
        return self.save()
""",
    "src/app/helpers.py": """
def clean(value):
    return value

@register
def hook():
    pass
""",
    "src/app/web.py": """
import app

def page(store):
    store.save()
    return app.run()

if __name__ == "__main__":
    page(None)
""",
    "src/app/late.py": """
def load():
    from app.web import page
    return page
""",
    "src/app/plain_folder/deep.py": """
from ..helpers import clean

class Tidy:
    def one(self):
        return clean(1)
    two = one
""",
    "tests/test_app.py": """
from unittest.mock import patch

def test_run():
    with patch("app.core.run"):
        pass
""",
    "old.py": "print 'python 2'\n",
    "setup.cfg": "[options.entry_points]\nconsole_scripts =\n    app = app.core:run\n",
}


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    folder = tmp_path_factory.mktemp("impact")
    repo = folder / "repo"
    for name, text in FILES.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text.lstrip("\n"), encoding="utf-8")
    run_git(repo, "init", "--quiet")
    run_git(repo, "add", "--all")
    run_git(repo, "-c", "user.name=Ana", "-c", "user.email=a@example.com", "commit", "-qm", "Go")
    load(folder / "test.duckdb", None, repo, issues=[])
    return folder / "test.duckdb"


def users(result):
    return {(use.path, use.inside) for use in result.direct}


def test_uses_are_followed_through_aliases_and_re_exports(db):
    assert ("src/app/core.py", "run") in users(impact(db, "clean"))
    run = impact(db, "app.core.run")
    assert ("src/app/web.py", "page") in users(run)
    assert ("src/app/__init__.py", None) in users(run)


def test_folders_without_init_and_class_bodies_are_understood(db):
    assert ("src/app/plain_folder/deep.py", "Tidy.one") in users(impact(db, "clean"))
    assert users(impact(db, "Tidy.one")) == {("src/app/plain_folder/deep.py", "Tidy")}


def test_a_local_name_is_not_mistaken_for_a_function(db):
    assert all(use.inside != "unused" for use in impact(db, "clean").direct)


def test_inherited_methods_are_certain_and_unknown_objects_are_possible(db):
    save = impact(db, "Base.save")
    assert users(save) == {("src/app/core.py", "Child.go")}
    assert [(use.path, use.inside) for use in save.possible] == [("src/app/web.py", "page")]


def test_indirect_users_are_listed(db):
    assert (2, "src/app/web.py:page") in impact(db, "clean").indirect
    assert (2, "src/app/late.py") in impact(db, "core.py").indirect


def test_strings_and_settings_are_reported(db):
    run = impact(db, "src/app/core.py:run")
    assert [use.path for use in run.possible] == ["tests/test_app.py"]
    assert run.possible[0].in_test
    assert run.mentions == ["setup.cfg:3:    app = app.core:run"]


def test_warnings(db):
    assert any("decorator" in note for note in impact(db, "hook").notes)
    assert any("run directly" in note for note in impact(db, "web.py").notes)
    assert any("1 Python files could not" in note for note in impact(db, "clean").notes)


def test_unclear_names_are_explained(db):
    for subject, message in [
        ("nothing", "No Python file, function or class"),
        ("src/Main.java", "another language"),
        ("core.py:nothing", "No Python file, function or class called nothing"),
    ]:
        with pytest.raises(ChronoTraceError, match=message):
            impact(db, subject)


def test_the_sample_answers_can_i_delete_loyalty(tmp_path):
    build_sample_repo(tmp_path / "repo")
    load(tmp_path / "test.duckdb", SAMPLE_DIR, tmp_path / "repo")
    result = impact(tmp_path / "test.duckdb", "shop/loyalty.py")
    assert users(result) == {("shop/orders.py", None), ("shop/orders.py", "fulfil")}
