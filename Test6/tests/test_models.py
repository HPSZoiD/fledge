from models import APIConfig, PromptItem, DistillationConfig, RunStatus, utc_now_iso


def test_normalized_model_lowercases_and_strips():
    a = APIConfig(api_id="a1", base_url="u", api_key="k", model="  LLaMA-3.1-8B ")
    assert a.normalized_model == "llama-3.1-8b"


def test_normalized_model_case_insensitive_equality():
    a = APIConfig(api_id="a1", base_url="u", api_key="k", model="llama")
    b = APIConfig(api_id="a2", base_url="u", api_key="k", model="LLAMA")
    assert a.normalized_model == b.normalized_model


def test_prompt_item_index_preserved():
    p = PromptItem(index=7, text="hi")
    assert p.index == 7 and p.text == "hi"


def test_config_defaults():
    c = DistillationConfig(session_id="s")
    assert c.max_concurrency == 4
    assert c.max_retries == 4
    assert c.backoff_base == 0.5
    assert c.backoff_cap == 30.0


def test_utc_now_iso_returns_string():
    s = utc_now_iso()
    assert isinstance(s, str) and "T" in s
