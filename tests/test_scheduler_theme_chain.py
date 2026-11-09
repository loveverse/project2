"""收盘题材 v2 链路：执行顺序与单步失败隔离。"""

from __future__ import annotations


def test_theme_v2_chain_order_and_failure_isolation(tmp_db, monkeypatch):
    from qd import scheduler
    import qd.features.catchup_pool as catchup_pool
    import qd.features.dual_axis as dual_axis
    import qd.features.leader_lifecycle as leader_lifecycle
    import qd.features.mainline as mainline
    import qd.features.regulation as regulation
    import qd.features.stock_identity as stock_identity
    import qd.features.theme_end as theme_end
    import qd.features.theme_rebuild as theme_rebuild
    import qd.features.theme_roles as theme_roles
    import qd.sync.reason_sync as reason_sync

    calls: list[str] = []

    def fake(name: str, boom: bool = False):
        def _run(*args, **kwargs):
            calls.append(name)
            if boom:
                raise RuntimeError(f"{name} down")
            return {"step": name}

        return _run

    monkeypatch.setattr(reason_sync, "sync_limit_reason", fake("limit_reason"))
    monkeypatch.setattr(theme_rebuild, "rebuild_theme_v2", fake("theme_v2", boom=True))
    monkeypatch.setattr(regulation, "rebuild_stock_regulation", fake("regulation"))
    monkeypatch.setattr(mainline, "rebuild_mainline", fake("mainline"))
    monkeypatch.setattr(theme_roles, "rebuild_theme_roles", fake("theme_roles"))
    monkeypatch.setattr(dual_axis, "rebuild_dual_axis", fake("dual_axis"))
    monkeypatch.setattr(leader_lifecycle, "rebuild_leader_lifecycle", fake("leader_lifecycle"))
    monkeypatch.setattr(stock_identity, "rebuild_stock_identity", fake("stock_identity"))
    monkeypatch.setattr(catchup_pool, "rebuild_catchup_pool", fake("catchup"))
    monkeypatch.setattr(theme_end, "rebuild_theme_end", fake("theme_end"))

    result = scheduler._theme_v2_chain(tmp_db, {}, "2024-01-03")

    assert calls == [
        "limit_reason", "theme_v2", "regulation", "mainline", "theme_roles",
        "dual_axis", "leader_lifecycle", "stock_identity", "catchup", "theme_end",
    ]
    assert "error" in result["theme_v2"]
    assert result["regulation"] == {"step": "regulation"}
    assert result["mainline"] == {"step": "mainline"}
    assert result["stock_identity"] == {"step": "stock_identity"}
    assert result["theme_end"] == {"step": "theme_end"}
