"""Check every number in a manuscript against the data and against the text.

A claims registry declares each number once, with two things attached: how to
recompute it from the result files, and how it is written in the prose. This
script runs both halves.

    recompute   evaluate the expression, compare with the value the manuscript
                states, within the declared tolerance          -> PASS / FAIL
    scan        look for the declared wording in the manuscript, and for any
                superseded wording left behind by an edit      -> DRIFT / MISSING

Paths inside the registry are relative to the registry file, so the working
directory does not matter.

Usage:
    python claimcheck.py claims.yml
    python claimcheck.py claims.yml --tsv     machine-readable, for diffing

Exit code 0 if every check passes and no drift is found, 1 otherwise.
"""
import argparse
import contextlib
import glob
import importlib.util
import os
import re
import sys

import yaml

SUB = re.compile(r"\{(\w+)\}")


# --------------------------------------------------------------------------
# registry loading and expansion
# --------------------------------------------------------------------------
def subst(value, mapping):
    """Replace {name} in strings, recursing into lists.

    Only bare identifiers are substituted, so Python expressions that contain
    braces of their own are left alone.
    """
    if isinstance(value, list):
        return [subst(v, mapping) for v in value]
    if not isinstance(value, str):
        return value
    return SUB.sub(lambda m: str(mapping.get(m.group(1), m.group(0))), value)


def expand(entry):
    """Turn one registry entry into a list of flat checks.

    A parameterised entry carries `columns` / `rows` / `each`; every other
    entry is already flat.
    """
    if "rows" not in entry:
        out = dict(entry)
        if "params" in entry:
            out = {k: subst(v, entry["params"]) for k, v in out.items()}
        return [out]

    flat = []
    for row in entry["rows"]:
        mapping = dict(zip(entry["columns"], row))
        for i, item in enumerate(entry["each"]):
            c = {k: subst(v, mapping) for k, v in item.items()}
            c.setdefault("section", entry.get("section"))
            c.setdefault("scope", entry.get("scope"))
            c["id"] = "%s[%s.%d]" % (entry["id"], row[0], i)
            flat.append(c)
    return flat


def load_registry(path):
    reg = yaml.safe_load(open(path, encoding="utf-8"))
    checks = []
    for entry in reg.get("claims", []):
        checks.extend(expand(entry))
    return reg, checks


def load_namespace(spec, base):
    """Import `providers.py::namespace` and call it, with base as cwd.

    The providers module reads the project's own result files by relative
    path, exactly as the original per-paper scripts did.
    """
    rel, _, func = spec.partition("::")
    modpath = os.path.join(base, rel)
    s = importlib.util.spec_from_file_location("providers", modpath)
    mod = importlib.util.module_from_spec(s)
    s.loader.exec_module(mod)
    with cwd(base):
        return getattr(mod, func or "namespace")()


@contextlib.contextmanager
def cwd(path):
    old = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)


# --------------------------------------------------------------------------
# the recompute half
# --------------------------------------------------------------------------
def compare(expect, computed, tol):
    """Same semantics as the original check(): numeric within tol, else string.

    tol is absolute and in the units of the value, so an integer count is
    declared with tol 0 and compared exactly.
    """
    if isinstance(expect, bool):
        return bool(computed) == expect
    if isinstance(expect, list):
        try:
            return len(expect) == len(computed) and all(
                abs(float(c) - float(e)) <= tol for e, c in zip(expect, computed))
        except (TypeError, ValueError):
            return False
    try:
        return abs(float(computed) - float(expect)) <= tol
    except (TypeError, ValueError):
        return str(computed).strip() == str(expect).strip()


def recompute(checks, ns, base, default_tol):
    results = []
    for c in checks:
        if "recompute" not in c:
            continue                       # wording-only entries carry no value
        assertion = c.get("kind") == "assertion"
        expect = True if assertion else c.get("expect")
        tol = 0 if assertion else c.get("tol", default_tol)
        try:
            with cwd(base):
                got = eval(c["recompute"], {"__builtins__": __builtins__}, ns)
            err = None
        except Exception as exc:                       # a broken expression is
            got, err = None, "%s: %s" % (type(exc).__name__, exc)
        ok = False if err else compare(expect, got, tol)
        results.append(dict(c, expect=expect, computed=got, ok=ok, error=err))
    return results


