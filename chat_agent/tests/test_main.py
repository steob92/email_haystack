import os
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from opentelemetry.sdk.trace import TracerProvider

from main import run_chat
from src.tools import DatabaseContext


class ChatCliTests(unittest.IsolatedAsyncioTestCase):
    async def test_local_chat_runs_the_orchestrator_with_the_selected_index(self):
        model = SimpleNamespace(model_name="local-model")
        agent = SimpleNamespace(run=AsyncMock(return_value=SimpleNamespace(output="The index is ready.")))
        tracer_provider = TracerProvider(shutdown_on_exit=False)
        self.addCleanup(tracer_provider.shutdown)
        with (
            patch.dict(os.environ, {"CHAT_AGENT_PROVIDER": " local "}),
            patch("main.build_model", return_value=model) as build_model,
            patch("main.get_orchestrator", return_value=agent) as get_orchestrator,
        ):
            output = await run_chat("Which fields are indexed?", "work-mail", tracer_provider)

        self.assertEqual(output, "The index is ready.")
        self.assertEqual(build_model.call_args.args[0], "LOCAL")
        get_orchestrator.assert_called_once_with(model)
        agent.run.assert_awaited_once_with(
            "Which fields are indexed?", deps=DatabaseContext(index_name="work-mail"),
        )
