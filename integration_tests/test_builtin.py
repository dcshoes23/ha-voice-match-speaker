"""Run separately from the lightweight unit tests with pytest-homeassistant."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.components import conversation, stt
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import Context
from homeassistant.setup import async_setup_component

DOMAIN = "voice_match_speaker"
SOURCE = "stt.wyoming_test"


@pytest.fixture
async def wyoming(hass, enable_custom_integrations, monkeypatch):
    """Provide a Wyoming entity without requiring a live microphone or server."""
    assert await async_setup_component(hass, "homeassistant", {})
    assert await async_setup_component(hass, "conversation", {})
    assert not set(hass.states.async_entity_ids("conversation")) - {
        conversation.HOME_ASSISTANT_AGENT
    }
    source = SimpleNamespace(
        name="Test Wyoming",
        platform=SimpleNamespace(platform_name="wyoming"),
        available=True,
        async_process_audio_stream=AsyncMock(),
    )
    hass.states.async_set(SOURCE, "idle")
    get_stt = stt.async_get_speech_to_text_entity
    monkeypatch.setattr(
        stt,
        "async_get_speech_to_text_entity",
        lambda ha, entity_id: source if entity_id == SOURCE else get_stt(ha, entity_id),
    )
    return source


@pytest.mark.asyncio
async def test_builtin_only(hass, wyoming):
    """Set up with no external agent and resolve a voice in a local sentence."""
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert flow["type"] == "form", flow
    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], {"source_stt": SOURCE}
    )
    assert result["type"] == "create_entry", result
    entry = result["result"]
    assert entry.data["target_agent"] == conversation.HOME_ASSISTANT_AGENT
    await hass.async_block_till_done()
    assert entry.state == ConfigEntryState.LOADED
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert not set(hass.states.async_entity_ids("conversation")) - {
        conversation.HOME_ASSISTANT_AGENT
    }
    (wrapper_id,) = set(hass.states.async_entity_ids("stt")) - {SOURCE}
    wrapper = stt.async_get_speech_to_text_entity(hass, wrapper_id)
    assert wrapper.available
    automation = {
        "alias": "Check speaker",
        "triggers": [{"trigger": "conversation", "command": "check my voice"}],
        "actions": [
            {
                "action": "voice_match_speaker.lookup",
                "data": {"sentence": "{{ trigger.sentence }}"},
                "response_variable": "result",
            },
            {"set_conversation_response": "{{ result.speaker or 'unknown' }}"},
        ],
    }
    assert await async_setup_component(hass, "automation", {"automation": [automation]})
    await hass.async_block_till_done()
    for tag, expected in [("[alice] ", "alice"), ("", "unknown")]:
        wyoming.async_process_audio_stream.return_value = stt.SpeechResult(
            tag + "check my voice", stt.SpeechResultState.SUCCESS
        )
        speech = await wrapper.async_process_audio_stream(None, None)
        assert speech.text == "check my voice"
        answer = await conversation.async_converse(
            hass, speech.text, None, Context(), language="en", device_id="dot"
        )
        assert answer.response.speech["plain"]["speech"] == expected
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert stt.async_get_speech_to_text_entity(hass, wrapper_id) is None


@pytest.mark.asyncio
async def test_external_agent_still_creates_both_wrappers(hass, wyoming, monkeypatch):
    """Existing external-agent configurations keep their conversation entity."""
    agent_id = "conversation.test_agent"
    agent = SimpleNamespace(
        name="Test agent",
        platform=SimpleNamespace(platform_name="test_agent"),
        supported_languages=["en"],
    )
    hass.states.async_set(agent_id, "idle")
    get_agent = conversation.async_get_agent
    monkeypatch.setattr(
        conversation,
        "async_get_agent",
        lambda ha, target: agent if target == agent_id else get_agent(ha, target),
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": "user"},
        data={"source_stt": SOURCE, "target_agent": agent_id},
    )
    assert result["type"] == "create_entry", result
    entry = result["result"]
    await hass.async_block_till_done()
    assert entry.state == ConfigEntryState.LOADED
    (wrapper_id,) = set(hass.states.async_entity_ids("stt")) - {SOURCE}
    (agent_wrapper_id,) = set(hass.states.async_entity_ids("conversation")) - {
        agent_id,
        conversation.HOME_ASSISTANT_AGENT,
    }
    assert stt.async_get_speech_to_text_entity(hass, wrapper_id).available
    assert get_agent(hass, agent_wrapper_id).available
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert stt.async_get_speech_to_text_entity(hass, wrapper_id) is None
    assert get_agent(hass, agent_wrapper_id) is None
