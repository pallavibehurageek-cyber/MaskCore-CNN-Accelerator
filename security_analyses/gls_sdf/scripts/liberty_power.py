#!/usr/bin/env python3
"""
liberty_power.py -- internal (short-circuit + internal-node) energy of standard
cells, from the internal_power tables of a Liberty (.lib) file.

Used by gls_power.py. Three kinds of entries are read:

  output-pin tables  energy inside the cell when its OUTPUT rises / falls,
                     one 2-D table per input pin that can cause it
                     (input transition time x output load capacitance)
  input-pin tables   "hidden" energy when an INPUT rises / falls, also when
                     the output does not change (1-D: input transition time)
  clock-pin tables   flip-flop energy at every clock edge; it depends on the
                     flip-flop's state (D, Q) through the table's "when"

Units follow the library: transition in its time unit (ns), capacitance in
its capacitance unit (fF), energy = capacitance unit x voltage unit^2 (fJ).
"""
import re
from bisect import bisect_right


# ------------------------------------------------------------------ parser
def _tokens(text):
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = text.replace("\\\n", " ")
    return re.findall(r'"[^"]*"|[{}();:,]|[^\s{}();:,"]+', text)


def _parse(tok, i=0):
    """-> list of nodes: ('attr', key, [values]) or ('group', name, [args], children)"""
    out = []
    n = len(tok)
    while i < n:
        t = tok[i]
        if t == "}":
            return out, i + 1
        if i + 1 < n and tok[i + 1] == ":":                 # simple attribute
            j = i + 2
            vals = []
            while j < n and tok[j] not in (";", "}"):
                vals.append(tok[j]); j += 1
            out.append(("attr", t, vals))
            i = j + 1 if j < n and tok[j] == ";" else j
            continue
        if i + 1 < n and tok[i + 1] == "(":                 # group or complex attribute
            j = i + 2
            args = []
            while j < n and tok[j] != ")":
                if tok[j] != ",":
                    args.append(tok[j])
                j += 1
            j += 1
            if j < n and tok[j] == "{":
                children, j = _parse(tok, j + 1)
                out.append(("group", t, args, children))
            else:
                out.append(("attr", t, args))
                if j < n and tok[j] == ";":
                    j += 1
            i = j
            continue
        i += 1
    return out, i


def _unq(s):
    return s.strip('"')


def _nums(args):
    v = []
    for a in args:
        v += [float(x) for x in _unq(a).replace(" ", "").split(",") if x != ""]
    return v


def _attr(children, key):
    for c in children:
        if c[0] == "attr" and c[1] == key:
            return c[2]
    return None


class Table:
    def __init__(self, i1, i2, values):
        self.i1, self.i2, self.v = i1, i2, values      # v: list of rows (len(i1) x len(i2))

    def __call__(self, x, y=0.0):
        if not self.i1:                                # scalar
            return self.v[0][0]
        r0, r1, fr = _bracket(self.i1, x)
        if not self.i2:
            row = [vv[0] for vv in self.v] if len(self.v) == len(self.i1) else self.v[0]
            return row[r0] + (row[r1] - row[r0]) * fr
        c0, c1, fc = _bracket(self.i2, y)
        a = self.v[r0][c0] + (self.v[r0][c1] - self.v[r0][c0]) * fc
        b = self.v[r1][c0] + (self.v[r1][c1] - self.v[r1][c0]) * fc
        return a + (b - a) * fr


def _bracket(idx, x):
    """indices and fraction for linear interpolation (linear extrapolation outside)"""
    if len(idx) == 1:
        return 0, 0, 0.0
    k = bisect_right(idx, x) - 1
    k = max(0, min(k, len(idx) - 2))
    return k, k + 1, (x - idx[k]) / (idx[k + 1] - idx[k])


def _table(node, templates):
    _, _, args, ch = node
    tmpl = templates.get(_unq(args[0]) if args else "", {})
    i1 = _attr(ch, "index_1"); i2 = _attr(ch, "index_2"); vals = _attr(ch, "values")
    i1 = _nums(i1) if i1 else tmpl.get("i1", [])
    i2 = _nums(i2) if i2 else tmpl.get("i2", [])
    rows = [_nums([a]) for a in (vals or [])]
    if not i1:                                         # scalar table
        return Table([], [], [[rows[0][0] if rows else 0.0]])
    if not i2 and len(rows) == 1 and len(rows[0]) == len(i1):
        rows = [[v] for v in rows[0]]
    return Table(i1, i2, rows)


