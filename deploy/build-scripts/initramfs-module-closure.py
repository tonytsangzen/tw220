#!/usr/bin/env python3
"""从 modules.dep 算出一个目标模块的依赖闭包，并生成只含闭包的 modules.dep。

用法：
  python3 initramfs-module-closure.py --dep <modules.dep> \
      --target kernel/drivers/net/wireless/ath/ath11k/ath11k_pci.ko.xz \
      --target-plus kernel/drivers/soc/qcom/... (可选，多目标) \
      --list-out /var/tmp/rec/modlist.txt --dep-out /var/tmp/rec/modules.dep
--list-out 写的是相对 modules.dep 的路径（一行一个），给 tar 当成员名用。
"""
import argparse
import sys


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dep", required=True)
    ap.add_argument("--target", action="append", default=[])
    ap.add_argument("--list-out", required=True)
    ap.add_argument("--dep-out", required=True)
    args = ap.parse_args()

    deps: dict[str, list[str]] = {}
    with open(args.dep, encoding="utf-8") as fh:
        for line in fh:
            line = line.rstrip("\n")
            if not line or line.startswith("#") or ":" not in line:
                continue
            head, _, rest = line.partition(":")
            deps[head] = rest.split()

    seen: set[str] = set()
    stack = list(args.target)
    missing: list[str] = []
    while stack:
        mod = stack.pop()
        if mod in seen:
            continue
        if mod not in deps:
            missing.append(mod)
            seen.add(mod)
            continue
        seen.add(mod)
        stack.extend(deps[mod])

    ordered = sorted(seen)
    with open(args.list_out, "w", encoding="utf-8") as fh:
        for mod in ordered:
            fh.write(mod + "\n")

    with open(args.dep_out, "w", encoding="utf-8") as fh:
        for mod in ordered:
            fh.write(f"{mod}: {' '.join(deps.get(mod, []))}\n")

    total = sum(1 for m in ordered if m in deps)
    print(f"闭包 {len(ordered)} 个模块（含依赖），其中 {total} 个能在 modules.dep 里找到")
    for mod in ordered:
        print(f"  {'!' if mod not in deps else ' '} {mod}")
    if missing:
        print("注意：上面标 ! 的模块在 modules.dep 里没有条目（名字可能拼错）", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
