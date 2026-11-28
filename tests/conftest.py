"""测试引导：在导入 app.main 前把默认数据库指到临时目录。"""

from __future__ import annotations

import os
import tempfile

os.environ.setdefault(
    "PRINT_DB_PATH", os.path.join(tempfile.mkdtemp(prefix="print-test-"), "default.sqlite3")
)
