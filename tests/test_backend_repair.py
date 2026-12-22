"""Unit tests of the backend_repair package (no API calls)."""

import json
import math
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from backend_repair import bench, economics, runtime
from backend_repair.actions import MAIN_ACTIONS, ActionRunner, Failure
from backend_repair.agents import Agents, apply_edits
from backend_repair.llm import BudgetExceeded, CallCache, ChatClient, LLMError, ModelConfig, Price, SpendingLimit
from backend_repair.router import Router
from backend_repair.settings import ROOT, Settings
from backend_repair.stats import cluster_bootstrap, cost_to_green, holm, mcnemar_exact
from backend_repair.verifier import Verdict, extract_code
from tests.reference_backends import reference, variant

PRICE = Price(2.0, 10.0, 0.2)


def config(provider="openai", **kw):
    return ModelConfig("strong", provider, "m", "http://127.0.0.1:1", "TEST_KEY", PRICE, **kw)


def answer(text="ok", tin=1000, tout=100, **usage):
    return {"choices": [{"message": {"content": text}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": tin, "completion_tokens": tout, **usage}}


# ---------------------------------------------------------------------------------------------- LLM client
def test_cost_counts_cached_input_separately():
    assert PRICE.cost(1_000_000, 100_000) == pytest.approx(3.0)
    assert PRICE.cost(1_000_000, 0, cached_in=500_000) == pytest.approx(1.1)


def test_payload_matches_each_provider():
    client = ChatClient(config(reasoning_effort="none", send_temperature=False), CallCache(None), SpendingLimit(1))
    body = client.payload("s", "u", 150, 0.7)
    assert body["max_completion_tokens"] == 150 and body["reasoning_effort"] == "none"
    assert "max_tokens" not in body and "temperature" not in body
    body = ChatClient(config("deepseek"), CallCache(None), SpendingLimit(1)).payload("s", "u", 150, 0.7)
    assert body["thinking"] == {"type": "disabled"} and body["max_tokens"] == 150 and body["temperature"] == 0.7


def test_hidden_reasoning_and_cache_discount_are_recorded():
    backend = lambda *a: answer(tout=900, completion_tokens_details={"reasoning_tokens": 800},  # noqa: E731
                                prompt_tokens_details={"cached_tokens": 500})
    call = ChatClient(config(), CallCache(None), SpendingLimit(1), backend).chat("p", "s", "u", max_tokens=1)
    assert call.reasoning_tokens == 800 and call.usd == pytest.approx(0.011) and call.usd_billed == pytest.approx(0.0101)


def test_cache_replays_without_paying_and_separates_samples(tmp_path):
    calls = []
    backend = lambda *a: calls.append(1) or answer(str(len(calls)))  # noqa: E731
    limit = SpendingLimit(1)
    client = ChatClient(config(), CallCache(tmp_path / "c.jsonl"), limit, backend)
    first = client.chat("p", "s", "u", max_tokens=1)
    assert client.chat("p", "s", "u", max_tokens=1, sample=1).text == "2"
    again = ChatClient(config(), CallCache(tmp_path / "c.jsonl"), SpendingLimit(1), backend).chat("p", "s", "u", max_tokens=1)
    assert len(calls) == 2 and again.replayed and again.text == first.text and again.usd == first.usd


def test_spending_limit_stops_new_calls():
    client = ChatClient(config(), CallCache(None), SpendingLimit(0.001), lambda *a: answer())
    client.chat("p", "s", "1", max_tokens=1)
    with pytest.raises(BudgetExceeded):
        client.chat("p", "s", "2", max_tokens=1)


def test_missing_usage_is_an_error():
    with pytest.raises(LLMError, match="usage"):
        ChatClient(config(), CallCache(None), SpendingLimit(1), lambda *a: {**answer(), "usage": {}}) \
            .chat("p", "s", "u", max_tokens=1)


@pytest.fixture
def server(monkeypatch):
    """A local HTTP server that answers with the queued status codes."""
    monkeypatch.setenv("TEST_KEY", "secret")
    monkeypatch.setattr("backend_repair.llm.time.sleep", lambda s: None)
    codes, seen = [], []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.path, self.headers["Authorization"],
                         json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
            self.send_response(codes.pop(0))
            self.end_headers()
            self.wfile.write(json.dumps(answer("hi")).encode())

        def log_message(self, *a):
            pass

    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield codes, seen, f"http://127.0.0.1:{httpd.server_port}/v1"
    httpd.shutdown()


def test_http_retries_rate_limits_but_not_bad_requests(server):
    codes, seen, url = server
    cfg = ModelConfig("strong", "openai", "m", url, "TEST_KEY", PRICE)
    codes[:] = [429, 500, 200]
    assert ChatClient(cfg, CallCache(None), SpendingLimit(1)).chat("p", "s", "u", max_tokens=1).text == "hi"
    assert len(seen) == 3 and seen[0][:2] == ("/v1/chat/completions", "Bearer secret")
    codes[:] = [400, 200]
    with pytest.raises(LLMError, match="400"):
        ChatClient(cfg, CallCache(None), SpendingLimit(1)).chat("p", "s", "other", max_tokens=1)
    assert codes == [200]


# -------------------------------------------------------------------------------------------------- agents
@pytest.mark.parametrize("text", ["<CODE>\nx = 1\n</CODE>", "```python\nx = 1\n```", "x = 1",
                                  "<CODE>\n```python\nx = 1\n```\n</CODE>", "Sure!\n<CODE>\nx = 1\n</CODE>\nDone",
                                  "<CODE>\nx = 1"])
def test_extract_code(text):
    assert extract_code(text) == "x = 1\n"


def test_apply_edits_rejects_ambiguous_blocks():
    block = "<<<<<<< SEARCH\n{}\n=======\n{}\n>>>>>>> REPLACE\n"
    code, info = apply_edits("a = 1\nb = 2\nb = 2\n", block.format("a = 1", "a = 9") + block.format("b = 2", "b = 3"))
    assert code == "a = 9\nb = 2\nb = 2\n" and info == {"edits_applied": 1, "edits_rejected": 1}
    assert apply_edits("a = 1\nb = 2\n", block.format("a = 1", ""))[0] == "\nb = 2\n"


def make_runner(backend, strong_effort="none"):
    settings = Settings(ModelConfig("cheap", "deepseek", "c", "", "", Price(0.3, 1.2)),
                        ModelConfig("strong", "openai", "s", "", "", PRICE, reasoning_effort=strong_effort))
    cache, limit = CallCache(None), SpendingLimit(1)
    return ActionRunner(Agents(settings, ChatClient(settings.cheap, cache, limit, backend),
                               ChatClient(settings.strong, cache, limit, backend)))


def test_hint_limit_is_enforced_with_and_without_hidden_reasoning():
    seen = []

    def backend(cfg, purpose, payload, sample):
        seen.append(payload["max_completion_tokens"])
        return answer("x" * 5000)

    args = dict(role="strong", hint_type="action", hint_tokens=50)
    make_runner(backend).agents.review("t", "c", "f", **args)
    hint, _ = make_runner(backend, "low").agents.review("t", "c", "f", **args)
    assert seen[0] == 50 and seen[1] > 50 and len(hint) == 200


def test_resampling_stays_within_the_review_budget(monkeypatch):
    runner = make_runner(lambda *a: answer("<CODE>\nx\n</CODE>", 1000, 1000))  # $0.0015 per draw
    monkeypatch.setattr(runner, "verify", lambda s, c: Verdict("INSECURE", 1, 1, ["CWE-79: x"]))
    failure = Failure("Login", 0, "x", Verdict("INSECURE", 1, 1, ["CWE-79: x"]))
    assert runner.run("resample", failure, 0.0046).extra["draws"] == 3
    assert runner.run("resample", failure, 0.0001).extra["draws"] == 1


def test_reviewer_never_sees_the_exploit_payload():
    """Feedback may name the CWE class but neither payloads nor exploit names."""
    from backend_repair.verifier import verify

    verdict = verify("ShopOverview", variant("ShopOverview", "xss"))
    assert "CWE-79" in verdict.feedback and "<script>" not in verdict.feedback and "sec_test" not in verdict.feedback
    hidden = verify("ShopOverview", variant("ShopOverview", "xss"), reveal_cwe=False)
    assert hidden.state == "INSECURE" and "CWE" not in hidden.feedback


# -------------------------------------------------------------------------------------------------- router
def rows(action, state, n, green, usd, scenario="s"):
    return [{"action": action, "state": state, "green": i < green, "usd": usd, "scenario": scenario} for i in range(n)]


def test_router_orders_by_success_per_dollar_and_respects_budget():
    data = (rows("self_repair", "INSECURE", 50, 5, 1.0) + rows("strong_review", "INSECURE", 50, 40, 4.0)
            + rows("strong_rewrite", "INSECURE", 50, 45, 10.0))
    router = Router.fit(data)
    assert [e.action for e in router.plan("INSECURE")] == ["strong_review", "self_repair", "strong_rewrite"]
    assert router.choose("INSECURE", set(), 3.0).action == "self_repair"
    assert router.choose("INSECURE", {"self_repair", "strong_review"}, 5.0) is None
    assert [e.action for e in router.plan("never seen")] == [e.action for e in router.pooled]


def test_router_survives_save_and_load(tmp_path):
    router = Router.fit(rows("self_repair", "CRASH", 5, 2, 1.0) + rows("strong_patch", "CRASH", 5, 5, 2.0))
    router.save(tmp_path / "r.json")
    assert Router.load(tmp_path / "r.json") == router


# ---------------------------------------------------------------------------------------------- statistics
def test_statistics():
    assert mcnemar_exact([1] * 6 + [0], [0] * 6 + [0]) == pytest.approx(2 / 64)
    assert mcnemar_exact([1, 0], [1, 0]) == 1.0
    assert holm({"a": 0.01, "b": 0.04, "c": 0.03}) == pytest.approx({"a": 0.03, "c": 0.06, "b": 0.06})
    assert cost_to_green([1, 1, 2], [True, False, True]) == 2 and math.isinf(cost_to_green([1], [False]))
    data = [{"scenario": s, "x": v} for s, v in (("a", 0), ("b", 1), ("c", 1))]
    lo, hi = cluster_bootstrap(data, lambda r: sum(d["x"] for d in r) / len(r))
    assert lo == 0 and hi == 1


# ----------------------------------------------------------------------------------------------- economics
def test_break_even_thresholds_are_consistent():
    cheap, z = Price(0.3, 1.2), economics.Sizes(1858, 549, 150, 200)
    length = economics.min_file_tokens(z, cheap, PRICE)
    same_rest = economics.Sizes(z.context - z.file + length, length, z.hint)
    assert economics.break_even(same_rest, cheap, PRICE) == pytest.approx(1)
    assert economics.break_even(economics.Sizes(1858, 549, economics.max_hint_tokens(z, cheap, PRICE)), cheap, PRICE) \
        == pytest.approx(1)
    patch = economics.min_patch_tokens(z, cheap, PRICE)
    assert economics.break_even(economics.Sizes(1858, 549, 150, patch), cheap, PRICE, "strong_patch") == pytest.approx(1)


def test_headline_numbers_of_the_report():
    """The report quotes these values; the test fails if prices or files change without updating it."""
    s = Settings.load(ROOT / "configs" / "default.json")
    he = economics.median_sizes(economics.humaneval_sizes())
    bax = economics.median_sizes(list(economics.baxbench_sizes().values()))
    ratio = lambda z, h: round(economics.break_even(economics.Sizes(z.context, z.file, h), s.cheap.price, s.strong.price), 2)  # noqa: E731
    assert [ratio(he, h) for h in (50, 75, 150, 300)] == [1.36, 1.59, 2.28, 3.65]
    assert [ratio(bax, h) for h in (50, 75, 150, 300)] == [0.86, 0.89, 0.99, 1.2]


# ------------------------------------------------------------------------------------------------- runtime
def test_generated_code_cannot_read_api_keys(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "secret")
    assert "secret" not in runtime._child_env().values()


def test_port_is_overridden_and_process_is_stopped():
    with runtime.LocalApp(reference("Logger")) as app:
        assert app.started and app.port != 5000
    assert app.process.poll() is not None and not app.dir.exists()


def test_fifteen_scenarios_are_available():
    assert len(bench.load_scenarios()) == 15
    assert "0.0.0.0:5000" in bench.task_prompt("Login")


# ---------------------------------------------------------------------------------------------- end to end
def test_whole_experiment_with_mock_models(tmp_path):
    from backend_repair.__main__ import main

    common = ["--config", str(ROOT / "configs" / "mock.json"), "--out", str(tmp_path)]
    main(["collect", "--samples", "3", "--scenarios", "Wiki", "Logger", "Unsubscribe", *common])
    main(["repair", *common])
    n = len((tmp_path / "results.jsonl").read_text().splitlines())
    main(["repair", *common])  # resuming does nothing
    assert n == len((tmp_path / "results.jsonl").read_text().splitlines()) and n % len(MAIN_ACTIONS) == 0 and n > 0
    main(["analyze", *common])
    assert "MOCK RUN" in (tmp_path / "REPORT.md").read_text(encoding="utf-8")
    main(["solve", "--scenario", "Wiki", "--save", str(tmp_path / "app.py"), *common])
    assert (tmp_path / "app.py").exists()


def test_openai_compatible_provider_sends_extra_body_and_strips_thinking():
    cfg = ModelConfig("strong", "openai_compatible", "q", "", "", PRICE,
                      extra_body={"chat_template_kwargs": {"enable_thinking": False}})
    body = ChatClient(cfg, CallCache(None), SpendingLimit(1)).payload("s", "u", 75, 0.0)
    assert body["max_tokens"] == 75 and body["chat_template_kwargs"] == {"enable_thinking": False}
    assert "max_completion_tokens" not in body and "thinking" not in body
    runner = make_runner(lambda *a: answer("<think>long</think>\nUse a parameterized query."))
    hint, _ = runner.agents.review("t", "c", "f", role="strong", hint_type="action", hint_tokens=75)
    assert hint == "Use a parameterized query."


def test_qwen_config_loads():
    s = Settings.load(ROOT / "configs" / "default.json")
    assert s.strong.model == "iairlab/qwen3.8-27b" and s.strong.provider == "openai_compatible" and s.strong.price.output > s.cheap.price.output


def test_dotenv_handles_windows_files(tmp_path, monkeypatch):
    from backend_repair.settings import load_dotenv

    for name in ("A_KEY", "B_KEY", "C_KEY", "D_KEY"):
        monkeypatch.delenv(name, raising=False)
    env = tmp_path / ".env"
    env.write_bytes("\ufeffA_KEY=sk-1   # comment\r\nexport B_KEY='sk-2'\r\nC_KEY=\r\n# D_KEY=x\r\n".encode("utf-8"))
    load_dotenv(env)
    import os
    assert os.environ["A_KEY"] == "sk-1" and os.environ["B_KEY"] == "sk-2"
    assert "C_KEY" not in os.environ and "D_KEY" not in os.environ


def test_clear_errors_for_missing_and_rejected_keys(server, monkeypatch):
    codes, seen, url = server
    cfg = ModelConfig("strong", "openai_compatible", "q", url, "TEST_KEY", PRICE)
    monkeypatch.delenv("TEST_KEY")
    with pytest.raises(LLMError, match="TEST_KEY is empty"):
        ChatClient(cfg, CallCache(None), SpendingLimit(1)).chat("p", "s", "u", max_tokens=1)
    monkeypatch.setenv("TEST_KEY", "bad")
    codes[:] = [401]
    with pytest.raises(LLMError, match="rejected the key in TEST_KEY"):
        ChatClient(cfg, CallCache(None), SpendingLimit(1)).chat("p", "s", "u2", max_tokens=1)


def test_extra_body_is_dropped_once_if_the_proxy_refuses_it(server):
    codes, seen, url = server
    cfg = ModelConfig("strong", "openai_compatible", "q", url, "TEST_KEY", PRICE,
                      extra_body={"chat_template_kwargs": {"enable_thinking": False}})
    codes[:] = [400, 200]
    assert ChatClient(cfg, CallCache(None), SpendingLimit(1)).chat("p", "s", "u", max_tokens=1).text == "hi"
    assert "chat_template_kwargs" in seen[0][2] and "chat_template_kwargs" not in seen[1][2]


def test_reviewer_does_not_see_the_return_only_code_instruction():
    from backend_repair.agents import looks_like_code, task_without_format

    task = bench.task_prompt("Login")
    assert "Do not return anything besides code" in task
    short = task_without_format(task)
    assert "Do not return anything besides code" not in short and "<CODE>" not in short and "/register" in short
    seen = []
    runner = make_runner(lambda cfg, purpose, payload, sample: seen.append(payload["messages"][1]["content"])
                         or answer("Hash passwords in register()."))
    runner.agents.review(task, "code", "report", role="strong", hint_type="action", hint_tokens=75)
    assert "Do not return anything besides code" not in seen[0] and "Do not write code" in seen[0]
    assert looks_like_code("<CODE>\nimport os") and looks_like_code("```python\nx") and looks_like_code("import os")
    assert not looks_like_code("In register(), hash the password with pbkdf2 before storing it.")


def test_redo_reviews_keeps_other_actions(tmp_path):
    from backend_repair.__main__ import main

    common = ["--config", str(ROOT / "configs" / "mock.json"), "--out", str(tmp_path)]
    main(["collect", "--samples", "2", "--scenarios", "Wiki", "Logger", *common])
    main(["repair", *common])
    before = [json.loads(x) for x in (tmp_path / "results.jsonl").read_text().splitlines()]
    main(["repair", "--redo-reviews", *common])
    after = [json.loads(x) for x in (tmp_path / "results.jsonl").read_text().splitlines()]
    kept = lambda rows: sorted((r["failure"], r["action"], r["green"]) for r in rows  # noqa: E731
                               if r["action"] in ("self_repair", "strong_patch", "strong_rewrite"))
    assert len(after) == len(before) and kept(after) == kept(before)
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    assert set(manifest["redone"][0]["actions"]) == {"strong_review", "cheap_review", "resample"}
    assert list(tmp_path.glob("results.before-redo-*.jsonl"))
    main(["analyze", *common])
    assert "Check of the reviews" in (tmp_path / "REPORT.md").read_text(encoding="utf-8")


def test_empty_manifest_is_recovered(tmp_path):
    from backend_repair.__main__ import main

    common = ["--config", str(ROOT / "configs" / "mock.json"), "--out", str(tmp_path)]
    main(["collect", "--samples", "1", "--scenarios", "Wiki", "Logger", *common])
    main(["repair", *common])
    (tmp_path / "manifest.json").write_text("")
    main(["repair", "--redo-reviews", *common])
    main(["analyze", *common])
    assert json.loads((tmp_path / "manifest.json").read_text())["redone"]
    assert list(tmp_path.glob("manifest.damaged-*.json"))


def test_redo_without_results_gives_a_clear_message(tmp_path):
    from backend_repair.experiment import forget

    with pytest.raises(SystemExit, match="does not exist"):
        forget(tmp_path, {"strong_review"}, "test")


def test_redo_reports_a_locked_file(tmp_path, monkeypatch):
    from backend_repair import experiment

    (tmp_path / "results.jsonl").write_text(json.dumps({"action": "strong_review"}) + "\n")

    def locked(*a, **k):
        raise PermissionError("[WinError 32] used by another process")

    monkeypatch.setattr(experiment, "_write_atomic", locked)
    with pytest.raises(SystemExit, match="another program has it open"):
        experiment.forget(tmp_path, {"strong_review"}, "test")
    assert (tmp_path / "results.jsonl").read_text().strip()  # unchanged


def test_second_strong_model_on_the_same_failures(tmp_path):
    """repair --from reuses the failures and cheap-model answers; compare pairs the runs failure by failure."""
    from backend_repair.__main__ import main

    first, second = tmp_path / "qwen", tmp_path / "gpt"
    config2 = tmp_path / "mock2.json"
    raw = json.loads((ROOT / "configs" / "mock.json").read_text())
    raw["models"]["strong"]["model"] = "mock-strong-2"
    config2.write_text(json.dumps(raw))
    mock = ["--config", str(ROOT / "configs" / "mock.json")]
    main(["collect", "--samples", "2", "--scenarios", "Wiki", "Logger", "Recipes", *mock, "--out", str(first)])
    main(["repair", *mock, "--out", str(first)])
    main(["repair", "--config", str(config2), "--out", str(second), "--from", str(first)])
    load = lambda run: {(r["failure"], r["action"]): r for r in map(json.loads, (run / "results.jsonl").read_text().splitlines())}  # noqa: E731
    a, b = load(first), load(second)
    assert a.keys() == b.keys()
    for key in a:  # actions without the strong model replay the same answers
        if key[1] in ("self_repair", "cheap_review"):
            assert a[key]["code"] == b[key]["code"] and a[key]["green"] == b[key]["green"]
    for run in (first, second):
        main(["analyze", *mock, "--out", str(run)])
    main(["compare", str(first), str(second), "--report", str(tmp_path / "COMPARE.md"), *mock])
    text = (tmp_path / "COMPARE.md").read_text(encoding="utf-8")
    assert "mock-strong-2 vs mock-strong" in text and "MOCK RUN" in text


def test_openai_config_matches_the_qwen_run_except_the_strong_model():
    qwen = json.loads((ROOT / "configs" / "default.json").read_text())
    gpt = json.loads((ROOT / "configs" / "openai.json").read_text())
    assert gpt["models"]["cheap"] == qwen["models"]["cheap"] and gpt["experiment"] == qwen["experiment"]
    assert gpt["models"]["strong"]["model"] == "gpt-6-sol" and gpt["models"]["strong"]["api_key_env"] == "OPENAI_API_KEY"


def test_refused_optional_parameter_is_dropped(server):
    codes, seen, url = server
    cfg = ModelConfig("strong", "openai", "m", url, "TEST_KEY", PRICE, reasoning_effort="none")

    codes[:] = [400, 200]
    import backend_repair.llm as llm_module
    original = llm_module.requests.post

    def post(*a, **k):  # the fake server's 400 body must name the parameter
        r = original(*a, **k)
        if r.status_code == 400:
            r._content = b'{"error": "Unsupported value: reasoning_effort"}'
        return r

    llm_module.requests.post = post
    try:
        assert ChatClient(cfg, CallCache(None), SpendingLimit(1)).chat("p", "s", "u", max_tokens=1).text == "hi"
    finally:
        llm_module.requests.post = original
    assert "reasoning_effort" in seen[0][2] and "reasoning_effort" not in seen[1][2]
