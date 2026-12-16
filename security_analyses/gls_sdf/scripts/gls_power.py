#!/usr/bin/env python3
"""
gls_power.py -- gate-level VCD (with SDF delays) -> glitch-aware power traces.

This is the gate-level counterpart of ../unprotected/scripts/vcd_power.py.
It writes an .npz with the SAME keys (P_reg, P_comb, P_tot, labels, ...), so
run_tvla.py, run_tvla_second_order.py and run_adla.py read it unchanged.

What is different from the RTL proxy
  * every toggle is weighted by the energy it costs:
      switching energy  1/2 * C * VDD^2  (C = wire + input pins of the net)
      + internal energy of the cell driving the net (short-circuit current and
        internal nodes; library internal_power tables, at the driver's input
        transition times and its load), different for a rising / falling edge
      + hidden energy of every cell input the net feeds (library tables)
    and every flip-flop adds its clock-pin energy at each clock edge, which
    depends on its state (D, Q). Needs --lib; without it: switching only.
  * glitches are included: with SDF delays a net can toggle several times
    in one cycle, and every toggle is counted
  * a cycle runs from one rising clock edge to the next, [posedge, posedge+T):
    with real delays all switching caused by an edge happens AFTER it
  * registers vs combinational is decided by the DRIVING CELL (flip-flop or
    not), not by the VCD "reg" type (in a netlist everything is a wire)

Keys written (trace x cycle unless noted; energies in fJ)
  P_reg     energy on flip-flop outputs
  P_comb    energy on combinational nets (functional + glitch)
  P_tot     P_reg + P_comb                      <- the three proxies the
                                                   analysis scripts use
  P_func    energy of the "needed" toggles only (net ends the cycle with a
            new value: one toggle) + flip-flop clock-edge energy. This is what a
            glitch-free simulation sees.
  P_switch  switching part only (1/2 C VDD^2 of every toggle)
  P_internal  P_tot - P_switch: cell internal + hidden + clock-pin energy
  P_glitch  P_tot - P_func: energy of the extra (glitch) toggles
  T_tot     number of toggles,  T_func  number of needed toggles
  E_fine    (trace x cycle x sub-bin) energy in sub-cycle bins (--bin-ps),
            float32, only with --bin-ps > 0
  P_block   (trace x block x cycle) energy per BLOCK, float32. Blocks = the
            top-level instance driving the net (u_rqs, u_psum_accum, ...);
            inside the array, one block per PE and per shadow PE
            (u_array/g_row[r].g_col[c].pe_inst, u_array/g_shadow[r]...)
  block_names  names of those blocks (same order)
  power_model  text: "gate-level, SDF delays (glitches included)"
  labels, clk_period_ns, capture_cycles, dut, mode, tvla_target, seed,
  n_reg_bits, n_comb_bits (here: number of nets), secret_*/context_* (-1)

Usage
  gls_power.py --vcd traces/x.vcd --meta traces/x.meta.csv --caps build/x/caps.txt \
               --clk-ns 10 --capture 167 --out traces/x.npz \
               [--scope REGEX ...] [--vdd 1.1] [--bin-ps 100]
  --vcd can be a named pipe (FIFO): the simulator writes into it and this
        script reads at the same time, so no VCD is ever stored on disk.
        Capture windows are found from the testbench flag sca_win in the VCD;
        the .meta.csv is read only at the end (labels + cross-check).
  --scope: keep only nets whose DRIVING INSTANCE path matches one of the
           regexes (re.match, path like u_array/g_row[0].g_col[0].pe_inst/_12_).
           No --scope = every net driven by a standard cell.
"""
import argparse
import gzip
import os
import re
import sys
import time

import numpy as np

FLOP_RE = re.compile(r"^(DFF|SDFF)")          # flip-flop cells of the library