# --------------------------------------------------------------------------
# the scan half
# --------------------------------------------------------------------------
def load_manuscript(reg, base):
    cfg = reg.get("manuscript", {})
    lines = []
    for pattern in cfg.get("files", []):
        for fp in sorted(glob.glob(os.path.join(base, pattern))):
            txt = open(fp, encoding="utf-8").read()
            for rx in cfg.get("strip", []):
                txt = re.sub(rx, "", txt, flags=re.S)
            for i, ln in enumerate(txt.split("\n"), 1):
                lines.append((os.path.basename(fp), i, ln))
    return lines


def scan(lines, needle):
    return [(f, i, ln.strip()) for f, i, ln in lines if needle in ln]


def scan_all(checks, reg, lines):
    """Drift hits are failures. A declared wording that cannot be found is a
    warning: the number may legitimately live only in a table or a figure.

    With no manuscript configured there is nothing to find, and reporting every
    claim as missing would be noise rather than a warning."""
    if not lines:
        return [], []
    drift, missing = [], []
    for c in checks:
        for old in c.get("superseded", []) or []:
            for hit in scan(lines, old):
                drift.append((c, old, hit))
        variants = c.get("text")
        if variants:
            variants = variants if isinstance(variants, list) else [variants]
            if not any(scan(lines, v) for v in variants):
                missing.append((c, variants))
    for name, sc in (reg.get("scopes") or {}).items():
        if sc.get("text") and not scan(lines, sc["text"]):
            missing.append(({"id": "scope:" + name, "what": sc.get("what", "")},
                            [sc["text"]]))
    return drift, missing


# --------------------------------------------------------------------------
# report
# --------------------------------------------------------------------------
def fmt(v):
    # bool before float: an assertion should read True, not 1.00. numpy's bool_
    # is not a Python bool, hence the name check rather than isinstance.
    if type(v).__name__ in ("bool", "bool_"):
        return str(bool(v))
    try:
        return "%.2f" % float(v)
    except (TypeError, ValueError):
        return str(v)


def report(results, drift, missing, tsv=False, scanned=True):
    if tsv:
        for r in results:
            print("\t".join([str(r.get("id", "")), "PASS" if r["ok"] else "FAIL",
                             str(r["expect"]), fmt(r["computed"])]))
        return 1 if (any(not r["ok"] for r in results) or drift) else 0

    width = min(48, max([len(str(r.get("what", ""))) for r in results] or [10]) + 2)
    last = None
    for r in results:
        if r.get("section") != last:
            last = r.get("section")
            print("\n=== %s ===" % last)
        flag = "PASS" if r["ok"] else "FAIL"
        line = "  [%s] %-*s manuscript %8s  recomputed %8s %s" % (
            flag, width, r.get("what", ""), r["expect"], fmt(r["computed"]),
            r.get("unit", ""))
        print(line.rstrip())
        if r["error"]:
            print("         %s" % r["error"])

    n_fail = sum(not r["ok"] for r in results)
    print("\n%d of %d recomputed checks passed." % (len(results) - n_fail,
                                                    len(results)))

    print("\n" + "=" * 76)
    print("DRIFT SCAN — every hit below is a stale value still in the text")
    print("=" * 76)
    if not scanned:
        print("  skipped: no manuscript files configured, so only the "
              "recompute half ran.")
        return 1 if n_fail else 0
    if drift:
        for c, old, (f, i, ln) in drift:
            print("\n  !! %-24s superseded by %s   [%s]" % (
                repr(old), c.get("text"), c.get("what", "")))
            print("     %s:%d  %s" % (f, i, ln[:92]))
    else:
        print("  none found.")

    if missing:
        print("\n  declared wording not found in the manuscript "
              "(may be table- or figure-only):")
        for c, variants in missing:
            print("    %-28s %s" % (c.get("id", ""), " / ".join(map(str, variants))))

    return 1 if (n_fail or drift) else 0


def main():
    # The values being checked routinely contain U+2212 and en dashes, and the
    # Windows console is cp936 by default, which cannot encode either. Without
    # this the tool dies while printing its own report.
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError):
            stream.reconfigure(encoding="utf-8", errors="replace")

    ap = argparse.ArgumentParser()
    ap.add_argument("registry")
    ap.add_argument("--tsv", action="store_true")
    a = ap.parse_args()

    base = os.path.dirname(os.path.abspath(a.registry)) or "."
    reg, checks = load_registry(a.registry)
    ns = load_namespace(reg["data"]["namespace"], base)
    results = recompute(checks, ns, base, reg.get("defaults", {}).get("tol", 0.05))
    lines = load_manuscript(reg, base)
    drift, missing = scan_all(checks, reg, lines)
    return report(results, drift, missing, a.tsv, scanned=bool(lines))


if __name__ == "__main__":
    sys.exit(main())
