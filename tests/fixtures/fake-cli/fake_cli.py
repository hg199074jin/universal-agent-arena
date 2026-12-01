#!/usr/bin/env python3
import argparse
import json
import os
import time
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", default="ok")
    args = parser.parse_args()
    if args.mode == "sleep":
        time.sleep(30)
    if args.mode == "large":
        print("x" * 150_000)
    if args.mode == "waiting":
        print(json.dumps({"status": "WAITING", "response": "approval required"}))
        return 0
    if args.mode == "nonzero":
        print(json.dumps({"status": "SUCCESS", "response": "partial"}))
        return 7
    print(json.dumps({"status": "SUCCESS", "response": "ok"}))


if __name__ == "__main__":
    raise SystemExit(main())
