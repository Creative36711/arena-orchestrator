"""Файлы, которые получают готовое имя только целиком и никогда не заменяют чужие."""

from __future__ import annotations

import errno
import os
from pathlib import Path

_NO_HARD_LINKS = (errno.EPERM, errno.ENOSYS, errno.ENOTSUP, errno.EOPNOTSUPP)


def publish(draft: str | Path, name: str | Path) -> bool:
    """Дать черновику имя, если оно свободно, — одним действием системы, которое не может затереть чужой файл.

    ``False`` — на этом диске нет жёстких ссылок, имя не занято. В Linux и macOS у файла после этого два
    имени; удаляет черновик тот, кто его создал.
    """
    if os.name == "nt":
        os.rename(draft, name)  # в Windows rename отказывает, если файл уже есть
        return True
    try:
        os.link(draft, name)
    except OSError as exc:
        if exc.errno not in _NO_HARD_LINKS:
            raise
        return False
    return True
