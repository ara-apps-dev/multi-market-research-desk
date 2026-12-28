"""Standalone read-only CLI for Stage 10 planning and Stage 11A Q&A."""

import argparse
import json
from pathlib import Path
import sys

from analysis.fresh_market import FreshMarket, MarketDataUnavailable, SOURCE
from analysis.local_qwen import LocalOllama, TOPICS, render_answer
from analysis.stage8 import analyze_context, build_diagnostic, run_analysis
from analysis.trade_plan import PlanningInputs, build_trade_plan, structural_targets

ROOT = Path(__file__).resolve().parents[1]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--symbol", default="BTC/USDT")
    parser.add_argument("--fresh", action="store_true", help="Gunakan OHLC publik Kraken yang baru ditutup.")
    parser.add_argument("--asof", help="Cutoff UTC ISO untuk replay riset.")
    parser.add_argument("--inputs", type=Path, help="JSON parameter hipotetis akun dan instrumen.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("plan", help="Cetak rencana hipotetis Stage 10.")
    ask = commands.add_parser("ask", help="Tanya Qwen lokal atau jalankan ringkasan deterministik.")
    ask.add_argument("question", nargs="?")
    ask.add_argument("--model", help="Nama model Qwen lokal yang sudah terpasang.")
    ask.add_argument("--baseline", action="store_true", help="Jalankan ringkasan tanpa model.")
    ask.add_argument("--port", type=int, default=11434)
    ask.add_argument("--timeout", type=int, default=60)
    args = parser.parse_args(argv)
    if args.command == "ask" and bool(args.model) == args.baseline:
        parser.error("Pilih tepat satu: --model atau --baseline.")
    if args.fresh and args.asof is not None:
        parser.error("--fresh tidak bisa digabung dengan --asof; gunakan replay lokal untuk cutoff historis.")
    try:
        market = FreshMarket() if args.fresh else None
        inputs = None
        if args.inputs:
            raw = json.loads(args.inputs.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("File parameter harus berisi objek JSON.")
            inputs = PlanningInputs.from_mapping(raw)
        agent = (LocalOllama(args.model, port=args.port, timeout=args.timeout)
                 if args.command == "ask" and args.model else None)

        def analyze():
            result = (analyze_context(market.context(args.symbol)) if market else
                      run_analysis(args.data_dir, args.symbol, args.asof))
            review = build_diagnostic(result)["entry_review"]
            targets = (structural_targets(result, review["entry_zone"], review["direction"])
                       if inputs and review["decision"] == "CANDIDATE" else [])
            return review, build_trade_plan(review, inputs, targets)

        if args.command == "plan":
            _, plan = analyze()
            print(json.dumps(plan, indent=2))
            return 0

        def answer(question):
            if len(question) > 1000 or not question.strip():
                raise ValueError("Pertanyaan harus berisi 1–1000 karakter.")
            review, plan = analyze()
            topics = agent.select_topics(question, review, True) if agent else TOPICS
            print(f"Qwen lokal ({agent.model})" if agent else "Ringkasan deterministik (tanpa model)")
            if market:
                print(f"Sumber: {SOURCE} | candle tertutup H1/M15/M5/M1.")
            print(render_answer(review, topics, plan))

        if args.question is not None:
            answer(args.question)
        else:
            print("Tanya zona, pemicu, skip, atau rencana. Ketik keluar untuk selesai.")
            while True:
                try:
                    question = input("BTC> ").strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    break
                if question.lower() in {"keluar", "quit", "exit"}:
                    break
                if question:
                    try:
                        answer(question)
                    except MarketDataUnavailable as exc:
                        print(f"SKIP: data terbaru tidak tersedia ({exc}). Eksekusi order: OFF.", file=sys.stderr)
                    except (ValueError, RuntimeError, OSError) as exc:
                        print(f"Error: {exc}", file=sys.stderr)
        return 0
    except MarketDataUnavailable as exc:
        print(f"SKIP: data terbaru tidak tersedia ({exc}). Eksekusi order: OFF.", file=sys.stderr)
        return 1
    except (RuntimeError, ValueError, OSError, ArithmeticError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
