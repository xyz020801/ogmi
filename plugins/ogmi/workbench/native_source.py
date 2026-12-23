"""Reject redirected, linked, and non-regular local records."""

import stat


def local_file(path):
    try:
        s = path.stat()
        if not stat.S_ISREG(s.st_mode) or s.st_nlink != 1 or path.resolve(strict=True) != path:
            raise OSError
        return s.st_size, s.st_mtime_ns, s.st_ino
    except (OSError, RuntimeError) as e:
        raise RuntimeError("本地会话记录缺失或路径异常，暂不能核实终稿。") from e
