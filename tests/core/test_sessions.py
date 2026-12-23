import sqlite3
from contextlib import closing

import pytest
from pydantic import TypeAdapter

from researchos.contracts import Answer
from researchos.core.config import Settings
from researchos.core.events import Stop
from researchos.core.execution import Execution
from researchos.core.providers.base import usage
from researchos.core.sessions import Session, initialize


def test_model_checkpoint_redacts_prompt_and_preserves_usage(tmp_path):
    settings = Settings(database=tmp_path / "session.db")
    initialize(settings.database)

    def generate():
        usage.set((27, 8))
        return Answer(markdown="Sample result")

    with closing(sqlite3.connect(settings.database)) as con:
        session = Session(con, "s1")
        session.begin()
        runner = Execution(session, settings)
        inputs = {"prompt": "private text"}
        result = runner.invoke(None, inputs, TypeAdapter(Answer), generate)
        session.load()
        assert (session.events[0].input_tokens, session.events[0].output_tokens) == (27, 8)
        assert "private text" not in "".join(con.iterdump())
        replay = Execution(session, settings)
        assert replay.invoke(None, inputs, TypeAdapter(Answer), pytest.fail) == result
        assert session.events[0].outcome == "ok"
        with pytest.raises(Stop, match="sequence"):
            Execution(session, settings).complete()
