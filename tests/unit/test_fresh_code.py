"""배포로 파일이 바뀌면 메모리에 남은 예전 모듈을 버리고 새로 읽는다."""
import importlib
import os
import sys
from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from app import fresh_code

APP = Path(__file__).resolve().parents[2] / "app"


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """모듈 하나가 있는 작은 저장소. 파일은 서버가 켜지기 전에 만들어진 것으로 둔다."""
    (tmp_path / "shop").mkdir()
    write(tmp_path / "shop" / "__init__.py", "", 1000)
    write(tmp_path / "shop" / "price.py", "VALUE = 'old'\n", 1000)
    monkeypatch.syspath_prepend(tmp_path)
    monkeypatch.setattr(fresh_code, "_read_at", 2000)
    yield tmp_path
    for name in [n for n in sys.modules if n.split(".")[0] == "shop"]:
        del sys.modules[name]


def write(path: Path, text: str, at: int) -> None:
    path.write_text(text)
    os.utime(path, (at, at))


def test_nothing_is_read_again_while_files_are_the_same(repo):
    module = importlib.import_module("shop.price")
    assert not fresh_code.forget_old_code(repo) and importlib.import_module("shop.price") is module


def test_a_deployment_replaces_modules_and_the_objects_made_from_them_once(repo):
    made = []

    @st.cache_resource
    def tools():
        made.append(importlib.import_module("shop.price").VALUE)
        return made[-1]

    tools(), tools()
    write(repo / "shop" / "price.py", "VALUE = 'newer'\n", 3000)
    assert fresh_code.forget_old_code(repo) and tools() == "newer" and made == ["old", "newer"]
    module = importlib.import_module("shop.price")
    assert not fresh_code.forget_old_code(repo) and importlib.import_module("shop.price") is module      # 같은 배포에는 한 번만
    assert "pytest" in sys.modules and sys.modules["app.fresh_code"] is fresh_code                       # 저장소 밖의 모듈은 그대로


def test_the_site_checks_for_new_code_before_it_loads_a_page(monkeypatch):
    called = []
    monkeypatch.setattr(fresh_code, "forget_old_code", lambda: called.append(1))
    monkeypatch.setattr(st, "navigation", lambda *a, **k: pytest.fail("화면을 먼저 읽었다") if not called else st.stop())
    at = AppTest.from_file(str(APP / "streamlit_app.py"), default_timeout=30).run()
    assert not at.exception and called == [1]