def block_of(dinst):
    """block of a net = top-level instance of its driving cell; inside the
    array, the PE / shadow PE instance (so leaks can be traced to one PE)"""
    parts = dinst.split("/")
    if len(parts) == 1:
        return "top"
    if parts[0] == "u_array" and len(parts) > 2 and parts[1].startswith(("g_row", "g_shadow")):
        return "u_array/" + parts[1]
    return parts[0]
CLOCK_CELL_RE = re.compile(r"^CLKBUF")         # clock-tree buffers (OpenROAD CTS)


# ---------------------------------------------------------------- names
def norm(name):
    """Common spelling for OpenSTA and VCD names: no escapes, '/' hierarchy."""
    return name.replace("\\", "").strip()


def read_meta(path):
    hdr, rows = {}, []
    with open(path) as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            if line.startswith("#"):
                k, _, v = line[1:].strip().partition("=")
                hdr[k.strip()] = v.strip()
            elif line.startswith("trace_id"):
                continue
            else:
                f = [x.strip() for x in line.split(",")]
                rows.append((int(f[0]), f[1], float(f[-2]), float(f[-1])))
    if not rows:
        sys.exit("[gls_power] no trace windows in %s" % path)
    return hdr, rows


# ---------------------------------------------------------------- nets
class Groups:
    """Physical nets. One net crossing kept-hierarchy boundaries has one
    name per level; they are joined (union-find) through the block pins."""

    def __init__(self):
        self.parent = {}

    def find(self, x):
        p = self.parent.setdefault(x, x)
        while p != self.parent.get(p, p):
            self.parent[p] = self.parent.get(self.parent[p], self.parent[p])
            p = self.parent[p]
        self.parent[x] = p
        return p

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb


def read_caps(path):
    """-> groups, info, loads, pin_net, out_net
    info[root]   = (cap fF, driver cell, driver instance, driver pin, slew rise, slew fall)
    loads[root]  = [(instance, cell, pin), ...]   standard-cell inputs on the net
    pin_net[(instance, input pin)] / out_net[(instance, output pin)] = root"""
    rows = []
    g = Groups()
    with open(path) as fh:
        for line in fh:
            f = line.split()
            if len(f) < 5:
                continue
            name, cap, drv, dinst, hp = norm(f[0]), float(f[1]), f[2], norm(f[3]), f[4]
            dpin, sr, sf, ld = "-", 0.0, 0.0, "-"
            if len(f) >= 9:
                dpin, ld = f[5], f[8]
                try:
                    sr, sf = float(f[6]), float(f[7])
                except ValueError:
                    pass
            rows.append((name, cap, drv, dinst, dpin, sr, sf, ld))
            g.find(name)
            if hp != "-":
                for p in hp.split(","):
                    g.union(name, norm(p))      # pin "blk/port" == net "blk/port" inside the block
    info, loads, pin_net, out_net = {}, {}, {}, {}
    for name, cap, drv, dinst, dpin, sr, sf, ld in rows:
        r = g.find(name)
        old = info.get(r, (0.0, "-", "-", "-", 0.0, 0.0))
        if drv != "-":
            info[r] = (max(old[0], cap), drv, dinst, dpin, sr, sf)
            out_net[(dinst, dpin)] = r
        else:
            info[r] = (max(old[0], cap),) + old[1:]
        if ld != "-":
            for item in ld.split(","):
                inst, cell, pin = item.split("|")
                inst = norm(inst)
                loads.setdefault(r, []).append((inst, cell, pin))
                pin_net[(inst, pin)] = r
    return g, info, loads, pin_net, out_net


# ---------------------------------------------------------------- VCD
def open_vcd(path):
    if path == "-":
        return sys.stdin
    if path.endswith(".gz"):
        return gzip.open(path, "rt")
    return open(path, "r")


