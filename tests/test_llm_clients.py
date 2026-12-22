"""Tests for OpenAICompatClient and MockLLMClient."""

from __future__ import annotations

import httpx
import pytest

from my_npcs.llm.base import LLMError, LLMMessage
from my_npcs.llm.mock import MockLLMClient
from my_npcs.llm.openai_compat import OpenAICompatClient
from my_npcs.tts import find_swear_spans


async def test_openai_compat_happy_path_and_usage() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == httpx.URL("http://llm.local:8080/v1/chat/completions")
        assert request.headers["authorization"] == "Bearer test-key"
        return httpx.Response(
            200,
            json={
                "model": "mlx-community/Llama-3.2-3B-Instruct-4bit",
                "choices": [
                    {"message": {"role": "assistant", "content": "  Hi from the circus!  "}}
                ],
                "usage": {"prompt_tokens": 12, "completion_tokens": 5, "total_tokens": 17},
            },
        )

    http_client = httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        headers={"Authorization": "Bearer test-key"},
    )
    client = OpenAICompatClient(
        base_url="http://llm.local:8080/v1/",
        model="default",
        api_key="test-key",
        backoff_base_seconds=0.0,
        http_client=http_client,
    )

    try:
        resp = await client.chat([LLMMessage(role="user", content="Hello!")])
        assert resp.text == "Hi from the circus!"
        assert resp.model == "mlx-community/Llama-3.2-3B-Instruct-4bit"
        assert resp.usage is not None
        assert resp.usage.total_tokens == 17
    finally:
        await http_client.aclose()


async def test_openai_compat_retries_transient_errors_then_succeeds() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(429, text="rate limited")
        if attempts == 2:
            return httpx.Response(503, text="overloaded")
        return httpx.Response(
            200,
            json={
                "model": "local-model",
                "choices": [{"message": {"content": "Recovered!"}}],
            },
        )

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = OpenAICompatClient(
        base_url="http://llm.local:8080/v1",
        model="local-model",
        max_retries=2,
        backoff_base_seconds=0.0,
        http_client=http_client,
    )

    try:
        resp = await client.chat([LLMMessage(role="user", content="Ping")])
        assert resp.text == "Recovered!"
        assert attempts == 3
    finally:
        await http_client.aclose()


async def test_openai_compat_fails_fast_on_400() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(400, text="bad model name")

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = OpenAICompatClient(
        base_url="http://llm.local:8080/v1",
        model="unknown",
        max_retries=3,
        backoff_base_seconds=0.0,
        http_client=http_client,
    )

    try:
        with pytest.raises(LLMError, match="HTTP 400") as exc_info:
            await client.chat([LLMMessage(role="user", content="Hello")])
        assert exc_info.value.retryable is False
        assert attempts == 1
    finally:
        await http_client.aclose()


async def test_openai_compat_retries_timeout_and_raises() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("timed out")

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = OpenAICompatClient(
        base_url="http://llm.local:8080/v1",
        model="default",
        max_retries=1,
        backoff_base_seconds=0.0,
        http_client=http_client,
    )

    try:
        with pytest.raises(LLMError, match="Network error") as exc_info:
            await client.chat([LLMMessage(role="user", content="Hello")])
        assert exc_info.value.retryable is True
        assert attempts == 2
    finally:
        await http_client.aclose()


async def test_openai_compat_check_connection_success() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "qwen2.5-7b-instruct"}]})
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(
                200,
                json={
                    "model": "qwen2.5-7b-instruct",
                    "choices": [{"message": {"content": "Welcome to the Digital Circus!"}}],
                },
            )
        return httpx.Response(404)

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = OpenAICompatClient(
        base_url="http://llm.local:8080/v1",
        model="qwen2.5-7b-instruct",
        backoff_base_seconds=0.0,
        http_client=http_client,
    )

    try:
        diag = await client.check_connection()
        assert diag["ok"] is True
        assert diag["available_models"] == ["qwen2.5-7b-instruct"]
        assert diag["sample_reply"] == "Welcome to the Digital Circus!"
    finally:
        await http_client.aclose()


