import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import eval as eval_mod


def test_eval_runner_on_sample_with_scanned_and_unanswerable_cases(tmp_path):
    sample_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "eval_sample.json"))
    report = eval_mod.run_evaluation(sample_path, use_mock=True)

    assert report["total_cases"] == 6
    assert report["ocr_stats"]["total_pages"] == 2
    assert report["ocr_stats"]["ocr_pages"] == 1
    assert report["retrieval_hit_rate"] == 1.0
    assert report["citation_correctness"] == 1.0
    assert report["overall_accuracy"] == 1.0
    assert report["accuracy_per_label"]["Supported"]["accuracy"] == 1.0
    assert report["accuracy_per_label"]["Contradicted"]["accuracy"] == 1.0
    assert report["accuracy_per_label"]["Not found"]["accuracy"] == 1.0
    assert report["accuracy_per_label"]["Not found in your documents"]["accuracy"] == 1.0
    assert report["response_time_s"]["mean"] >= 0.0

    # Also test JSONL dataset loading
    jsonl_path = tmp_path / "cases.jsonl"
    with open(sample_path, "r", encoding="utf-8") as f:
        sample_data = json.load(f)
    jsonl_path.write_text("\n".join(json.dumps(c) for c in sample_data["cases"]), encoding="utf-8")
    loaded = eval_mod.load_dataset(str(jsonl_path))
    assert len(loaded["cases"]) == 6
