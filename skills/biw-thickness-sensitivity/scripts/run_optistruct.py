#!/usr/bin/env python
"""跑 OptiStruct，并在 <job>.0.sens 落地后可选提前终止（灵敏度只需迭代 0）。

用法:
    python run_optistruct.py <deck.fem> [--threads 14] [--solver-bat ...] [--stop-at-sens]
                             [--timeout-min 180] [--config config.json]

为什么要提前停：SOL 200 的 DSA 在迭代 0 就把 .0.sens 写盘，之后优化器继续迭代
（每轮数分钟~数十分钟）对本任务没有意义。8.6 M 自由度的 BIW：静力 ~15 min，
DSA ~50 min，提前停可省掉后半程。

求解器路径按「盘符 × 模板」现找（`OPTISTRUCT_BAT` 环境变量 > `--solver-bat` >
config 的 `solver_bat` > 自动发现）。不要在这里写死某台机器的盘符路径：换台机器就是
错的路径，而且照样能"跑起来"，然后 10 分钟后才发现找的是空目录。
"""
import argparse, glob, json, os, re, subprocess, sys, time

# <盘>:/<模板>/<年限>/hwsolvers/scripts/optistruct.bat
TEMPLATES = ("Altair", r"Program Files\Altair", r"Program Files (x86)\Altair",
             "Program Files\\Altair\\2020", "Altair\\2020")
_SCAN_LETTERS = "CDEFGHIJKLMNOPQRSTUVWXYZ"
_TAIL = 65536          # 只看 .out 末尾 64 KB，大模型的 .out 几十 MB，反复全读会拖慢轮询


def find_solver():
    """返回第一个存在的 optistruct.bat，找不到返回 None。"""
    for letter in _SCAN_LETTERS:
        for tpl in TEMPLATES:
            base = letter + ":" + "/" + tpl.replace("\\", "/")
            for pat in (base + "/*/hwsolvers/scripts/optistruct.bat",
                        base + "/hwsolvers/scripts/optistruct.bat"):
                hits = sorted(glob.glob(pat))
                if hits:
                    return hits[-1]
    return None


def sens_ready(path):
    if not os.path.exists(path) or os.path.getsize(path) < 100:
        return False
    with open(path, "rb") as fh:
        fh.seek(-1, os.SEEK_END)
        return fh.read(1) in (b"\n", b"\r")


SLK_NAME = re.compile(r'C;K"[A-Za-z0-9_]+ - [A-Z]+"')


def has_names(path):
    """`.slk` 里至少有一条 `C;K"NAME - TYPE"`：只有文件头不算写完。"""
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        return False
    raw = open(path, encoding="latin-1", errors="replace").read()
    return bool(SLK_NAME.search(raw))


def from_this_run(path, t0, min_size=1):
    """文件存在、非空、且 mtime 不早于本次启动（防读到上一次的残留）。"""
    if not os.path.exists(path):
        return False, "missing"
    if os.path.getsize(path) < min_size:
        return False, "empty"
    if os.path.getmtime(path) < t0 - 2:
        return False, "stale (mtime 早于本次启动)"
    return True, "ok"


def slk_candidates(wd, name):
    """`.slk` 文件名候选：OptiStruct 2020 实跑写的是 `<job>.0.slk`（迭代号），
    旧调用方/老版本可能给 `<job>.slk`。2026-12-26 实测：只认 `<job>.slk` 会让
    `--stop-at-sens` 永不触发，迭代 0 的 .sens 已落地却继续跑迭代 1。"""
    return [os.path.join(wd, name + ".0.slk"), os.path.join(wd, name + ".slk")]


def find_slk(wd, name, min_size=1, t0=None):
    """找到可用的 .slk。给 t0 时要求属于本次运行且含响应名；不给时按存在/非空返回。"""
    for p in slk_candidates(wd, name):
        if not (os.path.exists(p) and os.path.getsize(p) >= min_size):
            continue
        if t0 is not None and not (from_this_run(p, t0, min_size)[0] and has_names(p)):
            continue
        return p
    return None


def ready_slk(wd, name, t0):
    """Prefer a current, populated iteration-0 file, then a usable legacy file."""
    for path in slk_candidates(wd, name):
        if from_this_run(path, t0)[0] and has_names(path):
            return path
    return None


def cleanup_stale(wd, name):
    """删掉上一轮的 .out/.0.sens/.0.slk/.slk（返回删掉的文件名）。"""
    removed = []
    for ext in (".out", ".0.sens", ".0.slk", ".slk"):
        p = os.path.join(wd, name + ext)
        if os.path.exists(p):
            os.remove(p)
            removed.append(os.path.basename(p))
    return removed


def wait_stable(paths, timeout=30.0):
    """等文件大小连续两次采样不变（taskkill 之后被截断的文件还没写完）。"""
    t_end = time.time() + timeout
    last = None
    while time.time() < t_end:
        sizes = [(os.path.getsize(p) if os.path.exists(p) else -1) for p in paths]
        if sizes == last:
            return True
        last = sizes
        time.sleep(3)
    return False


def tail_text(out_path):
    if not os.path.exists(out_path):
        return ""
    size = os.path.getsize(out_path)
    with open(out_path, "rb") as fh:
        if size > _TAIL:
            fh.seek(-_TAIL, os.SEEK_END)
        return fh.read().decode("utf-8", "replace")