def parse_header(fh):
    """-> ns_per_tick, list of (id, full name, width, msb, lsb)"""
    scope, out = [], []
    ns_per_tick = 1.0
    units = {"s": 1e9, "ms": 1e6, "us": 1e3, "ns": 1.0, "ps": 1e-3, "fs": 1e-6}
    buf = ""
    for line in fh:
        buf += line
        if "$end" not in line:
            continue
        tok = buf.split()
        buf = ""
        if not tok:
            continue
        kw = tok[0]
        if kw == "$timescale":
            m = re.match(r"(\d+)\s*([a-z]+)", " ".join(tok[1:-1]))
            ns_per_tick = int(m.group(1)) * units[m.group(2)]
        elif kw == "$scope":
            scope.append(norm(tok[2]))
        elif kw == "$upscope":
            scope.pop()
        elif kw == "$var":
            width, vid, ref = int(tok[2]), tok[3], norm(tok[4])
            msb = lsb = None
            if len(tok) > 6 and tok[5].startswith("["):
                m = re.match(r"\[(-?\d+)(?::(-?\d+))?\]", tok[5])
                msb = int(m.group(1))
                lsb = int(m.group(2)) if m.group(2) is not None else msb
            out.append((vid, tuple(scope), ref, width, msb, lsb))
        elif kw == "$enddefinitions":
            return ns_per_tick, out
    sys.exit("[gls_power] no $enddefinitions in VCD header")


