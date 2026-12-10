"""Form ladder: agent/form.py and docs/form.js must label the same games the same way."""
import json, random, subprocess, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from agent import form

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _cases():
    rnd = random.Random(7)
    out = []
    for i in range(400):
        n = rnd.randint(8, 20)
        base_m, base_v = rnd.uniform(14, 36), rnd.uniform(0.5, 30)
        g = []
        for k in range(n):
            late = k >= n - 5
            m = max(1, base_m + rnd.gauss(0, 3) + (rnd.choice([-6, 0, 0, 6]) if late and i % 3 == 0 else 0))
            v = max(0, base_v * m / base_m * (1 + (rnd.choice([-0.3, 0, 0.3]) if late and i % 3 == 1 else 0)) + rnd.gauss(0, base_v * 0.15))
            g.append([round(m, 1), round(v, 1), round(rnd.uniform(0.9, 1.1), 3)])
        out.append(g)
    return out


def test_python_and_js_agree():
    cases = _cases()
    js = "const F=require('./docs/form.js');const c=JSON.parse(require('fs').readFileSync(0,'utf8'));" \
         "process.stdout.write(JSON.stringify(c.map(g=>{const L=F.label(g);return [L.label,L.sched10==null?null:Math.round(L.sched10*1e6)/1e6, L.label?F.tonightVs(L.sched10,1.07):null]})))"
    r = subprocess.run(["node", "-e", js], input=json.dumps(cases), capture_output=True, text=True, cwd=ROOT, check=True)
    got = json.loads(r.stdout)
    labels = set()
    for g, (jl, js10, jtv) in zip(cases, got):
        pl, ps10 = form.label([tuple(x) for x in g])
        assert pl == jl, (g, pl, jl)
        if pl:
            assert abs(ps10 - js10) < 1e-5
            assert form.tonight_vs(ps10, 1.07) == jtv
            labels.add(pl)
    assert len(labels) >= 5, labels


def test_short_history_has_no_label():
    assert form.label([(30, 10, 1.0)] * 11) == (None, None)
    assert form.label([(30, 10, 1.0)] * 12)[0] == "Steady"


def test_role_up():
    g = [(24, 12, 1.0)] * 15 + [(32, 16, 1.0)] * 5
    assert form.label(g)[0] == "Role up"
