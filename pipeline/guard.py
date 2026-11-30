"""
숫자 가드레일: 문장(AI 설명 또는 규칙 기반 요약) 속 숫자를 모두 뽑아 원표 값과 대조
- 금액: '7조 5,537억 원', '−8,470억', '3,296억' → 억 원 단위로 환산
- 비율: '51%', '+4.6%' / 퍼센트포인트: '−6.27%p'
- 연도(2023 등)는 대조 대상에서 제외
원표에 없는 숫자가 하나라도 있으면 '수정 필요'로 표시 → 사람이 확인
"""
import re

NEG = '−-–'                     # 부호로 인정하는 문자(유니코드 마이너스·하이픈·대시)
NC = r'\u2212\-\u2013'            # 정규식 문자 클래스용
MONEY = re.compile(r'([+' + NC + r']?)\s*(?:(\d+(?:\.\d+)?)\s*조(?:\s*(\d[\d,]*)\s*억)?|(\d[\d,]*(?:\.\d+)?)\s*억)')
PP = re.compile(r'([+' + NC + r']?)(\d+(?:\.\d+)?)\s*%p')
PCT = re.compile(r'([+' + NC + r']?)(\d+(?:\.\d+)?)\s*%(?!p)')
COUNT = re.compile(r'(\d+)\s*(건|곳|개사|개)')
TIMES = re.compile(r'(\d+(?:\.\d+)?)\s*배')


def _sign(s):
    return -1 if s and s in NEG else 1


def _dec(s):
    return len(s.split('.')[1]) if '.' in s else 0


def extract(text):
    """문장에서 (원문, 값, 종류, 허용오차)를 뽑음"""
    out, used = [], []
    for m in MONEY.finditer(text):
        sg = _sign(m.group(1))
        if m.group(2):                                   # 'n조 m억' 또는 'n.n조'
            jo = float(m.group(2)); eok = float((m.group(3) or '0').replace(',', ''))
            v = jo * 10000 + eok
            tol = 0.6 if m.group(3) else 0.5 * 10 ** (-max(_dec(m.group(2)), 1)) * 10000 + 0.6   # '2조'처럼 정수 조는 0.1조 정밀도로 간주(1.6조를 2조로 쓰면 오류)
        else:
            v = float(m.group(4).replace(',', '')); tol = max(0.6, 0.5 * 10 ** (-_dec(m.group(4))))
        out.append(dict(raw=m.group(0).strip(), value=sg * v, kind='억', tol=tol)); used.append(m.span())
    for m in PP.finditer(text):
        out.append(dict(raw=m.group(0), value=_sign(m.group(1)) * float(m.group(2)), kind='%p',
                        tol=0.5 * 10 ** (-_dec(m.group(2))) + 1e-9)); used.append(m.span())
    for m in PCT.finditer(text):
        if any(a <= m.start() < b for a, b in used):
            continue
        out.append(dict(raw=m.group(0), value=_sign(m.group(1)) * float(m.group(2)), kind='%',
                        tol=0.5 * 10 ** (-_dec(m.group(2))) + 1e-9))
    for m in TIMES.finditer(text):
        out.append(dict(raw=m.group(0), value=float(m.group(1)), kind='배', tol=0.5 * 10 ** (-_dec(m.group(1))) + 1e-9))
    for m in COUNT.finditer(text):
        out.append(dict(raw=m.group(0), value=float(m.group(1)), kind='개수', tol=0))
    return out


def verify(text, facts):
    """facts: {'억': [...], '%': [...], '%p': [...], '개수': [...]} — 원표에서 계산한 허용 값 목록
    금액·비율은 부호까지 맞아야 하지만, 문장에 부호가 없으면(예: '3,296억 원 늘었습니다') 절댓값으로 대조"""
    nums = extract(text)
    bad = []
    for n in nums:
        pool = facts.get(n['kind'], [])
        explicit = n['raw'].lstrip()[:1] in '+' + NEG
        ok = any(abs((f if explicit else abs(f)) - (n['value'] if explicit else abs(n['value']))) <= n['tol'] for f in pool)
        if not ok:
            bad.append(n['raw'])
    return dict(ok=not bad, checked=len(nums), mismatches=bad)


