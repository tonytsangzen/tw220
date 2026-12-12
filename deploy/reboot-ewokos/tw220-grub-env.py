#!/usr/bin/env python3
"""读写 GRUB 环境块（grubenv）——不依赖 grub-editenv / grub-common。

格式与 GRUB load_env/save_env 完全一致（grub-core/commands/loadenv.c）：
固定 1024 字节 = "# GRUB Environment Block\n" 头 + 若干 name=value\n + '#' 填充。
文件必须恰好 1024B，否则 GRUB 拒绝加载。

用法:
  tw220-grub-env.py list   <file>
  tw220-grub-env.py get    <file> <name>        # 不存在时退出码 1、无输出
  tw220-grub-env.py set    <file> <name> <value>
  tw220-grub-env.py unset  <file> <name>
  tw220-grub-env.py --selftest
"""
import os
import sys
import tempfile

SIZE = 1024
HEADER = b"# GRUB Environment Block\n"


def parse(data):
    if len(data) != SIZE or not data.startswith(HEADER):
        raise ValueError("不是合法的 grubenv（需恰好 1024B 且带 GRUB 头）")
    entries = []
    for line in data[len(HEADER):].split(b"\n"):
        if not line or line.startswith(b"#"):
            continue
        name, sep, value = line.partition(b"=")
        if not sep:
            raise ValueError("坏行: %r" % line)
        entries.append((name.decode(), value.decode()))
    return entries


def render(entries):
    body = HEADER
    for name, value in entries:
        if not name or "=" in name or "\n" in name or "\n" in value:
            raise ValueError("非法 name/value: %r=%r" % (name, value))
        body += ("%s=%s\n" % (name, value)).encode()
    if len(body) > SIZE:
        raise ValueError("环境块超出 1024B")
    return body + b"#" * (SIZE - len(body))


def read_entries(path):
    try:
        with open(path, "rb") as f:
            return parse(f.read())
    except FileNotFoundError:
        return []


def write_entries(path, entries):
    data = render(entries)
    # 同目录临时文件 + rename：FAT 上掉电最多丢新值，不会留下半截文件
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)))
    closed = False
    try:
        os.write(fd, data)
        os.fsync(fd)
        os.close(fd)
        closed = True
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        if not closed:
            os.close(fd)
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def upsert(entries, name, value):
    out = [(n, v) for n, v in entries if n != name]
    if value is not None:
        out.append((name, value))
    return out


def selftest():
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "grubenv")
        assert read_entries(p) == []
        write_entries(p, upsert([], "next_entry", "Ewokos"))
        assert os.path.getsize(p) == SIZE
        assert read_entries(p) == [("next_entry", "Ewokos")]
        write_entries(p, upsert(read_entries(p), "next_entry", None))
        assert read_entries(p) == []
        assert os.path.getsize(p) == SIZE
        # 损坏文件必须被拒绝而不是静默重置
        with open(p, "wb") as f:
            f.write(b"garbage")
        try:
            read_entries(p)
        except ValueError:
            pass
        else:
            raise AssertionError("坏文件未被拒绝")
    print("selftest PASS")
    return 0


def main(argv):
    if "--selftest" in argv:
        return selftest()
    if len(argv) < 3:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    op, path = argv[1], argv[2]
    try:
        entries = read_entries(path)
        if op == "list":
            for n, v in entries:
                print("%s=%s" % (n, v))
        elif op == "get":
            name = argv[3]
            for n, v in entries:
                if n == name:
                    print(v)
                    return 0
            return 1
        elif op == "set":
            write_entries(path, upsert(entries, argv[3], argv[4]))
        elif op == "unset":
            write_entries(path, upsert(entries, argv[3], None))
        else:
            print("未知操作: %s" % op, file=sys.stderr)
            return 2
    except (ValueError, OSError) as e:
        print("tw220-grub-env: %s" % e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))