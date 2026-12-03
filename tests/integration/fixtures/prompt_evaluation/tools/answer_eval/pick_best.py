from agent_actions import udf_tool

MODELS = {
    "write_answer_1": "gpt-6-luna",
    "write_answer_2": "claude-haiku-5-5",
    "write_answer_3": "gemini-3.8-flash",
}


@udf_tool()
def pick_best(data: dict, **kwargs) -> dict:
    def rules_passed(version: str) -> int:
        outcomes = data[version]["expect"]["outcomes"]
        return sum(outcome["passed"] for outcome in outcomes if not outcome["skipped"])

    best = max(MODELS, key=rules_passed)
    return {"best_model": MODELS[best], "best_answer": data[best]["answer"]}
