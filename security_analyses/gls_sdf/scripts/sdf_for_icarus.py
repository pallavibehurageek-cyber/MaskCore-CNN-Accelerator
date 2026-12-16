#!/usr/bin/env python3
"""
sdf_for_icarus.py -- make an OpenSTA SDF usable by Icarus Verilog 12.

Icarus 12 silently skips two things that OpenSTA writes:
  1. COND (conditional) IOPATH entries   -> those cells keep the dummy
                                            0.1 ns delay from stdcells.v
  2. INTERCONNECT (wire) delays           -> wire delays are lost
This script rewrites the SDF so nothing is lost:
  1. Every COND IOPATH becomes a plain IOPATH. If one input->output arc
     has several conditions, the largest delay is kept.
  2. Every wire delay (driver pin -> load pin) is added to the IOPATH
     delays of the LOAD cell that start at that load pin.
     (A wire into a flip-flop clock pin is added to its CK->Q delay.
      A wire into a flip-flop D pin has no IOPATH to go into; it only
      affects setup/hold checks, so it is dropped.)
  3. Icarus cannot resolve an SDF instance whose NAME contains a '.'
     (it reads the dot as a hierarchy step: "Cannot find g_row[0] in scope").
     OpenROAD writes flat netlists with names like
     u_array/g_row[0].g_col[0].pe_inst/_12_ , so with --netlist every
     standard-cell instance is renamed to a plain identifier
     (u_array_g_row_0__g_col_0__pe_inst__12_) in BOTH the SDF and a copy of
     the netlist used for simulation. Only cell INSTANCE names change: net
     names (what the VCD records) stay exactly as they are.
Run OpenSTA with:  write_sdf -include_typ ...   (Icarus needs the typ value)

Usage: python3 sdf_for_icarus.py in.sdf out.sdf [--netlist in.v out_sim.v]
"""
import re
import sys
from collections import defaultdict

IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_$]*$")


class Renamer:
    """raw instance name -> plain Verilog identifier (deterministic, unique)"""

    def __init__(self):
        self.map, self.used = {}, set()

    def __call__(self, raw):
        if raw in self.map:
            return self.map[raw]
        if IDENT.match(raw):
            new = raw
        else:
            new = re.sub(r"[^A-Za-z0-9_]", "_", raw)
            if not re.match(r"[A-Za-z_]", new):
                new = "i_" + new
        base, k = new, 1
        while new in self.used and self.map.get(raw) != new:
            new = "%s_dup%d" % (base, k)
            k += 1
        self.map[raw] = new
        self.used.add(new)
        return new


def split_sdf_path(p):
    """SDF hierarchical path with OpenSTA escapes (backslash before special chars) -> raw components"""
    comps, cur, i = [], "", 0
    while i < len(p):
        ch = p[i]
        if ch == "\\" and i + 1 < len(p):
            cur += p[i + 1]
            i += 2
            continue
        if ch == "/":
            comps.append(cur)
            cur = ""
        else:
            cur += ch
        i += 1
    comps.append(cur)
    return comps


def rename_netlist(src, dst, ren):
    """rename standard-cell instances (type not defined in the netlist)"""
    text = open(src).read()
    mods = set(m.lstrip("\\") for m in re.findall(r"^\s*module\s+(\\\S+|\w+)", text, re.M))
    inst = re.compile(r"^(\s*)([A-Za-z_][\w$]*)\s+(\\\S+|[A-Za-z_][\w$]*)(\s*\()", re.M)
    n = [0]

    def sub(m):
        ctype, iname = m.group(2), m.group(3)
        if ctype in mods or ctype in ("module", "input", "output", "inout", "wire", "reg", "assign"):
            return m.group(0)
        raw = iname[1:] if iname.startswith("\\") else iname
        new = ren(raw)
        if new != raw:
            n[0] += 1
        return "%s%s %s%s" % (m.group(1), ctype, new, m.group(4))

    open(dst, "w").write(inst.sub(sub, text))
    return n[0]

NUM = r"-?[0-9.eE+-]*"
TRIPLE = re.compile(r"\((" + NUM + r"):(" + NUM + r"):(" + NUM + r")\)")


def triples(text):
    """All (min,typ,max) triples in a string, as floats (missing -> 0)."""
    out = []
    for m in TRIPLE.finditer(text):
        out.append(tuple(float(x) if x else 0.0 for x in m.groups()))
    return out


def tokens(s):
    """Split SDF text into '(' ')' and atoms."""
    return re.findall(r"\(|\)|\"[^\"]*\"|[^\s()]+", s)


def parse(tok, i=0):
    """Tokens -> nested lists."""
    out = []
    while i < len(tok):
        t = tok[i]
        if t == "(":
            sub, i = parse(tok, i + 1)
            out.append(sub)
        elif t == ")":
            return out, i + 1
        else:
            out.append(t)
            i += 1
    return out, i


def head(x):
    return x[0] if isinstance(x, list) and x and isinstance(x[0], str) else None


def fmt_triple(t):
    return "(%.4f:%.4f:%.4f)" % t


