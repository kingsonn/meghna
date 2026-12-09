"""Executor behaviour: queue order, parking on writes, repair observations, caps."""

from types import SimpleNamespace

from app.agent.executor import Executor
from app.orchestrator import tools as registry
from app.providers.base import Plan, PlanStep


class _FakeEngine:
    """Records begin() calls; the executor must park every write, not run it."""

    def __init__(self):
        self.begun: list[str] = []

    def begin(self, db, *, shop, session, spec, arguments, readback):
        self.begun.append(spec.name)
        return SimpleNamespace(id="row-1")


def _session():
    return SimpleNamespace(language="hi", mode="IDLE", cart=[], pending=None)


def _run(plan, monkeypatch, runs=None):
    engine = _FakeEngine()
    seen: list[str] = []

    def fake_run(ctx, args):
        seen.append(ctx.transcript)
        return SimpleNamespace(reply=f"{ctx.transcript} ok", data=None)

    real_tools = dict(registry.TOOLS)
    class _FakeArgs(dict):
        def model_dump(self):
            return dict(self)

    def fake_args(a):
        return _FakeArgs(a if isinstance(a, dict) else {})

    specs = {
        "read_tool": SimpleNamespace(
            args_model=SimpleNamespace(model_validate=fake_args),
            run=fake_run,
            requires_confirmation=False,
            preflight=None,
            name="read_tool",
        ),
        "write_tool": SimpleNamespace(
            args_model=SimpleNamespace(model_validate=fake_args),
            run=fake_run,
            requires_confirmation=True,
            preflight=lambda ctx, args: "likh doon?",
            name="write_tool",
        ),
    }
    monkeypatch.setattr(registry, "TOOLS", {**real_tools, **specs})

    executor = Executor(engine)  # type: ignore[arg-type]
    report = executor.run(db=None, shop=SimpleNamespace(id=1), session=_session(), plan=plan, transcript="test")
    return report, engine, seen


def test_legacy_single_tool_plans_run_as_one_step(monkeypatch):
    report, engine, seen = _run(Plan(tool="read_tool", arguments={"x": 1}), monkeypatch)
    assert len(report.outcomes) == 1
    assert report.outcomes[0].kind == "ran"
    assert not report.parked and engine.begun == []


def test_reads_continue_the_queue_and_a_write_parks_it(monkeypatch):
    plan = Plan(
        steps=[
            PlanStep(kind="tool", tool="read_tool"),
            PlanStep(kind="say", text="ho gaya"),
        ]
    )
    report, engine, _ = _run(plan, monkeypatch)
    assert [o.kind for o in report.outcomes] == ["ran", "said"]
    assert report.spoken == "ho gaya"


def test_write_parks_and_stops_the_queue(monkeypatch):
    plan = Plan(
        steps=[
            PlanStep(kind="tool", tool="write_tool", arguments={"qty": 2}),
            PlanStep(kind="say", text="never spoken"),
        ]
    )
    report, engine, _ = _run(plan, monkeypatch)
    assert report.parked
    assert engine.begun == ["write_tool"], "the write must go through the engine's proposal path"
    assert report.pending is not None and report.pending.tool == "write_tool"
    assert report.spoken == "likh doon?", "the owner hears the read-back, not the rest of the queue"
    assert [o.kind for o in report.outcomes if o.kind == "said"] == []


def test_unknown_tool_becomes_a_repair_not_a_crash(monkeypatch):
    report, _, _ = _run(Plan(tool="record_basket_sale"), monkeypatch)
    assert report.outcomes[0].kind == "repair"
    assert report.repairs == 1
    assert "record_basket_sale" in report.outcomes[0].text


def test_say_and_ask_steps_speak_without_running_tools(monkeypatch):
    plan = Plan(steps=[PlanStep(kind="ask", text="kitne kilo?")])
    report, engine, seen = _run(plan, monkeypatch)
    assert engine.begun == [] and seen == []
    assert report.spoken == "kitne kilo?"
    assert report.outcomes[0].kind == "asked"


def test_tool_cap_stops_an_endless_queue(monkeypatch):
    plan = Plan(tool="read_tool", steps=[PlanStep(kind="tool", tool="read_tool")] * 3)
    report, _, seen = _run(plan, monkeypatch)
    assert len(seen) <= 8
    assert all(o.kind == "ran" for o in report.outcomes)
