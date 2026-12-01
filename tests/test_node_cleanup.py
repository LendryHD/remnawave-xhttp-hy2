import importlib.util
from pathlib import Path
import unittest

spec = importlib.util.spec_from_file_location("cleanup", Path(__file__).resolve().parents[1] / "rw-node-cleanup.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

N = "11111111-1111-4111-8111-111111111111"
O = "22222222-2222-4222-8222-222222222222"
P = "33333333-3333-4333-8333-333333333333"
H = "44444444-4444-4444-8444-444444444444"
D = "node.example.org"

class Fake:
    def __init__(self, nodes, hosts, profiles):
        self.data = nodes, hosts, profiles
    def snapshot(self):
        return self.data

def node(id=N, address=D, profile=P):
    return {"uuid": id, "address": address, "configProfile": {"activeConfigProfileUuid": profile}}

def host(links=None, address=D):
    return {"uuid": H, "address": address, "nodes": links or [], "inbound": {"configProfileUuid": P}}

def profile(nodes=None, config=None):
    return {"uuid": P, "nodes": [{"uuid": n} for n in (nodes or [N])], "config": config or {}}

class CleanupTests(unittest.TestCase):
    def test_domain_validation(self):
        self.assertEqual(m.domain_name(D), D)
        for bad in ("../etc", "a..b", "a.b/", "-a.b", "a.b;id", "a.b."):
            with self.assertRaises(RuntimeError):
                m.domain_name(bad)

    def test_exclusive_host(self):
        p = profile()
        h = host()
        self.assertEqual(m.node_plan(Fake([node()], [h], [p]), N, D), (node(), p, [h], []))

    def test_shared_host_never_deleted(self):
        h = host([N, O])
        _, p, delete, ambiguous = m.node_plan(Fake([node(), node(O, "other.example.org")], [h], [profile([N, O])]), N, D)
        self.assertIsNone(p)
        self.assertEqual(delete, [])
        self.assertEqual(ambiguous, [h])

    def test_duplicate_address_never_deleted(self):
        h = host([N])
        _, _, delete, ambiguous = m.node_plan(Fake([node(), node(O, D, None)], [h], [profile()]), N, D)
        self.assertEqual(delete, [])
        self.assertEqual(ambiguous, [h])

    def test_overlay_node(self):
        h = host()
        _, _, delete, ambiguous = m.node_plan(Fake([node(address="100.64.0.2")], [h], [profile()]), N, D)
        self.assertEqual(delete, [h])
        self.assertEqual(ambiguous, [])

    def test_certificate_reference(self):
        p = profile(config={"inbounds": [{"tlsSettings": {"certificateFile": m.CONTAINER_CERT + "/" + D + "/fullchain.pem"}}]})
        self.assertEqual(m.references([p], D), [P])
        self.assertEqual(m.references([p], "other.example.org"), [])

if __name__ == "__main__":
    unittest.main()
