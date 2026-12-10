"""User-facing workflow caveats should not expose internal fact keys."""
import asyncio
from pathlib import Path

from app.clock import CLASSROOM_NOW
from app.infrastructure.config import Settings
from app.infrastructure.dependencies import AppDependencies
from app.infrastructure.errors import ModelExecutionError
from app.infrastructure.tracing import Tracer
from app.repository import OpportunityRepository
from app.schemas import DiscoveryRequest, SearchConstraints, UserProfile
from app.understanding.request_reading import fallback_read_request
from app.workflow import _humanize_unknowns, discover


def test_unknown_field_names_become_clear_arabic_caveats():
    messages = _humanize_unknowns(["required_skills", "fee_sar", "field_not_mapped"])
    assert len(messages) == 3
    assert all(message.strip() for message in messages)
    assert all("required_skills" not in message and "fee_sar" not in message for message in messages)
    assert any("المهارات" in message for message in messages)


def test_offline_end_to_end_request_never_recommends_src_0200():
    class NoKeyModel:
        called = False

        def complete(self, *_args, **_kwargs):
            self.called = True
            raise ModelExecutionError("offline model stub")

    data_dir = Path(__file__).resolve().parents[2] / "data"
    settings = Settings(_env_file=None, data_dir=data_dir, openrouter_api_key="", model="")
    model = NoKeyModel()
    deps = AppDependencies(settings=settings, repository=OpportunityRepository(data_dir),
        tracer=Tracer(""), now=CLASSROOM_NOW, extras={"model_client": model})
    request = DiscoveryRequest(query="فرص صحية في أبها أو عن بعد",
        profile=UserProfile(interests=[], skills=[]), constraints=SearchConstraints())
    response = asyncio.run(discover(request, deps))
    assert response.status.value == "ok" and response.recommendations
    assert not model.called
    assert all(rec.opportunity_id != "OPP-E1B7B8407C57" for rec in response.recommendations)


def test_deterministic_fallback_separates_topic_from_an_or_location_phrase():
    data_dir = Path(__file__).resolve().parents[2] / "data"
    filters = fallback_read_request("فرص صحية في أبها أو عن بعد", UserProfile(),
        SearchConstraints(), data_dir)
    assert filters.topic == "صحية"
    assert filters.cities == ["أبها"]
    assert filters.delivery_modes == []
