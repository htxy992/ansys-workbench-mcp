"""Fake RunWB2: replays a journal in the fake Workbench namespace."""

import codecs
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import fake_api  # noqa: E402


def main(argv):
    journal = argv[argv.index("-R") + 1]
    ns = fake_api.make_workbench_namespace()
    f = codecs.open(journal, "r", "utf-8")
    try:
        src = f.read()
    finally:
        f.close()
    code = compile(src, journal, "exec")
    run(code, ns)


def run(code, ns):
    exec(code, ns)


if __name__ == "__main__":
    main(sys.argv[1:])
