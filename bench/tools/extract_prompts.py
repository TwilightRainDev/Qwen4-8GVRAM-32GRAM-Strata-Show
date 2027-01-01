"""从固定版本的 Six-Modes 和 HumanEval 文件提取题面；不联网，不执行上游代码。"""
import argparse
import ast
import gzip
import hashlib
import json
from pathlib import Path


RUNNER_SHA = '51472eb002ebd1034e10842034e123c96f6e5057cd852c31f6615add4f35125a'
DATA_SHA = 'b796127e635a67f93fb35c04f4cb03cf06f38c8072ee7cee8833d7bee06979ef'


def checked(path, expected):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != expected:
        raise SystemExit(f'{path} 的 SHA-256 不匹配，请下载题库链接中的原始文件，不要转换换行。')
    return data


def extract(runner, dataset):
    tree = ast.parse(checked(runner, RUNNER_SHA).decode('utf-8'))
    fields = {node.targets[0].id: node.value for node in ast.walk(tree)
              if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)}
    # 热身题直接写在 run_chat 的第三个位置参数里。
    warmup = ast.literal_eval(fields['t0_res'].args[2])[0]['content']
    lines = gzip.decompress(checked(dataset, DATA_SHA)).splitlines()
    task = next(t for t in map(json.loads, lines) if t['task_id'] == 'HumanEval/0')
    return {
        'warmup.txt': warmup,
        'code.txt': ast.literal_eval(fields['prompt_code']),
        'prose.txt': ast.literal_eval(fields['prompt_prose']),
        'humaneval-0.txt': task['prompt'],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runner', type=Path)
    parser.add_argument('dataset', type=Path)
    parser.add_argument('--out', type=Path, default=Path(__file__).resolve().parents[1] / 'tmp/upstream')
    args = parser.parse_args()
    prompts = extract(args.runner, args.dataset)
    args.out.mkdir(parents=True, exist_ok=True)
    for name, text in prompts.items():
        path = args.out / name
        data = text.encode('utf-8')
        if not path.exists():
            with path.open('xb') as f:
                f.write(data)
        elif path.read_bytes() != data:
            raise SystemExit(f'{path} 已存在且内容不同，未覆盖。请另选 --out。')
        print(hashlib.sha256(data).hexdigest(), path)


if __name__ == '__main__':
    main()