async def test_mock_llm_client_returns_context_aware_portuguese_and_rotating_lines() -> None:
    mock = MockLLMClient(simulated_delay_seconds=0.0)

    r1 = await mock.chat(
        [LLMMessage(role="user", content="[Jax]: Achei uma porta de saída!")],
        npc_id="pomni",
    )
    r2 = await mock.chat(
        [LLMMessage(role="user", content="[Jax]: Brincadeirinha!")],
        npc_id="pomni",
    )
    r3 = await mock.chat(
        [LLMMessage(role="user", content="[Pomni]: Por que você fez essa pegadinha?")],
        npc_id="jax",
    )
    r4 = await mock.chat(
        [LLMMessage(role="user", content="[User]: Hi!")],
        npc_id="ragatha",
    )

    assert "porta de saída" in r1.text.lower()
    assert r2.text != r1.text
    assert r3.model == "mock-digital-circus-v1"
    assert "galinha de borracha" in r3.text.lower() or "confete" in r3.text.lower()
    assert len(r4.text) > 0


async def test_mock_llm_client_avoids_calming_crutches_and_uses_sharp_tones() -> None:
    mock = MockLLMClient(simulated_delay_seconds=0.0)

    pomni_prompts = [
        "[Jax]: Vamos numa aventura do Caine!",
        "[Jax]: Pegadinha pra você!",
        "[Jax]: E aí?",
        "[Jax]: Olha isso!",
        "[Jax]: Haha!",
        "[Jax]: Que cara é essa?",
        "[Jax]: Vai chorar?",
        "[Jax]: Relaxa!",
    ]
    pomni_replies = [
        (await mock.chat([LLMMessage(role="user", content=msg)], npc_id="pomni")).text
        for msg in pomni_prompts
    ]
    assert all(
        "calma" not in reply.lower() and "respira fundo" not in reply.lower()
        for reply in pomni_replies
    )
    assert any("cala a boca" in reply.lower() for reply in pomni_replies)

    jax_replies = [
        (await mock.chat([LLMMessage(role="user", content=msg)], npc_id="jax")).text
        for msg in ("[Pomni]: Para com isso!", "[Pomni]: Que saco!", "[Pomni]: Me deixa em paz!")
    ]
    assert all("calma lá" not in reply.lower() for reply in jax_replies)
    assert len(set(jax_replies)) == 3


async def test_mock_llm_client_handles_portuguese_reflection_and_avoids_duplicates() -> None:
    mock = MockLLMClient(simulated_delay_seconds=0.0)
    reflection_system = LLMMessage(
        role="system",
        content=(
            "Você está atualizando o diário de memórias pessoal de Pomni usando tópicos simples."
        ),
    )

    first = await mock.chat(
        [
            reflection_system,
            LLMMessage(
                role="user",
                content=(
                    "Memórias Já Existentes:\n(nenhuma ainda)\n\n"
                    "Conversa Recente:\n[Jax]: Prova o cupcake digital!"
                ),
            ),
        ],
        npc_id="pomni",
    )
    first_lines = [line.strip() for line in first.text.splitlines() if line.strip().startswith("-")]
    assert 1 <= len(first_lines) <= 2

    second = await mock.chat(
        [
            reflection_system,
            LLMMessage(
                role="user",
                content=(
                    "Memórias Já Existentes:\n"
                    + "\n".join(first_lines)
                    + "\n\nConversa Recente:\n[Jax]: Cuidado com a xícara voadora!"
                ),
            ),
        ],
        npc_id="pomni",
    )
    second_lines = [
        line.strip() for line in second.text.splitlines() if line.strip().startswith("-")
    ]
    assert 1 <= len(second_lines) <= 2
    assert set(first_lines).isdisjoint(set(second_lines))


