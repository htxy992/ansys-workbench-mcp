"""Fake MAPDL batch executable: copies the input to the -o output file."""

import sys

args = sys.argv[1:]
inp = args[args.index("-i") + 1]
out = args[args.index("-o") + 1]
with open(inp) as f, open(out, "w") as o:
    o.write("FAKE MAPDL\n")
    for line in f:
        o.write(" " + line)
        if "bogus" in line.lower():
            o.write(" *** ERROR ***  Unknown command bogus\n\n")
    o.write(" *** WARNING ***  fake warning\n")
