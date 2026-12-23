from unittest.mock import Mock

import pytest

from researchos.contracts import Request, Route
from researchos.core.events import Stop
from researchos.core.router import route


@pytest.mark.parametrize("question,mode,expected", [
    ("Find papers on memory", "discover", []),
    ("/research text", "discover", []),
    ("/read P03 method", "read", ["P03"]),
    ("Explain the findings", "read", ["P01"]),
    ("P01 versus P02", "compare", ["P01", "P02"]),
])
def test_local_routing(question, mode, expected):
    classify = Mock()
    plan = route(Request(session_id="one", action="plan", question=question), "P01", classify)
    assert (plan.mode, plan.paper_ids) == (mode, expected)
    classify.assert_not_called()


def test_ambiguous_classification():
    classify = Mock(return_value=Route(mode=None))
    with pytest.raises(Stop) as err:
        route(Request(session_id="one", action="plan", question="Investigate these results"),
              None, classify)
    assert err.value.status == "needs_input"
    classify.assert_called_once()
