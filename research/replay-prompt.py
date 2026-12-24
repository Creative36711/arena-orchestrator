"""Локальное воспроизведение промпта аудитора из репозитория.

Собирает временную БД через публичный API Store, применяет сохранённые ответы
(предложение миссии и результат исполнителя) и сравнивает пересобранный промпт
с тем, что был выдан на ПК (SHA-256 6764b58c...).

Step id в БД программа выдаёт случайно (uuid4), поэтому после применения ответа
id шагов переименовываются на пилотные — иначе промпт отличается только этими
идентификаторами.
"""
import hashlib
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(REPO))

from arena_orchestrator.database import initialize, migrate  # noqa: E402
from arena_orchestrator.store import Store  # noqa: E402

PILOT_PROMPT = HERE / "auditor-prompt-step-3.txt"
EXPECTED_SHA = "6764b58cc4d1d4f278b00703d5a52d8b36c1ac47d4f7a62cadd0cc139a0cc38a"

PROJECT_ID = "b0e180ca47d84696866cc3f7f6e14415"
MISSION_ID = "5ecb772260bd4556adf7131ab85684fd"
BASE_SHA = "66b70f1c86840b21378b7be02b21c1fdcaa5fa5b"
REPO_URL = "https://github.com/Creative36711/arena-orchestrator.git"
PROJECT_NAME = "arena-orchestrator"

STEP_1 = "step-1-7de294ec729f4706"
STEP_2 = "step-2-534234679c524f0d"
STEP_3 = "step-3-7f6f7bb546a14118"


def rename_step(db, old_prefix, new_id):
    """Переименовать шаг (и ссылки на него) на id пилота."""
    conn = sqlite3.connect(db)
    conn.execute("PRAGMA foreign_keys=OFF")
    rows = [row[0] for row in conn.execute(
        "SELECT id FROM steps WHERE id LIKE ?", (old_prefix + "%",))]
    if not rows:
        conn.close()
        raise SystemExit("нет шага с префиксом %s" % old_prefix)
    old_id = rows[0]
    conn.execute("UPDATE steps SET id=? WHERE id=?", (new_id, old_id))
    conn.execute("UPDATE answers SET step_id=? WHERE step_id=?", (new_id, old_id))
    conn.execute("UPDATE events SET answer_step_id=? WHERE answer_step_id=?", (new_id, old_id))
    conn.execute("UPDATE steps SET audited_step_id=? WHERE audited_step_id=?", (new_id, old_id))
    conn.commit()
    conn.close()
    return old_id


def main() -> int:
    proposal = json.loads((HERE / "replay-proposal.json").read_text(encoding="utf-8"))
    executor = json.loads((HERE / "replay-executor.json").read_text(encoding="utf-8"))

    tmp = Path(tempfile.mkdtemp(prefix="ao-replay-"))
    db = tmp / "replay.db"
    initialize(db)
    migrate(db)
    store = Store(db)
    store.create_project(PROJECT_NAME, REPO_URL, PROJECT_ID)
    store.select_project(PROJECT_ID)
    store.new_mission(PROJECT_ID, proposal["goal"], BASE_SHA, MISSION_ID)

    # Шаг 1: предложение миссии (step_id шага выдала программа).
    conn = sqlite3.connect(db)
    open_step_1 = conn.execute("SELECT id FROM steps WHERE status='open'").fetchone()[0]
    conn.close()
    store.apply_result({**proposal, "step_id": open_step_1})
    rename_step(db, open_step_1, STEP_1)

    # Шаг 2: результат исполнителя.
    conn = sqlite3.connect(db)
    open_step_2 = conn.execute("SELECT id FROM steps WHERE status='open'").fetchone()[0]
    conn.close()
    store.apply_result({**executor, "step_id": open_step_2})
    rename_step(db, open_step_2, STEP_2)

    # Открытый шаг аудитора получает id пилота.
    conn = sqlite3.connect(db)
    open_step_3 = conn.execute("SELECT id FROM steps WHERE status='open'").fetchone()[0]
    conn.close()
    rename_step(db, open_step_3, STEP_3)

    regenerated = store.next_prompt(PROJECT_ID)
    regen_bytes = regenerated.encode("utf-8")
    regen_sha = hashlib.sha256(regen_bytes).hexdigest()

    # На ПК промпт печатался в stdout и перенаправлялся в файл. Windows в
    # текстовом режиме stdout превращает каждый "\n" в "\r\n", а print()
    # добавляет завершающий перевод строки. Поэтому байты файла на ПК — это
    # next_prompt() + print(), с LF->CRLF.
    win_bytes = (regenerated + "\n").replace("\n", "\r\n").encode("utf-8")
    win_sha = hashlib.sha256(win_bytes).hexdigest()

    pilot_bytes = PILOT_PROMPT.read_bytes()
    pilot_sha = hashlib.sha256(pilot_bytes).hexdigest()

    print("PILOT_BYTES=%d PILOT_SHA256=%s" % (len(pilot_bytes), pilot_sha))
    print("REGEN_BYTES=%d REGEN_SHA256=%s" % (len(regen_bytes), regen_sha))
    print("PILOT_MATCHES_EXPECTED=%s" % (pilot_sha == EXPECTED_SHA))
    print("WINDOWS_CAPTURE_BYTES=%d WINDOWS_CAPTURE_SHA256=%s" % (len(win_bytes), win_sha))
    print("BYTE_IDENTICAL=%s" % (win_bytes == pilot_bytes))
    if win_bytes != pilot_bytes:
        print("NOTE=с версии 0.3.3 промпт отличается двумя местами: разделом «Файлы и "
              "инструменты» и уточнённой фразой в секции ответа; побайтовое совпадение "
              "ожидается только на коммите 66b70f1...")
        import difflib
        a = pilot_bytes.decode("utf-8").replace("\r\n", "\n").splitlines()
        b = win_bytes.decode("utf-8").replace("\r\n", "\n").splitlines()
        diff = list(difflib.unified_diff(a, b, "pilot", "regen", lineterm="", n=1))
        print("DIFF_LINES=%d" % len(diff))
        for line in diff[:80]:
            print(line[:400])
    print("TMPDIR=%s" % tmp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
