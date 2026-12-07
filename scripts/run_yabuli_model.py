"""Evaluate fixed station candidates; call DeepSeek only when invoked with --run."""
import argparse
import json
import os
from pathlib import Path
from urllib.request import Request, urlopen
from datetime import datetime, timezone

OUT = Path(__file__).resolve().parents[1] / 'outputs/yabuli_zhishan'
PROMPT = ('判断每条记录的1985年站址，仅使用所附史料与候选。km是各自线路的累计里程，'
          '同名不证明原址，洞口不等于站中心。严禁生成坐标。依据足以优先核查某候选时返回其id，'
          '否则candidate_id为null。输出JSON对象，results数组逐条含row、candidate_id、reason。'
          '结果只用于人工复核。')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true')
    args = parser.parse_args()
    rows = json.loads((OUT/'model_input.json').read_text())
    body = dict(model='deepseek-flash', messages=[
        dict(role='system',content=PROMPT),
        dict(role='user',content=json.dumps(rows,ensure_ascii=False))],
        response_format={'type':'json_object'})
    if not args.run:
        print(f'预检通过：{len(rows)}条线路记录，{len({r["name"] for r in rows})}站。')
        return
    key = os.environ.get('DEEPSEEK_API_KEY')
    if not key:
        parser.exit(2,'缺少本机环境变量 DEEPSEEK_API_KEY。\n')
    req = Request('https://api.deepseek.com/chat/completions',data=json.dumps(body).encode(),
                  headers={'Authorization':'Bearer '+key,'Content-Type':'application/json'})
    with urlopen(req, timeout=180) as response:
        raw = json.load(response)
    stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    log=OUT/f'deepseek_{stamp}.json'
    log.write_text(json.dumps(dict(request=body,response=raw),ensure_ascii=False,indent=2))
    results = json.loads(raw['choices'][0]['message']['content'])['results']
    allowed = {r['row']:{None,*(c['id'] for c in r['candidates'])} for r in rows}
    if (len(results)!=len(rows) or {v['row'] for v in results}!=set(allowed)
            or any(v['candidate_id'] not in allowed[v['row']] or not v.get('reason') for v in results)):
        raise ValueError(f'模型输出与固定候选不符，原始返回已保存至 {log}')
    print(log)


if __name__=='__main__':
    main()
