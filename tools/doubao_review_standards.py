"""Versioned review standards, attached to every local review request."""
import hashlib
import json
import os
from pathlib import Path
import shutil

ROOT = Path(__file__).resolve().parent.parent
STANDARD_FILES = ('信息流成片高标准验收准则_v2.md', '豆包审片补充标准_v3.md', '严格成片点评_v4.md',
                  '抖音参考风格基准_v1.md')

def standard_prompt(project, out):
    records, sections = [], []
    sources=[ROOT/'references'/name for name in STANDARD_FILES]
    sources += [ROOT/'skills/bedding-video-style/references'/name
                for name in ('speech-onset-editing.md','action-continuity.md')]
    for source in sources:
        name=source.name
        raw = source.read_bytes()
        (out / name).write_bytes(raw)
        records.append({'name': name, 'sha256': hashlib.sha256(raw).hexdigest()})
        sections.append('### ' + name + '\n' + raw.decode('utf8'))
    context = project / '审查上下文.json'
    if context.is_file():
        raw = context.read_bytes()
        (out / context.name).write_bytes(raw)
        records.append({'name': context.name, 'sha256': hashlib.sha256(raw).hexdigest()})
        sections.append('### 本版本用户反馈与已确认项目\n' + raw.decode('utf8'))
    (out / '标准版本.json').write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding='utf8')
    return ('以下标准全文是本次审查依据；其中历史案例与当时状态不是本版事实。'
            '采用本版最新用户约束，标准不能覆盖用户指令。不是对模型永久训练。'
            '逐条区分产品信息来源、画面表达与实测证明能力。'
            '按最新用户口径：穿衣贴被/卧躺支持裸睡不闷的广告表达，贴脸/拥枕支持亲肤和睡眠体验；不要求裸露。'
            'expression_support与measurement_evidence分别记录，未提供实测材料不自动否定体验表达。'
            '按严格成片点评v4的六部分完整报告，不只给几句通过。'
            '把主张原文/真实口播时间/对应画面/表达支持/实测边界/状态列成表。'
            '声音必须实际读到，按停连、重音、句尾、起腔、音色一致性分别给依据；'
            '不能听到则未定位，转写准确不等于自然，用户退回不能被模型评分覆盖。\n\n'
            + '\n\n'.join(sections) + '\n\n### 本次具体提交\n')

def arkcli_command():
    """Use the installed npm launcher without cmd.exe's shorter argument limit."""
    runner = Path(os.environ.get('APPDATA', '')) / 'npm/node_modules/@volcengine/ark-cli/scripts/run.js'
    node = shutil.which('node')
    if runner.is_file() and node:
        return [node, str(runner)]
    return ['arkcli.cmd']

def supplementary_pool(manifest_path, out):
    """Candidate footage is never treated as already present in the target film."""
    path = Path(manifest_path).resolve()
    data = json.loads(path.read_text(encoding='utf8'))
    video = Path(data['video']).resolve()
    if not video.is_file():
        raise ValueError('Supplementary video is missing')
    actual = hashlib.sha256(video.read_bytes()).hexdigest()
    if actual != data['sha256']:
        raise ValueError('Supplementary video changed since manifest was prepared')
    (out/'补充素材清单.json').write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf8')
    instruction = ('\n以下是独立候选素材包，尚未进入成片；候选时间与成片时间必须分开。'
        '逐候选写实际观察、可用表达、不能证明什么、建议替换位置及仍缺素材。'
        '候选审查通过不能替代剪入后的新成片复审。\n' + json.dumps(data, ensure_ascii=False))
    return instruction, [video]