# ---------- 순위 표현 가드레일 ----------
# 숫자 대조는 '그 숫자가 원표에 있는지'만 본다. 그래서 "가장 큰 변동은 조정 추정치 변동(−1,122억 원)"처럼
# 숫자는 맞지만 순위가 틀린 문장(실제로는 신계약 +7,161억 원이 가장 큼)이 통과했음 → 순위 표현을 원표 순서와 대조
MOVE = [('new', ('신계약',)), ('release', ('상각',)), ('interest', ('이자부리', '이자')), ('adjust', ('조정 추정치', '추정치')),
        ('transfer', ('계약이전', '합병')), ('other', ('손실부담',))]
MOVE_KO = {'new': '신계약 CSM', 'release': 'CSM 상각', 'interest': '이자부리', 'adjust': '조정 추정치 변동',
           'transfer': '계약이전·합병', 'other': '손실부담계약 인식·환입'}
SUPER = re.compile(r'가장\s*(?:큰|크게|많이|많은)')
FACTOR = re.compile(r'요인|가정|해지율|위험률|사업비|물량|손실요소')


def move_order(rec):
    """변동 항목을 절댓값이 큰 순서로: [(키, 값), ...]"""
    return sorted([(k, rec[k]) for k, _ in MOVE if rec.get(k) is not None], key=lambda x: -abs(x[1]))


def rank_claims(text, rec):
    """'가장 큰(크게) …'이 가리키는 변동 항목이 원표에서도 1위인지 확인. 틀린 표현 목록을 돌려줌(없으면 [])
    - 가리키는 항목: 'X이(가) 가장 크게 …'처럼 바로 앞에 주어가 있으면 그 항목, 아니면 '가장 큰 변동은 X'처럼 뒤에 처음 나오는 항목
    - '가장 큰 감소·줄…'이면 음수 항목 중, '가장 큰 증가·늘…'이면 양수 항목 중, 그 밖에는 절댓값 기준
    - 요인별 분해(해지율 가정 등)에 대한 표현이나 항목을 특정할 수 없는 문장은 판단하지 않음 — 틀렸다고 단정할 수 없으면 통과"""
    order = move_order(rec)
    if len(order) < 2:
        return []
    bad = []
    for sent in re.split(r'(?<=[.!?])\s+', text):
        for m in SUPER.finditer(sent):
            tail, pre = sent[m.end():], sent[max(0, m.start() - 30):m.start()]
            subj = [(pre.rfind(w), k) for k, ws in MOVE for w in ws if w in pre and rec.get(k) is not None]
            if subj and re.search(r'[이가은는]\s*$', pre) and not FACTOR.search(pre[max(subj)[0]:]):
                key, head = max(subj)[1], tail[:15]            # 'X이(가) 가장 크게 기여' — 주어가 앞에 있음
            else:
                hits = [(tail.find(w), k) for k, ws in MOVE for w in ws if w in tail and rec.get(k) is not None]
                if not hits:
                    continue
                pos, key = min(hits)
                f = FACTOR.search(tail)
                if f and f.start() < pos:
                    continue
                head = tail[:pos]
            pool = ([x for x in order if x[1] < 0] if re.search(r'감소|줄', head) else
                    [x for x in order if x[1] > 0] if re.search(r'증가|늘|쌓', head) else order)
            if pool and pool[0][0] != key and abs(rec[key]) < abs(pool[0][1]) - 0.05:
                bad.append(f"'{m.group(0)} … {MOVE_KO[key]}' (원표에서는 {MOVE_KO[pool[0][0]]}이(가) 더 큼)")
    return bad


def facts_from(rec, ae=None, extra=None):
    """회사·연도 레코드(web.json의 years[연도])와 예실차 값으로 허용 값 목록을 만듦"""
    e = [rec[k] for k in ('open', 'new', 'release', 'interest', 'adjust', 'close', 'adjust_post', 'close_post', 'transfer', 'other') if rec.get(k) is not None]
    e.append(rec['close'] - rec['open'])
    if rec.get('assump'):
        e += list(rec['assump'].values())
    p = [x * 100 for x in (rec.get('offset'), rec.get('post_share'), rec.get('growth'), rec.get('adj_post_share'),
                          rec.get('new_to_open'), rec.get('release_rate')) if x is not None]
    pp = []
    if ae:
        p += [ae.get('exp'), ae.get('act')]; pp += [ae.get('ae')]
    f = {'억': e, '%': [x for x in p if x is not None], '%p': [x for x in pp if x is not None], '개수': [],
         '배': [rec['replace']] if rec.get('replace') is not None else []}
    for k, v in (extra or {}).items():
        f.setdefault(k, []).extend(v)
    return f