def main(src, dst, net_in=None, net_out=None):
    ren = Renamer()
    if net_in:
        nren = rename_netlist(net_in, net_out, ren)
        print("[sdf_for_icarus] netlist for simulation: %s (%d cell instances renamed)" % (net_out, nren))
    text = open(src).read()
    tree, _ = parse(tokens(text))
    df = tree[0]                                   # (DELAYFILE ...)
    header = [x for x in df[1:] if head(x) != "CELL"]
    cells = [x for x in df[1:] if head(x) == "CELL"]

    # 1) collect wire delays:  load "inst/pin" -> (rise, fall) triples
    wire = {}
    for c in cells:
        for d in [x for x in c if head(x) == "DELAY"]:
            for a in [x for x in d if head(x) == "ABSOLUTE"]:
                for e in a[1:]:
                    if head(e) == "INTERCONNECT":
                        load = e[2]
                        vals = [v for v in e[3:] if isinstance(v, list)]
                        tr = []
                        for v in vals:
                            s = "(" + " ".join(v) + ")"
                            tr += triples(s)
                        if tr:
                            rise = tr[0]
                            fall = tr[1] if len(tr) > 1 else tr[0]
                            old = wire.get(load)
                            if old:   # keep the larger if a pin appears twice
                                rise = tuple(max(p, q) for p, q in zip(rise, old[0]))
                                fall = tuple(max(p, q) for p, q in zip(fall, old[1]))
                            wire[load] = (rise, fall)

    # 2) per instance: merge COND arcs, add wire delay of the input pin
    out_cells = []
    used_loads = set()
    for c in cells:
        ctype = [x for x in c if head(x) == "CELLTYPE"][0]
        inst = [x for x in c if head(x) == "INSTANCE"][0]
        iname = inst[1] if len(inst) > 1 else ""
        if not iname:                     # top-level cell: only held INTERCONNECTs
            continue
        if net_in:                        # plain name for the leaf instance
            comps = split_sdf_path(iname)
            comps[-1] = ren(comps[-1])
            inst_out = "/".join(comps)
        else:
            inst_out = iname
        arcs = defaultdict(lambda: None)  # (in,out) -> [rise, fall]
        order = []
        for d in [x for x in c if head(x) == "DELAY"]:
            for a in [x for x in d if head(x) == "ABSOLUTE"]:
                for e in a[1:]:
                    io = None
                    if head(e) == "IOPATH":
                        io = e
                    elif head(e) == "COND":
                        io = [x for x in e if head(x) == "IOPATH"]
                        io = io[0] if io else None
                    if io is None:
                        continue
                    pin_in, pin_out = io[1], io[2]
                    if isinstance(pin_in, list):          # (posedge CK) etc.
                        pin_in = " ".join(pin_in)
                    tr = []
                    for v in io[3:]:
                        if isinstance(v, list):
                            tr += triples("(" + " ".join(v) + ")")
                    if not tr:
                        continue
                    rise = tr[0]
                    fall = tr[1] if len(tr) > 1 else tr[0]
                    key = (pin_in, pin_out)
                    if arcs[key] is None:
                        arcs[key] = [rise, fall]
                        order.append(key)
                    else:
                        arcs[key][0] = tuple(max(p, q) for p, q in zip(arcs[key][0], rise))
                        arcs[key][1] = tuple(max(p, q) for p, q in zip(arcs[key][1], fall))
        lines = []
        for key in order:
            pin_in, pin_out = key
            rise, fall = arcs[key]
            bare = pin_in.split()[-1]                    # "posedge CK" -> "CK"
            w = wire.get(iname + "/" + bare)
            if w:
                used_loads.add(iname + "/" + bare)
                rise = tuple(p + q for p, q in zip(rise, w[0]))
                fall = tuple(p + q for p, q in zip(fall, w[1]))
            pin_txt = "(" + pin_in + ")" if " " in pin_in else pin_in
            lines.append("    (IOPATH %s %s %s %s)" % (pin_txt, pin_out, fmt_triple(rise), fmt_triple(fall)))
        if lines:
            out_cells.append(" (CELL\n  (CELLTYPE %s)\n  (INSTANCE %s)\n  (DELAY\n   (ABSOLUTE\n%s\n   )\n  )\n )"
                             % (ctype[1], inst_out, "\n".join(lines)))

    def flat(x):
        return "(" + " ".join(flat(y) if isinstance(y, list) else y for y in x) + ")"

    with open(dst, "w") as f:
        f.write("(DELAYFILE\n")
        for h in header:
            f.write(" " + flat(h) + "\n")
        f.write("\n".join(out_cells) + "\n)\n")
    dropped = len(wire) - len(used_loads)
    print("[sdf_for_icarus] cells: %d   wire delays folded: %d   dropped (flop D / ports): %d"
          % (len(out_cells), len(used_loads), dropped))


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) == 5 and a[2] == "--netlist":
        main(a[0], a[1], a[3], a[4])
    elif len(a) == 2:
        main(a[0], a[1])
    else:
        sys.exit(__doc__)
