import argparse
import math
import sys
from pathlib import Path

from researchos.baseline_2.retrieval import DEFAULT_MODEL, DEFAULT_TOP_K, Index
from researchos.baseline_2.runner import run_question
from researchos.evaluation.questions import Question, load_questions
from researchos.evaluation.results import result_files
from researchos.llm.ollama import Generation, Ollama, OllamaError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m researchos.baseline_2",
        description="ResearchOS Baseline 2 · fixed RAG with local Ollama",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--question", help="Single research question")
    source.add_argument("--input", type=Path, help="JSONL file of research questions")
    parser.add_argument("--model", default=Generation.model, help="Exact local Ollama tag")
    parser.add_argument("--temperature", type=float, default=Generation.temperature,
                        help="Sampling temperature")
    parser.add_argument("--max-tokens", type=int, default=Generation.max_tokens,
                        help="Maximum generated tokens per answer")
    parser.add_argument("--timeout", type=float, default=Generation.timeout, help="Seconds per request")
    parser.add_argument("--port", type=int, default=11434, help="Ollama port on 127.0.0.1")
    parser.add_argument("--corpus", type=Path, help="Passage JSONL file (uses bundled corpus if omitted)")
    parser.add_argument("--embedding-model", default=DEFAULT_MODEL, help="Exact local embedding tag")
    parser.add_argument("--top-k", type=int, default=DEFAULT_TOP_K, help="Passages per question")
    args = parser.parse_args(argv)
    if args.top_k <= 0:
        parser.error("--top-k must be positive")
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    if not math.isfinite(args.temperature) or args.temperature < 0:
        parser.error("--temperature must be finite and nonnegative")
    if args.max_tokens <= 0 or not math.isfinite(args.timeout) or args.timeout <= 0:
        parser.error("--max-tokens and --timeout must be positive and finite")
    if args.question is not None and not args.question.strip():
        parser.error("--question cannot be empty")

    config = Generation(args.model, args.temperature, args.max_tokens, args.timeout)
    client = Ollama(config, args.port)
    try:
        if args.input is not None:
            questions = load_questions(args.input)
        else:
            questions = [Question("single", args.question.strip())]
        index = Index(client, args.corpus, args.embedding_model, args.top_k)
        successes = 0
        with result_files(Path("results"), "baseline_2") as (directory, save):
            print(f"Results: {directory}", file=sys.stderr, flush=True)
            for item in questions:
                result = run_question(index, item)
                save(result)
                if result["status"] == "success":
                    successes += 1
                progress = f"{item.id}  {result['status']}  {result['latency_ms']} ms"
                if result["error"]:
                    progress += f"  {result['error']}"
                print(progress, file=sys.stderr, flush=True)
                if args.question is not None and result["answer"]:
                    print(result["answer"])
                    for hit in result["retrieved"]:
                        print(f"[{hit['rank']}] {hit['title']} · {hit['source']}", file=sys.stderr)
    except ValueError as exc:
        parser.error(str(exc))
    except (OSError, OllamaError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"{successes}/{len(questions)} completed", file=sys.stderr)
    return 0 if successes == len(questions) else 1


if __name__ == "__main__":
    raise SystemExit(main())