def bit_names(scope, ref, width, msb, lsb, dut_depth):
    path = "/".join(scope[dut_depth:])
    base = (path + "/" if path else "") + ref
    if width == 1 and msb is None:
        return [base]
    if msb is None:                        # unranged vector: assume [w-1:0]
        msb, lsb = width - 1, 0
    step = -1 if msb >= lsb else 1
    return ["%s[%d]" % (base, i) for i in range(msb, lsb + step, step)]   # MSB first, as in the VCD value


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--vcd", required=True, help="VCD file or named pipe (FIFO)")
    ap.add_argument("--meta", required=True,
                    help="testbench .meta.csv (read at the END: labels + cross-check)")
    ap.add_argument("--caps", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--clk-ns", type=float, required=True, help="clock period (ns)")
    ap.add_argument("--capture", type=int, required=True, help="cycles per capture window")
    ap.add_argument("--scope", nargs="*", default=None,
                    help="regexes on the driving instance path (default: all nets)")
    ap.add_argument("--dut-scope", default="u_top",
                    help="name of the DUT instance in the testbench VCD scopes")
    ap.add_argument("--win-signal", default="sca_win",
                    help="testbench flag that is 1 during each capture window")
    ap.add_argument("--vdd", type=float, default=1.1, help="supply voltage (V)")
    ap.add_argument("--bin-ps", type=float, default=100.0,
                    help="sub-cycle bin width in ps for E_fine (0 = do not store)")
    ap.add_argument("--keep-clock", action="store_true",
                    help="also count the clock net and clock-tree buffers")
    ap.add_argument("--lib", default=None,
                    help="Liberty file: adds the cells' internal, hidden and clock-pin "
                         "energy (without it: switching energy 1/2 C VDD^2 only)")
    ap.add_argument("--progress", default=None,
                    help="file rewritten after every capture window with the number of "
                         "traces done (read by the Makefile's progress monitor)")
    ap.add_argument("--power-model", default="gate-level, SDF delays (glitches included)",
                    help="text stored in the .npz to say what these traces are")
    args = ap.parse_args()
    t0 = time.time()

    T = args.clk_ns
    ncyc = args.capture
    nsub = int(round(T * 1000.0 / args.bin_ps)) if args.bin_ps > 0 else 0

    groups, info, loads, pin_net, out_net = read_caps(args.caps)
    scope_res = [re.compile(s) for s in args.scope] if args.scope else None
    efac = 0.5 * args.vdd * args.vdd            # fJ per fF
    LIB = None
    if args.lib:
        from liberty_power import LibPower
        LIB = LibPower(args.lib)
    DEFAULT_SLEW = 0.02                         # ns, only if the timing tool gave none

    def net_slew(root):
        if root is None or root not in info:
            return DEFAULT_SLEW
        sr, sf = info[root][4], info[root][5]
        v = 0.5 * (sr + sf)
        return v if v > 0 else DEFAULT_SLEW

    def energies(root):
        """(switching, rising-edge total, falling-edge total) energy of one toggle, fJ"""
        cap, drv, dinst, dpin, sr, sf = info[root]
        esw = cap * efac
        if LIB is None:
            return esw, esw, esw
        out = {}
        for edge, sl in (("rise", sr if sr > 0 else DEFAULT_SLEW), ("fall", sf if sf > 0 else DEFAULT_SLEW)):
            e = esw + LIB.output_energy(drv, dpin, edge,
                                        lambda rel: net_slew(pin_net.get((dinst, rel))), cap)
            for inst, cell, pin in loads.get(root, ()):
                e += LIB.input_energy(cell, pin, edge, sl)
            out[edge] = e
        return esw, out["rise"], out["fall"]

    def wanted(root):
        cap, drv, dinst = info.get(root, (0.0, "-", "-"))[:3]
        if drv == "-":                         # primary input (testbench driven)
            return None
        if not args.keep_clock and (CLOCK_CELL_RE.match(drv) or root.split("/")[-1] == "clk"):
            return None
        if scope_res and not any(r.match(dinst) for r in scope_res):
            return None
        return (1 if FLOP_RE.match(drv) else 0,)

    fh = open_vcd(args.vcd)
    ns_per_tick, vars_ = parse_header(fh)

    # map: vcd id -> list of (bit position in the value string, net slot)
    slot_of_root = {}
    slot_sw, slot_er, slot_ef, slot_reg, slot_blk, slot_cnt = [], [], [], [], [], []
    blk_index = {}
    idmap = {}
    unmatched = 0
    win_id = None
    for vid, scope, ref, width, msb, lsb in vars_:
        if args.dut_scope not in scope:
            if ref == args.win_signal and width == 1:
                win_id = vid
            continue
        depth = scope.index(args.dut_scope) + 1
        names = bit_names(scope, ref, width, msb, lsb, depth)
        for pos, nm in enumerate(names):
            if nm not in groups.parent:
                unmatched += 1
                continue
            root = groups.find(nm)
            if root in slot_of_root:           # another spelling of a net already mapped
                continue
            w = wanted(root)
            s = len(slot_sw)
            slot_of_root[root] = s
            if w is None:                      # tracked (its value is needed), not counted
                slot_sw.append(0.0); slot_er.append(0.0); slot_ef.append(0.0)
                slot_reg.append(0); slot_blk.append(0); slot_cnt.append(False)
            else:
                esw, er, ef = energies(root)
                slot_sw.append(esw); slot_er.append(er); slot_ef.append(ef)
                slot_reg.append(w[0]); slot_cnt.append(True)
                b = block_of(info[root][2])
                slot_blk.append(blk_index.setdefault(b, len(blk_index)))
            idmap.setdefault(vid, []).append((pos, s, len(names)))
    nslot = len(slot_sw)
    if not any(slot_cnt):
        sys.exit("[gls_power] no dumped net matched the caps file -- wrong --dut-scope or netlist?")
    if win_id is None:
        sys.exit("[gls_power] window flag '%s' not in the VCD (is it dumped by the bench?)"
                 % args.win_signal)
    slot_cnt = np.asarray(slot_cnt, dtype=bool)
    slot_reg = np.asarray(slot_reg, dtype=bool)
    n_reg = int((slot_reg & slot_cnt).sum())
    n_comb = int((~slot_reg & slot_cnt).sum())
    slot_cnt_l = slot_cnt.tolist(); slot_reg_l = slot_reg.tolist()

    # flip-flop clock-pin energy (state dependent), flip-flops of counted blocks
    nf = 0
    if LIB is not None:
        f_d, f_q, f_inv, f_blk, f_er, f_ef = [], [], [], [], [], []
        flops = {}
        for (inst, pin), root in pin_net.items():
            if pin == "CK":
                flops[inst] = root
        cell_of = {}
        for root, lst in loads.items():
            for inst, cell, pin in lst:
                if pin == "CK":
                    cell_of[inst] = cell
        for inst, ckroot in flops.items():
            cell = cell_of.get(inst, "")
            if not FLOP_RE.match(cell):
                continue
            qroot, inv = out_net.get((inst, "Q")), 0
            if qroot is None:
                qroot, inv = out_net.get((inst, "QN")), 1
            if qroot is None or slot_of_root.get(qroot, -1) < 0 or not slot_cnt_l[slot_of_root[qroot]]:
                continue
            droot = pin_net.get((inst, "D"))
            sl = net_slew(ckroot)
            f_d.append(slot_of_root.get(droot, -1) if droot is not None else -1)
            f_q.append(slot_of_root[qroot]); f_inv.append(inv)
            f_blk.append(blk_index.setdefault(block_of(inst), len(blk_index)))
            f_er.append([LIB.clock_energy(cell, "CK", "rise", sl, st // 2, st % 2) for st in range(4)])
            f_ef.append([LIB.clock_energy(cell, "CK", "fall", sl, st // 2, st % 2) for st in range(4)])
        nf = len(f_q)
        if nf:
            f_d = np.asarray(f_d); f_q = np.asarray(f_q); f_inv = np.asarray(f_inv, dtype=np.int8)
            f_blk = np.asarray(f_blk); f_er = np.asarray(f_er); f_ef = np.asarray(f_ef)
            f_idx = np.arange(nf)
            f_dvalid = f_d >= 0
            f_d = np.where(f_dvalid, f_d, 0)
    block_names = sorted(blk_index, key=blk_index.get)
    nblk = len(block_names)
    print("[gls_power] %d blocks: %s" % (nblk, ", ".join(block_names[:8]) + (" ..." if nblk > 8 else "")))
    print("[gls_power] energy model: %s; %d flip-flops with clock-pin energy"
          % ("switching + cell internal + hidden + clock pin (%s)" % os.path.basename(args.lib)
             if LIB is not None else "switching only (1/2 C VDD^2)", nf))
    print("[gls_power] %d nets counted (%d flip-flop outputs, %d combinational); "
          "%d dumped names not in the caps file (cell-internal / unused)"
          % (n_reg + n_comb, n_reg, n_comb, unmatched))
    sys.stdout.flush()

    # per-trace results, appended as windows open (works on a pipe: the
    # number of traces is only known at the end)
    R_reg, R_comb, R_func, R_tt, R_tf, R_fine, R_blk, R_sw, starts = [], [], [], [], [], [], [], [], []
    cur = ["x"] * nslot                         # current value of every net
    vbit = np.zeros(nslot, dtype=np.int8)       # same, as 0/1 (x/z -> 0), for the flip-flop states
    tick = 1.0 / ns_per_tick
    per = T * tick
    sub = (args.bin_ps * 1e-3) * tick if nsub else 0.0

    st = {"in_win": False, "cyc": -1, "ts": 0.0, "xz": 0, "half": 0}
    cyc_start = {}                              # slot -> value at start of the cycle (touched nets)
    acc = {}

    def open_window(t):
        st["in_win"], st["ts"], st["cyc"] = True, t, 0
        cyc_start.clear()
        acc["reg"] = np.zeros(ncyc); acc["comb"] = np.zeros(ncyc); acc["func"] = np.zeros(ncyc)
        acc["tt"] = np.zeros(ncyc, dtype=np.int32); acc["tf"] = np.zeros(ncyc, dtype=np.int32)
        acc["fine"] = np.zeros((ncyc, nsub), dtype=np.float32) if nsub else None
        acc["blk"] = np.zeros((nblk, ncyc), dtype=np.float32)
        acc["sw"] = np.zeros(ncyc)
        starts.append(t / tick)
        st["half"] = 0
        clock_edge("rise", 0)

    def clock_edge(edge, b):
        """every counted flip-flop's clock-pin energy at one clock edge (sub-bin b)"""
        if not nf:
            return
        q = vbit[f_q] ^ f_inv
        d = np.where(f_dvalid, vbit[f_d], 0)
        e = (f_er if edge == "rise" else f_ef)[f_idx, 2 * d + q]
        c = st["cyc"]
        tot = float(e.sum())
        acc["reg"][c] += tot
        acc["func"][c] += tot                   # not a glitch: happens once per edge
        acc["blk"][:, c] += np.bincount(f_blk, weights=e, minlength=nblk).astype(np.float32)
        if nsub:
            acc["fine"][c, min(b, nsub - 1)] += tot

    def close_cycle():
        f_e, f_n = 0.0, 0
        for s, v0 in cyc_start.items():
            v1 = cur[s]
            if v0 != v1 and v0 in "01" and v1 in "01":
                f_e += slot_er[s] if v1 == "1" else slot_ef[s]
                f_n += 1
        acc["func"][st["cyc"]] += f_e
        acc["tf"][st["cyc"]] = f_n
        cyc_start.clear()

    def close_window():
        close_cycle()
        R_reg.append(acc["reg"]); R_comb.append(acc["comb"]); R_func.append(acc["func"])
        R_tt.append(acc["tt"]); R_tf.append(acc["tf"]); R_blk.append(acc["blk"]); R_sw.append(acc["sw"])
        if nsub:
            R_fine.append(acc["fine"])
        st["in_win"] = False
        if args.progress:
            with open(args.progress, "w") as pf:
                pf.write("%d\n" % len(R_reg))

    def advance(t):
        if not st["in_win"]:
            return
        c = int((t - st["ts"]) // per)
        if c != st["cyc"]:
            if not st["half"]:                  # falling clock edge of the cycle that ends
                clock_edge("fall", nsub // 2)
            if c >= ncyc:
                close_window()
                return
            close_cycle()                       # cycles without events stay 0
            st["cyc"], st["half"] = c, 0
            clock_edge("rise", 0)               # rising edge, before any flip-flop updates
        if not st["half"] and (t - st["ts"] - st["cyc"] * per) >= 0.5 * per:
            st["half"] = 1
            clock_edge("fall", nsub // 2)

    def apply(s, old, new, t):
        if st["in_win"] and slot_cnt_l[s]:
            if s not in cyc_start:
                cyc_start[s] = old
            if old in "01" and new in "01":
                e = slot_er[s] if new == "1" else slot_ef[s]
                c = st["cyc"]
                if slot_reg_l[s]:
                    acc["reg"][c] += e
                else:
                    acc["comb"][c] += e
                acc["sw"][c] += slot_sw[s]
                acc["tt"][c] += 1
                acc["blk"][slot_blk[s], c] += e
                if nsub:
                    b = int((t - st["ts"] - c * per) // sub)
                    acc["fine"][c, b if b < nsub else nsub - 1] += e
            else:
                st["xz"] += 1
        cur[s] = new
        vbit[s] = 1 if new == "1" else 0

    def process_block(t, block):
        """all value changes of one timestamp. The window flag is handled
        first, so changes at the window's first instant are inside it."""
        advance(t)
        for vid, val in block:
            if vid == win_id and val == "1" and not st["in_win"]:
                open_window(t)
        for vid, val in block:
            m = idmap.get(vid)
            if m is None:
                continue
            for pos, s, w in m:
                if len(val) == 1 and w == 1:
                    new = val
                else:
                    v = val
                    if len(v) < w:                  # VCD left-extension rule
                        v = (v[0] if v[0] in "xz" else "0") * (w - len(v)) + v
                    new = v[pos]
                old = cur[s]
                if old != new:
                    apply(s, old, new, t)

    now = 0
    block = []
    for line in fh:
        if not line:
            continue
        c0 = line[0]
        if c0 == "#":
            if block:
                process_block(now, block)
                block = []
            now = int(line[1:])
            continue
        if c0 in "01xXzZ":
            block.append((line[1:].strip(), c0.lower()))
        elif c0 in "bB":
            val, vid = line[1:].split()
            block.append((vid, val.lower()))
        # $dumpvars / $end / reals / comments: nothing to do
    if block:
        process_block(now, block)
    advance(float("inf"))
    if st["in_win"]:
        close_window()

    # labels and cross-check from the testbench's .meta.csv (complete now)
    hdr, rows = read_meta(args.meta)
    ntr = len(R_reg)
    if ntr != len(rows):
        sys.exit("[gls_power] %d windows in the VCD but %d traces in %s"
                 % (ntr, len(rows), args.meta))
    bad = [i for i in range(ntr) if abs(starts[i] - rows[i][2]) > 1e-3]
    if bad:
        sys.exit("[gls_power] window %d starts at %.3f ns in the VCD but %.3f ns in the meta file"
                 % (bad[0], starts[bad[0]], rows[bad[0]][2]))
    if abs(float(hdr["clk_period_ns"]) - T) > 1e-9 or int(hdr["capture_cycles"]) != ncyc:
        sys.exit("[gls_power] --clk-ns/--capture do not match %s" % args.meta)
    labels = np.array([1 if r[1] == "R" else 0 for r in rows], dtype=np.int8)

    P_reg, P_comb, P_func = np.vstack(R_reg), np.vstack(R_comb), np.vstack(R_func)
    T_tot, T_func = np.vstack(R_tt), np.vstack(R_tf)
    P_switch = np.vstack(R_sw)
    P_tot = P_reg + P_comb
    P_glitch = P_tot - P_func
    P_internal = P_tot - P_switch
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    extra = {"E_fine": np.stack(R_fine), "bin_ps": float(args.bin_ps)} if nsub else {}
    np.savez_compressed(
        args.out,
        P_reg=P_reg, P_comb=P_comb, P_tot=P_tot, P_func=P_func, P_glitch=P_glitch,
        P_switch=P_switch, P_internal=P_internal,
        energy_model=("switching+internal+hidden+clock-pin" if LIB is not None else "switching"),
        T_tot=T_tot, T_func=T_func, labels=labels,
        clk_period_ns=T, capture_cycles=ncyc,
        dut=hdr.get("dut", ""), mode=hdr.get("mode", ""),
        tvla_target=hdr.get("tvla_target", ""), seed=hdr.get("seed", ""),
        n_reg_bits=n_reg, n_comb_bits=n_comb, vdd=args.vdd,
        power_model=args.power_model,
        P_block=np.stack(R_blk), block_names=np.array(block_names),
        secret_id=np.full(ntr, -1), secret_val=np.full(ntr, -1),
        context_id=np.full(ntr, -1), context_val=np.full(ntr, -1),
        **extra)
    tf = int(T_func.sum())
    tt = int(T_tot.sum())
    print("[gls_power] %s" % args.power_model)
    print("[gls_power] dut=%s mode=%s : %d traces x %d cycles, T=%.2f ns"
          % (hdr.get("dut"), hdr.get("mode"), ntr, ncyc, T))
    print("[gls_power] mean per cycle: P_reg=%.1f fJ  P_comb=%.1f fJ  P_tot=%.1f fJ  "
          "(glitch energy %.1f %% of P_tot)"
          % (P_reg.mean(), P_comb.mean(), P_tot.mean(),
             100.0 * max(0.0, P_glitch.sum()) / max(1e-12, P_tot.sum())))
    print("[gls_power] switching energy %.1f %% of P_tot, cell internal/hidden/clock-pin %.1f %%"
          % (100.0 * P_switch.sum() / max(1e-12, P_tot.sum()),
             100.0 * P_internal.sum() / max(1e-12, P_tot.sum())))
    print("[gls_power] toggles: %d needed + %d extra (glitch) = +%.1f %% ; %d x/z transitions skipped"
          % (tf, tt - tf, 100.0 * (tt - tf) / max(1, tf), st["xz"]))
    print("[gls_power] wrote %s in %.0f s" % (args.out, time.time() - t0))


if __name__ == "__main__":
    main()