def tail_marker(out_path, keys):
    txt = tail_text(out_path)
    hit = [k for k in keys if k in txt]
    return hit[-1] if hit else None


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("deck")
    ap.add_argument("--threads", type=int, default=None)
    ap.add_argument("--solver-bat", default=None)
    ap.add_argument("--config", default=None, help="从 config.json 读 solver_bat / threads 默认值")
    ap.add_argument("--stop-at-sens", action="store_true")
    ap.add_argument("--timeout-min", type=float, default=180.0)
    a = ap.parse_args(argv)

    cfg = {}
    if a.config:
        cfg = json.load(open(a.config, encoding="utf-8"))
    a.threads = a.threads or cfg.get("threads", 14)
    a.solver_bat = (os.environ.get("OPTISTRUCT_BAT") or a.solver_bat
                    or cfg.get("solver_bat") or find_solver())
    if not a.solver_bat:
        print("找不到 optistruct.bat。给 --solver-bat、config 的 solver_bat，或设 OPTISTRUCT_BAT")
        print("（自动发现只扫「盘符 × Altair/<年限>/hwsolvers/scripts」这类标准安装路径）")
        return 2
    if not os.path.exists(a.solver_bat):
        print("optistruct.bat 不存在: %s" % a.solver_bat)
        return 2

    deck = os.path.abspath(a.deck)
    wd = os.path.dirname(deck)
    name = os.path.splitext(os.path.basename(deck))[0]
    out = os.path.join(wd, name + ".out")
    sens = os.path.join(wd, name + ".0.sens")

    # 清理两种 SLK 命名的历史结果，确保响应名称来自本次求解。
    cleanup_stale(wd, name)

    cmd = ["cmd", "/c", a.solver_bat, os.path.basename(deck), "-nt", str(a.threads)]
    t0 = time.time()
    print("run:", " ".join(cmd), " in", wd, flush=True)
    p = subprocess.Popen(cmd, cwd=wd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    last = None
    stopped_early = False
    timed_out = False
    slk_path = None
    while True:
        time.sleep(10)
        el = (time.time() - t0) / 60.0
        mk = tail_marker(out, ["BEGINNING ANALYSIS SOLUTION", "ITERATION   0",
                               "ITERATION   1", "ANALYSIS COMPLETED", "PROGRAM STOPPED"])
        if mk != last:
            print("  [%5.1f min] %s" % (el, mk), flush=True)
            last = mk
        if a.stop_at_sens and sens_ready(sens) and from_this_run(sens, t0)[0]:
            slk_now = ready_slk(wd, name, t0)
            if slk_now:
                slk_path = slk_now
                print("  [%5.1f min] %s 已写出 → 终止求解" % (el, os.path.basename(sens)), flush=True)
                result = subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)],
                                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                if result.returncode != 0 and p.poll() is None:
                    print("求解进程未能终止；不能把当前文件认作完成产物")
                    return 1
                stopped_early = True
                break
        if p.poll() is not None:
            break
        if el > a.timeout_min:
            print("  timeout %.0f min → 终止" % a.timeout_min, flush=True)
            result = subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if result.returncode != 0 and p.poll() is None:
                print("求解超时且未能终止")
                return 1
            stopped_early = True
            timed_out = True
            break

    el = (time.time() - t0) / 60.0
    slk_path = (slk_path or ready_slk(wd, name, t0) or find_slk(wd, name, t0=t0)
                or slk_candidates(wd, name)[0])
    stable = not stopped_early or wait_stable([out, sens, slk_path])

    out_ok, out_why = from_this_run(out, t0, 1)
    sens_ok, sens_why = from_this_run(sens, t0, 1)
    slk_ok, slk_why = from_this_run(slk_path, t0, 1)
    checks = {"out": (out_ok, out_why), "sens": (sens_ok, sens_why), "slk": (slk_ok, slk_why)}
    if checks["slk"][0] and not has_names(slk_path):
        checks["slk"] = (False, "没有响应名（只写了文件头）")
    if not stable:
        checks["stable"] = (False, "产物未稳定")
    if timed_out:
        checks["timeout"] = (False, "求解超时")
    bad = {k: v for k, v in checks.items() if not v[0]}

    stop_note = "(求解超时)" if timed_out else ("(提前终止，已拿到 .0.sens)" if stopped_early else "")
    print("\n完成：%s  用时 %.1f min  %s  deck=%s"
          % ("是" if not bad else "否", el,
             stop_note,
             os.path.basename(deck)))
    if bad:
        for k, (ok, why) in checks.items():
            print("  %-4s %-8s %s" % (k, "OK" if ok else "BAD", why))
        print("  三种产物必须都是**本次**写的：.out 给基准刚度、.slk 给响应名、"
              "`.0.sens` 给灵敏度。缺一个就不要跑 parse_sens。")
        if stopped_early:
            print("  （提前终止时被杀进程可能截断 .out/.slk；去掉 --stop-at-sens 重跑一次最稳）")
        print("最后标记: %s" % tail_marker(out, ["ERROR", "PROGRAM STOPPED"]))
        errs = [ln.strip() for ln in tail_text(out).splitlines() if "ERROR" in ln]
        for ln in errs[:5]:
            print("  " + ln)
        return 1
    print("  产物均来自本次运行：.out / .slk / .0.sens")
    return 0


if __name__ == "__main__":
    sys.exit(main())