def _eval_when(expr, env):
    """Liberty boolean (!, &, |, *, +, ^, parentheses) with unknown names = True"""
    s = _unq(expr)
    py = []
    for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]*|[!&|*+^()]", s):
        if t in ("!",):
            py.append(" not ")
        elif t in ("&", "*"):
            py.append(" and ")
        elif t in ("|", "+"):
            py.append(" or ")
        elif t == "^":
            py.append(" != ")
        elif t in "()":
            py.append(t)
        else:
            py.append(str(bool(env.get(t, True))))
    try:
        return bool(eval("".join(py), {"__builtins__": {}}, {}))
    except Exception:
        return True


# ------------------------------------------------------------------ library
class LibPower:
    def __init__(self, path):
        nodes, _ = _parse(_tokens(open(path).read()))
        lib = next(n for n in nodes if n[0] == "group" and n[1] == "library")
        templates = {}
        for c in lib[3]:
            if c[0] == "group" and c[1] in ("power_lut_template", "lu_table_template"):
                i1 = _attr(c[3], "index_1"); i2 = _attr(c[3], "index_2")
                templates[_unq(c[2][0])] = {"i1": _nums(i1) if i1 else [], "i2": _nums(i2) if i2 else []}
        self.out = {}      # cell -> pin -> {"rise": [(related, Table)], "fall": [...]}
        self.hid = {}      # cell -> pin -> {"rise": [(when, Table)], "fall": [...]}
        self.dir = {}      # cell -> pin -> direction
        for c in lib[3]:
            if not (c[0] == "group" and c[1] == "cell"):
                continue
            cell = _unq(c[2][0])
            self.out[cell], self.hid[cell], self.dir[cell] = {}, {}, {}
            for p in c[3]:
                if not (p[0] == "group" and p[1] == "pin"):
                    continue
                pin = _unq(p[2][0])
                d = _attr(p[3], "direction")
                d = d[0] if d else ""
                self.dir[cell][pin] = d
                for g in p[3]:
                    if not (g[0] == "group" and g[1] == "internal_power"):
                        continue
                    rel = _attr(g[3], "related_pin")
                    when = _attr(g[3], "when")
                    rel = _unq(rel[0]) if rel else None
                    when = when[0] if when else None
                    for tg in g[3]:
                        if tg[0] == "group" and tg[1] in ("rise_power", "fall_power"):
                            k = "rise" if tg[1] == "rise_power" else "fall"
                            t = _table(tg, templates)
                            if d == "output" and rel and rel != pin:
                                self.out[cell].setdefault(pin, {"rise": [], "fall": []})[k].append((rel, t))
                            else:                       # input pin: hidden / clock power
                                self.hid[cell].setdefault(pin, {"rise": [], "fall": []})[k].append((when, t))

    def output_energy(self, cell, pin, edge, slew_of_related, load):
        """mean internal energy for an output edge, over the input pins that can
        cause it; slew_of_related(pin) -> input transition of that input pin"""
        arcs = self.out.get(cell, {}).get(pin, {}).get(edge, [])
        if not arcs:
            return 0.0
        vals = [t(slew_of_related(rel), load) for rel, t in arcs]
        return sum(vals) / len(vals)

    def input_energy(self, cell, pin, edge, slew):
        """mean hidden energy for an input edge, over all states ("when")"""
        tabs = self.hid.get(cell, {}).get(pin, {}).get(edge, [])
        if not tabs:
            return 0.0
        vals = [t(slew) for _, t in tabs]
        return sum(vals) / len(vals)

    def clock_energy(self, cell, ck_pin, edge, slew, d, q):
        """flip-flop clock-pin energy for one edge at state D=d, Q=q"""
        tabs = self.hid.get(cell, {}).get(ck_pin, {}).get(edge, [])
        if not tabs:
            return 0.0
        env = {"D": d, "Q": q, "QN": 1 - q, "RN": 1, "SN": 1, "SE": 0, "SI": 0}
        sel = [t(slew) for w, t in tabs if w is None or _eval_when(w, env)]
        if not sel:
            sel = [t(slew) for _, t in tabs]
        return sum(sel) / len(sel)


if __name__ == "__main__":
    import sys
    L = LibPower(sys.argv[1])
    for cell in ("INV_X1", "AND2_X1", "XOR2_X1", "DFF_X1"):
        print(cell, "out:", {p: {k: len(v) for k, v in d.items()} for p, d in L.out.get(cell, {}).items()},
              "in:", {p: {k: len(v) for k, v in d.items()} for p, d in L.hid.get(cell, {}).items()})
    print("INV_X1 ZN rise @ slew 0.02ns, 2fF:", L.output_energy("INV_X1", "ZN", "rise", lambda p: 0.02, 2.0))
    print("DFF_X1 CK rise @ D=1,Q=0:", L.clock_energy("DFF_X1", "CK", "rise", 0.03, 1, 0),
          " D=0,Q=0:", L.clock_energy("DFF_X1", "CK", "rise", 0.03, 0, 0))
