from agent_actions import udf_tool


@udf_tool()
def load_case(data: dict, **kwargs) -> dict:
    source = data["source"]
    return {
        "question": source["question"],
        "text": source["text"],
        "expected_answer": source["expected_answer"],
    }
