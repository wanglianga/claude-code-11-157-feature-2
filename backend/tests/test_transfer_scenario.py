"""跨刊转投样例剧本作为端到端回归。"""
from app.transfer_scenario import run_transfer_flow


def test_transfer_scenario_all_checks_pass(client):
    flow = run_transfer_flow(client, log=lambda *_a, **_k: None)
    failed = [c for c in flow.checks if not c["ok"]]
    assert not failed, f"转投样例失败项：{[c['name'] for c in failed]}"
    assert len(flow.checks) >= 15
