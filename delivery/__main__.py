"""Command-line entry points for the local delivery project."""

import argparse
from contextlib import closing
from datetime import timedelta
import hashlib
import json
from pathlib import Path

from delivery.api import serve
from delivery.model import train
from delivery.report import render
from delivery.storage import connect, db_time, migrate, parse_time
from delivery.synthetic import START, WEEKS, seed_orders


def require_synthetic(connection):
    row = connection.execute(
        "SELECT value FROM dataset_metadata WHERE key = 'data_source'"
    ).fetchone()
    if row is None or row["value"] != "synthetic":
        raise ValueError("Use a separate output folder for the synthetic demonstration.")


def register(connection, artifact):
    reproducible = {key: value for key, value in artifact.items() if key != "trained_at"}
    digest = hashlib.sha256(json.dumps(reproducible, sort_keys=True).encode()).hexdigest()
    version = digest[:16]
    with connection:
        connection.execute(
            "INSERT OR IGNORE INTO model_versions VALUES (?, ?)",
            (version, json.dumps({**artifact, "model_version": version})),
        )
    saved = connection.execute(
        "SELECT artifact_json FROM model_versions WHERE model_version = ?", (version,)
    ).fetchone()
    return json.loads(saved["artifact_json"])


def demo(folder, seed):
    folder.mkdir(parents=True, exist_ok=True)
    database = folder / f"demo-{seed}.sqlite"
    with closing(connect(database)) as connection:
        migrate(connection)
        if connection.execute(
            "SELECT 1 FROM orders WHERE order_id NOT GLOB ? LIMIT 1", (f"demo-{seed}-*",)
        ).fetchone():
            raise ValueError("Use a separate output folder for the synthetic demonstration.")
        seed_orders(connection, seed)
        boundaries = [db_time(START + timedelta(weeks=week)) for week in (0, 4, 6, WEEKS)]
        cutoff = db_time(START + timedelta(weeks=WEEKS, days=1))
        with connection:
            connection.execute("BEGIN")
            require_synthetic(connection)
            artifact = train(connection, *boundaries, cutoff, f"synthetic:{seed}")
            report = render(connection, boundaries[0], boundaries[-1], artifact)
        artifact = register(connection, artifact)
    (folder / "report.md").write_text(report, encoding="utf-8")
    (folder / "model.json").write_text(json.dumps(artifact, indent=2) + "\n", encoding="utf-8")
    print(f"Database: {database}\nReport: {folder / 'report.md'}\nModel version: {artifact['model_version']}")


def main():
    parser = argparse.ArgumentParser(prog="python -m delivery")
    commands = parser.add_subparsers(dest="command", required=True)
    example = commands.add_parser("demo", help="Build the seeded analyst demonstration")
    example.add_argument("--output", type=Path, default=Path("output"))
    example.add_argument("--seed", type=int, default=42)
    init = commands.add_parser("init", help="Initialize a database")
    init.add_argument("database", type=Path)
    training = commands.add_parser("train", help="Train and register a model for ingested orders")
    training.add_argument("database", type=Path)
    for option in ("start", "train-end", "validation-end", "test-end", "outcome-cutoff"):
        training.add_argument(f"--{option}", required=True)
    training.add_argument("--data-version", required=True)
    api = commands.add_parser("serve", help="Start the local JSON API")
    api.add_argument("database", type=Path)
    api.add_argument("--model-version")
    api.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    try:
        if args.command == "demo":
            demo(args.output, args.seed)
            return
        if args.command != "init" and not args.database.is_file():
            parser.error("Database file does not exist. Run init or demo first.")
        if args.command == "serve":
            with closing(connect(args.database)) as connection:
                migrate(connection)
            serve(args.database, args.model_version, "127.0.0.1", args.port)
            return
        with closing(connect(args.database)) as connection:
            migrate(connection)
            if args.command == "train":
                boundaries = [parse_time(value) for value in (
                    args.start, args.train_end, args.validation_end, args.test_end, args.outcome_cutoff
                )]
                print(json.dumps(register(connection, train(connection, *boundaries, args.data_version)), indent=2))
    except ValueError as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
