"""Run one of the two pretrained models on exactly the pairs stored in inputs.json."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
from importlib.metadata import version

from prepare_kaidao_candidates import OUT, ROOT, save

QWEN = "Qwen/Qwen3-Reranker-0.6B"
QWEN_SHA = "27cd75a405b9c1b46b59abfd88aaa209e6fed2a1972cde9b70e7659537c5e65b"
INSTRUCTION = "Identify the geographical feature most likely to represent the historical railway station described in the query."


def qwen_ranker():
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    path = ROOT / "data/raw/qwen3-reranker-0.6b"
    with (path / "model.safetensors").open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != QWEN_SHA:
            raise ValueError("The Qwen checkpoint differs from its published checksum")
    tokenizer = AutoTokenizer.from_pretrained(path, padding_side="left", local_files_only=True)
    model = AutoModelForCausalLM.from_pretrained(path, torch_dtype=torch.float32, local_files_only=True).eval()
    tokens = tokenizer.convert_tokens_to_ids(["no", "yes"])
    system = ('<|im_start|>system\nJudge whether the Document meets the requirements based on the Query '
              'and the Instruct provided. Note that the answer can only be "yes" or "no".<|im_end|>\n<|im_start|>user\n')
    suffix = "<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"

    @torch.inference_mode()
    def score(query, texts):
        prefix_ids = tokenizer.encode(system, add_special_tokens=False)
        suffix_ids = tokenizer.encode(suffix, add_special_tokens=False)
        docs = [f"<Instruct>: {INSTRUCTION}\n<Query>: {query}\n<Document>: {text}" for text in texts]
        encoded = tokenizer(docs, add_special_tokens=False, return_attention_mask=False)
        full = [prefix_ids + ids + suffix_ids for ids in encoded["input_ids"]]
        inputs = tokenizer.pad({"input_ids": full}, padding=True, return_tensors="pt")
        logits = model(**inputs, logits_to_keep=1).logits[:, -1, tokens]
        return logits.softmax(dim=-1)[:, 1].tolist()

    return score


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=("mgeo", "qwen"))
    parser.add_argument("--output-dir", type=Path, default=OUT, help="Directory containing the shared inputs.json")
    args = parser.parse_args()
    key, output_dir = args.model, args.output_dir
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    import torch
    torch.set_num_threads(4)
    if key == "mgeo":
        from run_mgeo_pilot import MODEL, WEIGHT_SHA256, load_ranker
        ranker = load_ranker()
        def score(query, texts):
            return ranker({"source_sentence": [query], "sentences_to_compare": texts})["scores"]
        meta = dict(model=MODEL, weights_sha256=WEIGHT_SHA256, modelscope=version("modelscope"))
    else:
        score = qwen_ranker()
        meta = dict(model=QWEN, weights_sha256=QWEN_SHA, instruction=INSTRUCTION)
    raw = (output_dir / "inputs.json").read_bytes()
    results = {}
    for s in json.loads(raw)["stations"]:
        candidates = s["candidates"]
        scores = []
        for start in range(0, len(candidates), 8):
            scores.extend(score(s["query"], [c["text"] for c in candidates[start:start+8]]))
        if len(scores) != len(candidates) or not all(math.isfinite(v) for v in scores):
            raise ValueError(f"Invalid model output for {s['id']}")
        ranked = sorted((dict(id=c["id"], name=c["name"], score=float(v)) for c, v in zip(candidates, scores, strict=True)),
                        key=lambda c: (-c["score"], c["id"]))
        results[s["id"]] = ranked
        print(s["name"], [(r["name"], round(r["score"], 4)) for r in ranked])
    save(output_dir / (key + ".json"), dict(**meta, device="cpu", torch=version("torch"), transformers=version("transformers"),
                                     inputs_sha256=hashlib.sha256(raw).hexdigest(), rankings=results))


if __name__ == "__main__":
    main()
