#!/usr/bin/env python3
import argparse
import json
import os

from dotenv import load_dotenv

from app.agent_factory import run_factory


def _json_dump(data):
    return json.dumps(data, ensure_ascii=False, indent=2)


def main():
    load_dotenv()

    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "OPENAI_API_KEY не найден. Создай .env на основе .env.example и укажи ключ."
        )

    parser = argparse.ArgumentParser(
        description="LangGraph-фабрика агентов: PM + динамическая команда"
    )
    parser.add_argument("task", nargs="?", help="Задача для PM")
    parser.add_argument(
        "--model",
        default=os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
        help="OpenAI model name",
    )
    parser.add_argument(
        "--max-iterations",
        type=int,
        default=int(os.getenv("MAX_PM_ITERATIONS", "4")),
        help="Максимум циклов контроля PM",
    )
    args = parser.parse_args()

    task = args.task
    if not task:
        task = input("Введите задачу для PM: ").strip()

    result = run_factory(task=task, model=args.model, max_iterations=args.max_iterations)

    print("\n=== OBJECTIVE ===")
    print(result["objective"])

    print("\n=== TEAM ===")
    for w in result["team_spec"]:
        print(
            f"- {w['worker_id']}: {w['role']} ({w['seniority']}) | "
            f"skills={', '.join(w.get('skills', []))}"
        )

    print("\n=== PM SUMMARY ===")
    print(result["pm_summary"])

    print("\n=== REPORTS ===")
    for r in result["reports"]:
        print(f"- [{r['status']}] {r['worker_id']} -> {r['task_id']}: {r['result']}")

    print("\n=== RAW JSON ===")
    print(_json_dump(result))


if __name__ == "__main__":
    main()