async def test_mock_llm_client_ragatha_replies_swears_and_reflection() -> None:
    mock = MockLLMClient(simulated_delay_seconds=0.0)

    # Warm greeting to user (mentions Pomni and Jax)
    greeting = await mock.chat(
        [LLMMessage(role="user", content="[Visitante]: Oi Ragatha!")],
        npc_id="ragatha",
    )
    assert "pomni" in greeting.text.lower()
    assert "jax" in greeting.text.lower()

    # Provoked by Jax's prank -> defends Pomni and slips a bleepable swear word!
    prank_reply = await mock.chat(
        [LLMMessage(role="user", content="[Jax]: Olha essa pegadinha de centopeia!")],
        npc_id="ragatha",
    )
    assert "pomni" in prank_reply.text.lower()
    assert "odeio" in prank_reply.text.lower()
    assert len(find_swear_spans(prank_reply.text)) >= 1

    # Direct Jax provocation (when npc_id=None, resolved via system prompt!)
    jax_reply = await mock.chat(
        [
            LLMMessage(
                role="system",
                content=(
                    "Você é Ragatha (A Boneca de Pano Protetora). "
                    "Relacionamentos:\n- pomni: protegida\n- jax: inimigo"
                ),
            ),
            LLMMessage(role="user", content="[Jax]: Ah, para de ser chata!"),
        ],
    )
    assert "pomni" in jax_reply.text.lower()
    assert len(find_swear_spans(jax_reply.text)) >= 1

    # Caring support for Pomni
    pomni_reply = await mock.chat(
        [LLMMessage(role="user", content="[Pomni]: Não aguento mais esse lugar!")],
        npc_id="ragatha",
    )
    assert "pomni" in pomni_reply.text.lower()
    assert "junta" in pomni_reply.text.lower()

    # Ragatha reflection extracts Ragatha-specific pt-BR memories and avoids duplicates
    reflection_system = LLMMessage(
        role="system",
        content=(
            "Você está atualizando o diário de memórias pessoal de Ragatha usando tópicos simples."
        ),
    )
    ref1 = await mock.chat(
        [
            reflection_system,
            LLMMessage(
                role="user",
                content=(
                    "Memórias Já Existentes:\n(nenhuma ainda)\n\n"
                    "Conversa Recente:\n[Jax]: Joguei uma centopeia na mesa!"
                ),
            ),
        ],
        npc_id="ragatha",
    )
    ref1_lines = [line.strip() for line in ref1.text.splitlines() if line.strip().startswith("-")]
    assert 1 <= len(ref1_lines) <= 2
    assert any("jax" in line.lower() or "pomni" in line.lower() for line in ref1_lines)

    ref2 = await mock.chat(
        [
            reflection_system,
            LLMMessage(
                role="user",
                content=(
                    "Memórias Já Existentes:\n"
                    + "\n".join(ref1_lines)
                    + "\n\nConversa Recente:\n[Pomni]: Obrigada pelo cupcake!"
                ),
            ),
        ],
        npc_id="ragatha",
    )
    ref2_lines = [line.strip() for line in ref2.text.splitlines() if line.strip().startswith("-")]
    assert 1 <= len(ref2_lines) <= 2
    assert set(ref1_lines).isdisjoint(set(ref2_lines))


async def test_mock_llm_client_supports_caine_kinger_gangle_and_zooble_replies_and_reflection(
) -> None:
    mock = MockLLMClient(simulated_delay_seconds=0.0)

    caine_reply = await mock.chat(
        [
            LLMMessage(role="system", content="Você é Caine (O Mestre de Cerimônias Maluco)."),
            LLMMessage(role="user", content="[Jax]: Que porra de aventura é essa?!"),
        ],
    )
    assert "palavrões" in caine_reply.text.lower()
    assert len(find_swear_spans(caine_reply.text)) == 0

    kinger_reply = await mock.chat(
        [
            LLMMessage(role="system", content="Você é Kinger (O Rei de Xadrez Excêntrico)."),
            LLMMessage(role="user", content="[Pomni]: Cadê sua coleção de insetos?"),
        ],
    )
    assert "inseto" in kinger_reply.text.lower() or "besouro" in kinger_reply.text.lower()

    gangle_reply = await mock.chat(
        [
            LLMMessage(role="system", content="Você é Gangle (A Garota das Máscaras e Fitas)."),
            LLMMessage(role="user", content="[Zooble]: Sua máscara tá inteira hoje?"),
        ],
    )
    assert "máscara" in gangle_reply.text.lower()

    zooble_reply = await mock.chat(
        [
            LLMMessage(role="system", content="Você é Zooble (A Rebelde Desmontável e Irônica)."),
            LLMMessage(role="user", content="[Caine]: Venha participar da minha aventura!"),
        ],
    )
    assert "caine" in zooble_reply.text.lower()
    assert len(find_swear_spans(zooble_reply.text)) >= 1

    for npc_id, sample_convo in (
        ("caine", "[Zooble]: Não vou nessa aventura!"),
        ("kinger", "[Pomni]: Que besouro brilhante!"),
        ("gangle", "[Zooble]: Adorei seu mangá!"),
        ("zooble", "[Jax]: Quebrei a máscara da Gangle!"),
    ):
        ref = await mock.chat(
            [
                LLMMessage(
                    role="system",
                    content=(
                        f"Você está atualizando o diário de memórias pessoal de {npc_id.title()} "
                        "usando tópicos simples."
                    ),
                ),
                LLMMessage(
                    role="user",
                    content=(
                        "Memórias Já Existentes:\n(nenhuma ainda)\n\n"
                        f"Conversa Recente:\n{sample_convo}"
                    ),
                ),
            ],
            npc_id=npc_id,
        )
        lines = [line.strip() for line in ref.text.splitlines() if line.strip().startswith("-")]
        assert 1 <= len(lines) <= 2
