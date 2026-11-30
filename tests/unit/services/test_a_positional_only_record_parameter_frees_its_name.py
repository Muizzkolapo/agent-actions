"""A tool whose record parameter is positional-only can take an `args` entry of that name
through **kwargs, as the call passes the record by position."""

from agent_actions.services import preflight_service


def _tool(data, /, **extra):
    return data


def test_the_name_of_a_positional_only_record_parameter_is_not_refused(monkeypatch):
    monkeypatch.setattr(preflight_service, "get_udf_metadata", lambda impl: {"function": _tool})

    assert preflight_service._tool_args_problem("a", "t", {"data": 1}) is None


def test_the_name_of_an_ordinary_record_parameter_is_refused(monkeypatch):
    def tool(data, **extra):
        return data

    monkeypatch.setattr(preflight_service, "get_udf_metadata", lambda impl: {"function": tool})

    assert "args names 'data'" in preflight_service._tool_args_problem("a", "t", {"data": 1})


def test_a_required_positional_only_parameter_after_the_record_is_named_as_such(monkeypatch):
    def tool(data, limit, /):
        return data

    monkeypatch.setattr(preflight_service, "get_udf_metadata", lambda impl: {"function": tool})

    for args in ({}, {"limit": 1}):
        problem = preflight_service._tool_args_problem("a", "t", args)
        assert "has the positional-only parameter 'limit', which args cannot give" in problem
