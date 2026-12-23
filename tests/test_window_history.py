from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins" / "ogmi"))


THREAD = "12345678-1234-1234-aaa0-000000000000"


def message(role, text, at="", **options):
    part = "output_text" if role == "assistant" else "input_text"
    payload = dict(type="message", role=role, content=[dict(type=part, text=text)])
    if role == "assistant":
        payload["phase"] = "final_answer"
    return dict(type="response_item", payload={**payload, **options}, timestamp=at)
