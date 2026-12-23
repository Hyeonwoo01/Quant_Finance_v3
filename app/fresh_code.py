"""새 코드가 배포되면 메모리에 남은 예전 모듈을 버린다.

Streamlit은 시작 파일이 있는 app 폴더의 모듈만 살핀다. 그대로 두면 배포한 뒤에도 화면만 새것이고, assistant 같은 다른 폴더의 코드는
서버를 다시 켤 때까지 예전 것이 돈다 (2026-12-23: 고친 챗봇이 사이트에서 계속 예전 방식으로 GPT를 불렀다).
"""
import logging
import sys
import threading
from pathlib import Path

import streamlit as st

ROOT = Path(__file__).resolve().parent.parent
_lock = threading.Lock()
_now = logging.makeLogRecord({})
_read_at = _now.created - _now.relativeCreated / 1000      # 이 서버가 켜진 시각. 지금 메모리에 있는 모듈은 모두 그 뒤에 읽었다


def forget_old_code(root: Path = ROOT) -> bool:
    """모듈을 읽은 뒤에 저장소의 파이썬 파일이 바뀌었으면, 읽어 둔 모듈과 그 코드로 만든 캐시를 모두 버린다. 다음 import가 새 파일을 읽는다."""
    global _read_at
    files = {p: p.stat().st_mtime for p in root.glob("*/*.py")}
    changed = max(files.values())
    with _lock:                                            # 여러 방문자가 함께 들어와도 한 번만
        if changed <= _read_at:
            return False
        for name, module in list(sys.modules.items()):
            if name != __name__ and getattr(module, "__file__", None) and Path(module.__file__).resolve() in files:
                del sys.modules[name]
        st.cache_resource.clear()
        _read_at = changed
    return True
