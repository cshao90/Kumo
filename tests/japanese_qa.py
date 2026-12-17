"""Offline regression set. Review Chinese in context, never score wording by literal equality.
Usage from Desktop: python tests/japanese_qa.py models --cases bill bag
"""
import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'pkg'))
from contextual import Translator, RAW
from download import translation_file, verified

CASES = json.loads(Path(__file__).with_suffix('.json').read_text(encoding='utf-8'))

def evaluate(translator, cases):
    for case in cases:
        notices = []
        start = time.monotonic()
        rows = translator.translate(case['lines'], 'ja', [], case['before'], case['after'],
                                    report=notices.append, target='zh')
        if len(rows) != len(case['lines']) or not all(rows):
            raise RuntimeError('Missing dialogue in ' + case['id'])
        yield dict(**case, result=rows, elapsed=round(time.monotonic()-start, 2),
                   original=sum(RAW in row for row in rows), notices=notices)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('models', type=Path)
    parser.add_argument('--model', choices=['hy','sakura'], default='hy')
    parser.add_argument('--cases', nargs='+', choices=[c['id'] for c in CASES])
    parser.add_argument('--threads', type=int, default=2)
    args = parser.parse_args()
    if args.threads < 1:
        parser.error('Expected a positive thread count')
    filename,_,digest = translation_file(args.model)
    if not verified(args.models / filename, digest):
        parser.error('Missing or invalid ' + filename)
    mt = Translator(args.models, args.threads, mt=args.model)
    try:
        for record in evaluate(mt, [c for c in CASES if not args.cases or c['id'] in args.cases]):
            print(json.dumps(record, ensure_ascii=False), flush=True)
    finally:
        mt.close()

if __name__ == '__main__':
    main()
